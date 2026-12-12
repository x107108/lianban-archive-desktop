"""Offline fixtures for both desktop package formats."""
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
import hashlib
import io
import json
import stat
import tarfile
import unittest
import zipfile

from update_notices import LATEST_CHECKSUM_URL, PACKAGE_SUFFIXES, REPOSITORY
from update_package import PROJECT, prepare_package

LATEST = '2026.12.12.10'
WINDOWS = '.zip'
ARM = '-macos-arm64.tar.gz'
INTEL = '-macos-x86_64.tar.gz'


def package(suffix=WINDOWS, version=LATEST, extra=None, link=False, missing=None):
    files = {'desktop.py': b'', 'setup_shared.py': b'',
             'VERSION.json': json.dumps({'version': version}).encode()}
    if suffix == WINDOWS:
        bundle = {'runtime': 'vendor/python-3.13.16-embed-amd64.zip'}
        files['launcher.ps1'] = b''
    else:
        target = suffix[1:-len('.tar.gz')]
        bundle = {'runtime': f'vendor/python-{target}.tar.gz', 'platform': target}
        files.update({'launcher-macos.command': b'', 'launcher_macos.py': b'', 'MACOS_RUNTIME.sha256': b''})
    files[bundle['runtime']] = b'fake runtime'
    files['BUNDLE.json'] = json.dumps(bundle).encode()
    if missing:
        del files[missing]
    if extra:
        files[extra] = b'extra'
    result = io.BytesIO()
    if suffix == WINDOWS:
        with zipfile.ZipFile(result, 'w') as archive:
            for name, data in files.items():
                info = zipfile.ZipInfo(PROJECT + '/' + name)
                if link and name == extra:
                    info.external_attr = stat.S_IFLNK << 16
                archive.writestr(info, data)
    else:
        with tarfile.open(fileobj=result, mode='w:gz') as archive:
            for name, data in files.items():
                info = tarfile.TarInfo(PROJECT + '/' + name)
                if link and name == extra:
                    info.type = tarfile.SYMTYPE
                    info.linkname = '../outside'
                else:
                    info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
    return result.getvalue()


def checksums(suffix, digest):
    return io.BytesIO(''.join(
        f'{digest.upper() if s == suffix else "0"*64}  {PROJECT}-v{LATEST}{s}\r\n'
        for s in PACKAGE_SUFFIXES).encode())


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.stage = Path(__file__).parent / 'test-data' / ('package-' + uuid4().hex[:10])
        self.stage.mkdir(parents=True)
        self.progress = []

    def prepare(self, suffix, raw, *, digest=None, length=None,
                url='https://release-assets.githubusercontent.com/fixture'):
        response = io.BytesIO(raw)
        response.url = url
        response.headers = {'Content-Length': str(length if length is not None else len(raw))}
        manifest = checksums(suffix, digest or hashlib.sha256(raw).hexdigest())
        machine = {WINDOWS: 'AMD64', ARM: 'arm64', INTEL: 'x86_64'}[suffix]
        with patch('platform.system', return_value='Windows' if suffix == WINDOWS else 'Darwin'), \
                patch('platform.machine', return_value=machine), \
                patch('urllib.request.urlopen', side_effect=[manifest, response]) as opened:
            result = prepare_package('2026.12.08.1', '2026.12.12.2', self.stage,
                                     lambda **data: self.progress.append(data))
        requests = [call.args[0] for call in opened.call_args_list]
        self.assertTrue(requests[0].full_url.startswith(LATEST_CHECKSUM_URL + '?check='))
        self.assertEqual(requests[1].full_url, f'{REPOSITORY}/releases/download/v{LATEST}/{PROJECT}-v{LATEST}{suffix}')
        self.assertTrue(all(request.get_header('Authorization') is None for request in requests))
        self.assertEqual(result, (LATEST, hashlib.sha256(raw).hexdigest()))
        self.assertTrue((self.stage / PROJECT / 'desktop.py').is_file())

    def test_windows_rechecks_latest_release_and_reports_progress(self):
        raw = package(extra='web/page.js')
        self.prepare(WINDOWS, raw)
        self.assertEqual(self.progress[0], dict(state='downloading', version=LATEST, downloaded=0, total=len(raw)))
        self.assertEqual(self.progress[-2]['downloaded'], len(raw))
        self.assertEqual(self.progress[-1]['state'], 'verifying')
        self.assertEqual((self.stage / PROJECT / 'web/page.js').read_bytes(), b'extra')

    def test_macos_arm(self):
        self.prepare(ARM, package(ARM))

    def test_macos_intel(self):
        self.prepare(INTEL, package(INTEL))

    def test_stale_equal_or_missing_manifest_never_downloads(self):
        for installed, offered, response in [
            (LATEST, LATEST, checksums(WINDOWS, 'a'*64)),
            ('2026.12.08', '2026.12.12.11', checksums(WINDOWS, 'b'*64)),
            ('2026.12.08', LATEST, io.BytesIO(b'not checksums')),
            ('2026.12.08', LATEST, OSError('offline')),
        ]:
            with patch('update_package._package_suffix', return_value=WINDOWS), \
                    patch('urllib.request.urlopen', side_effect=[response]) as opened:
                with self.assertRaisesRegex(ValueError, '清单'):
                    prepare_package(installed, offered, self.stage, None)
                self.assertEqual(opened.call_count, 1)
        self.assertFalse(any(self.stage.iterdir()))

    def test_checksum_failure_stops_before_extraction(self):
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            self.prepare(WINDOWS, package(), digest='a'*64)
        self.assertFalse((self.stage / PROJECT).exists())

    def test_offsite_or_insecure_redirects_are_not_used(self):
        for url in ('http://github.com/file', 'https://github.com.example.org/file'):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, '地址异常'):
                self.prepare(WINDOWS, package(), url=url)
        self.assertFalse(any(self.stage.iterdir()))

    def test_unsupported_system_does_not_request_packages(self):
        with patch('platform.system', return_value='Windows'), patch('platform.machine', return_value='ARM64'), \
                patch('urllib.request.urlopen') as opened:
            with self.assertRaisesRegex(ValueError, '没有匹配'):
                prepare_package('2026.12.08', LATEST, self.stage, None)
            opened.assert_not_called()

    def test_truncated_body_stops_before_extraction(self):
        with self.assertRaisesRegex(ValueError, '下载不完整'):
            self.prepare(WINDOWS, b'cut', length=1000)
        self.assertFalse((self.stage / PROJECT).exists())

    def test_rejects_unsafe_paths_reserved_files_and_links(self):
        for suffix in (WINDOWS, ARM):
            for name in ('../outside', r'web\..\outside', 'data/archive.sqlite3', '.lianban-storage.json',
                         '.runtime/active.json', 'link'):
                with self.subTest(suffix=suffix, name=name):
                    self.stage = self.stage.parent / ('package-' + uuid4().hex[:10])
                    self.stage.mkdir()
                    with self.assertRaisesRegex(ValueError, '异常路径'):
                        self.prepare(suffix, package(suffix, extra=name, link=name == 'link'))
                    self.assertFalse((self.stage / 'outside').exists())

    def test_rejects_version_mismatch(self):
        with self.assertRaisesRegex(ValueError, '版本号'):
            self.prepare(WINDOWS, package(version='2026.12.08.1'))

    def test_rejects_wrong_mac_architecture(self):
        with self.assertRaisesRegex(ValueError, '不匹配'):
            self.prepare(ARM, package(INTEL))

    def test_rejects_missing_launcher(self):
        with self.assertRaisesRegex(ValueError, '启动文件'):
            self.prepare(WINDOWS, package(missing='launcher.ps1'))


if __name__ == '__main__':
    unittest.main()
