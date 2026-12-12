"""Download and unpack a verified desktop release in an empty staging directory."""
from http.client import HTTPException
from pathlib import Path
import hashlib
import json
import platform
import re
import shutil
import stat
import tarfile
import zipfile

from update_notices import REPOSITORY, latest_packages, public_response, version_key

PROJECT = 'lianban-archive-desktop'
MAX_BYTES = 1024 ** 3  # Same unpacked size limit as install-online.ps1.


def _package_suffix():
    system, arch = platform.system(), platform.machine().lower()
    if system == 'Windows' and arch in ('amd64', 'x86_64'):
        return '.zip'
    if system == 'Darwin' and arch in ('arm64', 'x86_64'):
        return f'-macos-{arch}.tar.gz'
    raise ValueError('当前系统或芯片没有匹配的共享版安装包。')


def _download(path, version, progress):
    url = f'{REPOSITORY}/releases/download/v{version}/{path.name}'
    with public_response(url, 'application/octet-stream', timeout=30) as response, path.open('xb') as file:
        size = response.headers.get('Content-Length', '0')
        if not size.isdecimal() or int(size) > MAX_BYTES:
            raise ValueError('安装包大小异常。')
        total = int(size)
        downloaded = 0
        progress(state='downloading', version=version, downloaded=0, total=total)
        while chunk := response.read(1024 * 1024):
            downloaded += len(chunk)
            if downloaded > MAX_BYTES:
                raise ValueError('安装包超过大小限制。')
            file.write(chunk)
            progress(downloaded=downloaded)
        if total and downloaded != total:
            raise ValueError('安装包下载不完整，请重试。')


def _unpack(path, root):
    # Both official builders emit only regular files, not links or directory entries.
    root.mkdir()
    windows = path.suffix == '.zip'
    size = 0
    seen = set()
    with (zipfile.ZipFile(path) if windows else tarfile.open(path, 'r:gz')) as archive:
        entries = archive.infolist() if windows else archive
        for entry in entries:
            if windows:
                name = entry.orig_filename
                regular = not entry.is_dir() and stat.S_IFMT(entry.external_attr >> 16) in (0, stat.S_IFREG)
                size += entry.file_size
            else:
                name = entry.name
                regular = entry.isfile()
                size += entry.size
            parts = name.split('/')
            if (not regular or len(parts) < 2 or parts[0] != PROJECT or '\\' in name or ':' in name
                    or any(not part or part.endswith(('.', ' ')) for part in parts)
                    or parts[1].casefold() in ('data', '.runtime', '.git', '.lianban-storage.json')
                    or name.casefold() in seen):
                raise ValueError('安装包内有异常路径或文件类型，已停止更新。')
            seen.add(name.casefold())
            if size > MAX_BYTES or len(seen) > 10000:
                raise ValueError('安装包解压内容超出限制。')
            target = root.joinpath(*parts[1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            with (archive.open(entry) if windows else archive.extractfile(entry)) as source, target.open('xb') as file:
                shutil.copyfileobj(source, file)
            if not windows and name.endswith('.command'):
                target.chmod(0o755)


def _check_release(root, version, suffix):
    package = json.loads((root / 'VERSION.json').read_text(encoding='utf-8'))
    bundle = json.loads((root / 'BUNDLE.json').read_text(encoding='utf-8'))
    if not isinstance(package, dict) or package.get('version') != version:
        raise ValueError('安装包版本号与正式发布版本不一致。')
    runtime = bundle.get('runtime') if isinstance(bundle, dict) else None
    required = ['desktop.py', 'setup_shared.py']
    if suffix == '.zip':
        required.append('launcher.ps1')
        matches = (isinstance(runtime, str) and 'platform' not in bundle
                   and re.fullmatch(r'vendor/python-[0-9.]+-embed-amd64\.zip', runtime))
    else:
        required.extend(['launcher-macos.command', 'launcher_macos.py', 'MACOS_RUNTIME.sha256'])
        target = suffix[1:-len('.tar.gz')]
        matches = runtime == f'vendor/python-{target}.tar.gz' and bundle.get('platform') == target
    if not matches:
        raise ValueError('安装包运行环境与当前系统不匹配。')
    if not all((root / name).is_file() for name in [runtime, *required]):
        raise ValueError('安装包缺少运行环境或启动文件。')


def prepare_package(current_version, offered_version, stage, progress):
    suffix = _package_suffix()
    try:
        version, hashes = latest_packages()
    except (OSError, ValueError, HTTPException) as exc:
        raise ValueError('无法核对最新正式版校验清单，请稍后重试。') from exc
    if version_key(version) <= version_key(current_version) or version_key(version) < version_key(offered_version):
        raise ValueError('正式版下载清单尚未更新，请稍后重试。')
    path = Path(stage) / f'{PROJECT}-v{version}{suffix}'
    try:
        _download(path, version, progress)
    except (OSError, HTTPException) as exc:
        raise OSError('下载失败，请检查网络和可用磁盘空间后重试。') from exc
    progress(state='verifying')
    with path.open('rb') as file:
        digest = hashlib.file_digest(file, 'sha256').hexdigest()
    if digest != hashes[suffix]:
        raise ValueError('安装包 SHA-256 校验失败，已停止更新。')
    root = path.parent / PROJECT
    try:
        _unpack(path, root)
        _check_release(root, version, suffix)
    except (tarfile.TarError, zipfile.BadZipFile, EOFError, OSError, json.JSONDecodeError) as exc:
        raise ValueError('无法解压或读取安装包，请检查磁盘空间和目录权限后重试。') from exc
    return version, digest
