"""Change the local website's data directory without overwriting existing archives."""
from contextlib import ExitStack, closing
import json
from pathlib import Path
from shutil import copytree
import sqlite3
import subprocess
import sys

from backup_db import snapshot
import database as db
import intraday
import seal_monitor


def destination(value, source):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError("请输入本机数据文件夹的完整路径。")
    directory = Path(value.strip()).expanduser()
    if not directory.is_absolute():
        raise ValueError("请输入本机数据文件夹的完整路径。")
    target = directory.resolve() / db.DEFAULT_DB.name
    if target != source and (target.parent.is_relative_to(source.parent) or source.parent.is_relative_to(target.parent)):
        raise ValueError("请选择与当前数据目录互不包含的文件夹。")
    return target


def prepare_directory(source, target):
    directory = target.parent
    if directory.exists() and not directory.is_dir():
        raise ValueError("请输入文件夹路径。")
    incomplete = directory / ".lianban-copying"
    if incomplete.exists():
        raise ValueError("此目录有未完成的数据复制，请选择其他目录。")
    if target.is_file():
        with closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True, timeout=5)) as conn:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if not {"settings", "days", "events", "stocks"} <= tables:
                raise ValueError("目标目录中的数据库不是连板档案数据库。")
            if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValueError("目标目录中的档案数据库未通过完整性检查。")
        return
    directory.mkdir(parents=True, exist_ok=True)
    if any(directory.iterdir()):
        raise ValueError("请选择空文件夹，或包含连板档案数据库的文件夹。")
    incomplete.touch(exist_ok=False)
    snapshot(source, target)
    for path in (intraday.store_path(source), seal_monitor.result_path(source), source.with_name("personal-preferences.sqlite3"),
                 source.with_name(source.name + ".queries.sqlite3")):
        if path.is_file():
            snapshot(path, directory / path.name)
    for name in ("raw", "intraday_raw", "free_float_financial", "concept_tags",
                 "control_owners", "shareholders", "suspension_history_raw"):
        folder = source.parent / name
        if folder.is_dir():
            copytree(folder, directory / name)
    incomplete.unlink()


def save_directory(config, directory):
    temporary = config.with_suffix(".json.tmp")
    temporary.write_text(json.dumps({"directory": str(directory)}, ensure_ascii=False), encoding="utf-8")
    temporary.replace(config)


def desktop_directory():
    if sys.platform == "win32":
        from ctypes import byref, c_ubyte, c_void_p, c_wchar_p, cast, windll
        from uuid import UUID
        desktop = (c_ubyte * 16).from_buffer_copy(UUID("B4BFCC3A-DB2C-424C-B029-7FE99A87C641").bytes_le)
        path = c_wchar_p()
        if windll.shell32.SHGetKnownFolderPath(byref(desktop), 0x4000, None, byref(path)) == 0:
            try:
                return Path(path.value)
            finally:
                windll.ole32.CoTaskMemFree(cast(path, c_void_p))
    return Path.home() / "Desktop"


def saved_ebk_directory(config):
    if config.is_file():
        return Path(json.loads(config.read_text(encoding="utf-8"))["directory"])
    return desktop_directory()


def pick_directory(initial_directory, title="选择本地数据文件夹"):
    # Keep the desktop dialog on its own main thread, outside the HTTP process.
    result = subprocess.run([sys.executable, __file__, str(initial_directory), title], capture_output=True,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        print(result.stderr.decode(errors="replace"), file=sys.stderr)
        raise RuntimeError("无法打开系统文件夹选择窗口。")
    return result.stdout.decode("utf-8")


def windows_directory_dialog(initial_directory, title):
    """Open an unowned Windows Common Item Dialog in folder-selection mode."""
    from ctypes import (OleDLL, POINTER, WINFUNCTYPE, byref, c_long, c_uint, c_ubyte,
                        c_void_p, c_wchar_p, cast, wstring_at)
    from uuid import UUID

    def guid(value):
        return (c_ubyte * 16).from_buffer_copy(UUID(value).bytes_le)

    def method(instance, slot, result_type, *argument_types):
        vtable = cast(instance, POINTER(POINTER(c_void_p)))[0]
        return WINFUNCTYPE(result_type, c_void_p, *argument_types)(vtable[slot])

    def check(result):
        if result < 0:
            raise OSError(f"Windows 文件夹选择器返回 0x{result & 0xffffffff:08X}")

    ole = OleDLL("ole32")
    ole.CoUninitialize.restype = None
    ole.CoTaskMemFree.restype = None
    with ExitStack() as resources:
        ole.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
        resources.callback(ole.CoUninitialize)
        dialog, initial, selected, display_name = (c_void_p() for _ in range(4))
        file_open_dialog = guid("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7")
        file_dialog_interface = guid("42F85136-DB7E-439C-85F1-E4075D135FC8")
        shell_item_interface = guid("43826D1E-E718-42EE-BC55-A1E261C37BFE")
        ole.CoCreateInstance(byref(file_open_dialog), None, 1, byref(file_dialog_interface), byref(dialog))
        resources.callback(method(dialog, 2, c_uint), dialog)  # IUnknown::Release

        options = c_uint()
        check(method(dialog, 10, c_long, POINTER(c_uint))(dialog, byref(options)))  # GetOptions
        check(method(dialog, 9, c_long, c_uint)(dialog, options.value | 0x20 | 0x40))  # PICKFOLDERS, FORCEFILESYSTEM
        check(method(dialog, 17, c_long, c_wchar_p)(dialog, title))  # SetTitle
        OleDLL("shell32").SHCreateItemFromParsingName(c_wchar_p(initial_directory), None,
                                                     byref(shell_item_interface), byref(initial))
        resources.callback(method(initial, 2, c_uint), initial)
        check(method(dialog, 12, c_long, c_void_p)(dialog, initial))  # SetFolder
        outcome = method(dialog, 3, c_long, c_void_p)(dialog, None)  # IModalWindow::Show
        if (outcome & 0xffffffff) == 0x800704C7:  # ERROR_CANCELLED
            return ""
        check(outcome)
        check(method(dialog, 20, c_long, POINTER(c_void_p))(dialog, byref(selected)))  # GetResult
        resources.callback(method(selected, 2, c_uint), selected)
        check(method(selected, 5, c_long, c_uint, POINTER(c_void_p))(
            selected, 0x80058000, byref(display_name)))  # GetDisplayName(SIGDN_FILESYSPATH)
        resources.callback(ole.CoTaskMemFree, display_name)
        return wstring_at(display_name)


def tkinter_directory_dialog(initial_directory, title):
    from tkinter import Tk, filedialog

    root = Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        return filedialog.askdirectory(parent=root, title=title,
                                       initialdir=initial_directory, mustexist=True)
    finally:
        root.destroy()


def macos_directory_dialog(initial_directory, title):
    script = """on run arguments
    set currentFolder to POSIX file (item 1 of arguments) as alias
    try
      set selection to choose folder with prompt (item 2 of arguments) default location currentFolder
      return POSIX path of selection
    on error messageText number errorNumber
      if errorNumber is -128 then return ""
      error messageText number errorNumber
    end try
end run"""
    result = subprocess.run(["/usr/bin/osascript", "-e", script, initial_directory, title],
                            check=True, capture_output=True)
    return result.stdout.decode("utf-8").rstrip("\n")


if __name__ == "__main__":
    show_dialog = {"win32": windows_directory_dialog, "darwin": macos_directory_dialog}.get(
        sys.platform, tkinter_directory_dialog)
    sys.stdout.buffer.write(show_dialog(sys.argv[1], sys.argv[2]).encode("utf-8"))
