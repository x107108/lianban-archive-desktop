import errno
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from industry_ebk_files import save_export


def sector(name, code="0002197"):
    return {"name": name + ".ebk", "content": code + "\r\n"}


class LocalEbkExportTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name) / "Desktop"
        self.root.mkdir()
        self.state = Path(workspace.name) / "app-state"

    def export(self, day, files, clear=True):
        return save_export(self.root, day, files, clear, state_dir=self.state)

    def test_history_setting_and_directory_ownership(self):
        result = self.export("2026-11-30", [sector("算力"), sector("芯片")])
        old = Path(result["directory"])
        self.assertEqual(result, {"directory": str(self.root / "2026-11-30"), "count": 2})
        self.assertEqual((old / "算力.ebk").read_bytes(), b"0002197\r\n")
        mixed = self.root / "2026-12-01"
        mixed.mkdir()
        (mixed / "笔记.txt").write_bytes(b"personal")
        self.export(mixed.name, [sector("金融")], clear=False)
        (old / "芯片.ebk").write_bytes(b"user edited")
        self.export("2026-12-02", [sector("金融"), sector("消费")], clear=False)
        self.assertTrue((old / "算力.ebk").exists())
        self.assertTrue((mixed / "金融.ebk").exists())
        self.export("2026-12-02", [sector("消费", "1603030")])
        self.assertEqual({p.name for p in old.iterdir()}, {"芯片.ebk"})
        self.assertEqual((old / "芯片.ebk").read_bytes(), b"user edited")
        self.assertEqual({p.name for p in mixed.iterdir()}, {"笔记.txt"})
        current = self.root / "2026-12-02"
        self.assertEqual({p.name for p in current.iterdir()}, {"消费.ebk"})
        self.assertEqual((current / "消费.ebk").read_bytes(), b"1603030\r\n")
        self.assertEqual(len(list(self.state.glob("*/history/*/*/*.ebk"))), 3)
        self.export("2026-12-03", [sector("算力")])
        self.assertFalse(current.exists(), "retire an empty day created by the app")
        self.assertTrue(mixed.is_dir())

    def test_unmanaged_and_edited_conflicts_preserve_both_versions(self):
        day = self.root / "2026-12-02"
        day.mkdir()
        (day / "算力.ebk").write_bytes(b"mine")
        for _ in range(2):
            self.export(day.name, [sector("算力")])
            self.assertEqual(sorted(p.name for p in day.iterdir()), ["算力 (2).ebk", "算力.ebk"])
        (day / "算力 (2).ebk").write_bytes(b"edited")
        self.export(day.name, [sector("算力", "1603030")])
        self.assertEqual((day / "算力.ebk").read_bytes(), b"mine")
        self.assertEqual((day / "算力 (2).ebk").read_bytes(), b"edited")
        self.assertEqual((day / "算力 (3).ebk").read_bytes(), b"1603030\r\n")
        self.export("2026-12-03", [sector("金融")])
        self.assertEqual(sorted(p.name for p in day.iterdir()), ["算力 (2).ebk", "算力.ebk"])

    def test_retry_preserves_old_exports_until_new_files_are_written(self):
        self.export("2026-12-01", [sector("昨天")])
        replace = os.replace

        def fail_second(temp, target):
            if target.name == "第二份.ebk":
                raise PermissionError("file is busy")
            replace(temp, target)

        files = [sector("第一份"), sector("第二份")]
        with patch("industry_ebk_files.os.replace", side_effect=fail_second), self.assertRaises(PermissionError):
            self.export("2026-12-02", files)
        self.assertTrue((self.root / "2026-12-01" / "昨天.ebk").exists())
        self.export("2026-12-02", files)
        self.assertFalse((self.root / "2026-12-01").exists())
        self.assertEqual({p.name for p in (self.root / "2026-12-02").iterdir()}, {"第一份.ebk", "第二份.ebk"})

    def test_directory_change_and_concurrent_repeated_clicks(self):
        self.export("2026-12-01", [sector("昨天")])
        first_root = self.root
        self.root = first_root.parent / "Exports"
        self.root.mkdir()
        with ThreadPoolExecutor(2) as pool:
            tasks = [pool.submit(self.export, "2026-12-03", [sector("算力")]) for _ in range(2)]
            self.assertEqual([task.result()["count"] for task in tasks], [1, 1])
        self.assertTrue((first_root / "2026-12-01" / "昨天.ebk").exists())
        self.assertEqual({p.name for p in (self.root / "2026-12-03").iterdir()}, {"算力.ebk"})

    def test_cross_volume_history(self):
        old = Path(self.export("2026-12-01", [sector("昨天")])["directory"])
        with patch("shutil.os.rename", side_effect=OSError(errno.EXDEV, "different volumes")):
            self.export("2026-12-02", [sector("金融")])
        self.assertFalse(old.exists())
        backup, = self.state.glob("*/history/*/2026-12-01/昨天.ebk")
        self.assertEqual(backup.read_bytes(), b"0002197\r\n")

    def test_redirected_day(self):
        old = self.root / "2026-12-01"
        outside = self.root.parent / "别处"
        outside.mkdir()
        if os.name == "nt":
            from _winapi import CreateJunction
            CreateJunction(str(outside), str(old))
        else:
            old.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.export(old.name, [sector("消费")])
        self.assertEqual(list(outside.iterdir()), [])

    def test_invalid_paths_and_empty_existing_directory(self):
        for day, files in [("../2026-12-02", [sector("算力")]), ("20261202", [sector("金融")]),
                           ("2026-12-02", [sector("../别处")]), ("2026-12-02", [])]:
            with self.subTest(day=day, files=files), self.assertRaises(ValueError):
                self.export(day, files)
        old = self.root / "2026-12-01"
        old.mkdir()
        self.export(old.name, [sector("算力")])
        self.export("2026-12-02", [sector("金融")])
        self.assertTrue(old.is_dir(), "preexisting user folders survive even when empty")
