"""Offline upgrade lifecycle tests. All paths belong to isolated test fixtures."""
from pathlib import Path
from unittest.mock import Mock, call, patch
from uuid import uuid4
import io
import json
import subprocess
import unittest

import desktop_update as updater


CURRENT, OFFERED, LATEST = '2026.12.08.1', '2026.12.11', '2026.12.12.2'
DIGEST = 'a' * 64


def running(version=LATEST, pid=123):
    return io.BytesIO(json.dumps({'state': 'running', 'version': version, 'pid': pid}).encode())


class DesktopUpdateTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(__file__).resolve().parent / 'test-data' / ('upgrade-' + uuid4().hex[:12])
        self.base.mkdir(parents=True)
        self.update = updater.DesktopUpdate(self.base, CURRENT)
        self.server = Mock(db_path=self.base / 'data/archive.sqlite3')
        self.enterContext(patch.object(updater.traceback, 'print_exc'))

    def test_duplicate_start_during_update_is_ignored_and_failure_can_retry(self):
        with patch.object(updater.threading, 'Thread') as thread:
            self.update.start(self.server, OFFERED)
            self.assertEqual(self.update.snapshot()['state'], 'checking')
            for state in ('checking', 'downloading', 'verifying', 'installing', 'restarting'):
                self.update.progress(state=state)
                self.update.start(self.server, LATEST)
            thread.return_value.start.assert_called_once()
            self.assertEqual(self.update.snapshot()['version'], OFFERED)
            self.update.progress(state='failed', error='offline')
            self.update.start(self.server, LATEST)
            self.assertEqual(thread.return_value.start.call_count, 2)
            self.assertNotIn('error', self.update.snapshot())
            self.assertEqual(self.update.snapshot()['version'], LATEST)

    def test_prepare_uses_rechecked_version_and_only_pauses_for_data_handoff(self):
        with patch.object(updater, 'prepare_package', return_value=(LATEST, DIGEST)) as package, \
                patch.object(updater, 'install_runtime', self.server.install_runtime), \
                patch.object(updater, 'preserve_data', self.server.preserve_data):
            self.update.prepare(self.server, OFFERED)
        new, version, digest = self.update.ready
        self.assertEqual((version, digest), (LATEST, DIGEST))
        self.assertEqual(new.parent.parent, self.base / 'versions')
        self.assertRegex(new.parent.name, r'^lb-[a-f0-9]{12}$')
        package.assert_called_once_with(CURRENT, OFFERED, new.parent, self.update.progress)
        self.assertEqual(self.server.mock_calls, [
            call.install_runtime(new), call.pause_for_update(),
            call.preserve_data(self.base, new, self.server.db_path), call.shutdown()])
        self.assertEqual(self.update.snapshot()['state'], 'restarting')
        self.assertEqual(self.update.snapshot()['version'], LATEST)

    def test_download_and_install_failures_leave_old_server_running(self):
        with patch.object(updater, 'prepare_package', side_effect=[ValueError('校验失败'), (LATEST, DIGEST)]), \
                patch.object(updater, 'install_runtime', side_effect=subprocess.CalledProcessError(1, 'install')) as install:
            self.update.prepare(self.server, OFFERED)
            self.assertEqual(self.update.snapshot()['error'], '校验失败')
            install.assert_not_called()
            self.update.prepare(self.server, OFFERED)
            self.assertEqual(self.update.snapshot()['state'], 'failed')
            install.assert_called_once()
        self.assertIsNone(self.update.ready)
        self.assertEqual(self.server.mock_calls, [])

    def test_backup_failure_resumes_old_server_without_shutdown(self):
        with patch.object(updater, 'prepare_package', return_value=(LATEST, DIGEST)), \
                patch.object(updater, 'install_runtime'), \
                patch.object(updater, 'preserve_data', side_effect=OSError('备份失败')):
            self.update.prepare(self.server, OFFERED)
        self.assertEqual(self.server.mock_calls, [call.pause_for_update(), call.resume_after_update()])
        self.assertIsNone(self.update.ready)
        self.assertEqual(self.update.snapshot()['state'], 'failed')

    def test_restart_uses_bundled_interpreter_and_same_port_without_opening_another_browser(self):
        (self.base / 'data').mkdir()
        (self.base / '.runtime').mkdir()
        marker = self.base / '.runtime/active.json'
        marker.write_text(json.dumps({'python': '.runtime/python-test/python.exe'}))
        for platform, runtime in [('win32', '.runtime/python-test/python.exe'),
                                  ('darwin', '.runtime/macos/python/bin/python3')]:
            with self.subTest(platform=platform), patch.object(updater.sys, 'platform', platform), \
                    patch.object(updater.subprocess, 'Popen') as popen:
                updater.start_release(self.base, 8912, True)
                self.assertEqual(popen.call_args.args[0], [
                    self.base / runtime, self.base / 'desktop.py', 'serve', '--port', '8912', '--no-updates'])
                self.assertEqual(popen.call_args.kwargs['cwd'], self.base)
        marker.write_text(json.dumps({'python': '../python.exe'}))
        with patch.object(updater.sys, 'platform', 'win32'), patch.object(updater.subprocess, 'Popen') as popen:
            with self.assertRaises(ValueError):
                updater.start_release(self.base, 8912, False)
            popen.assert_not_called()

    def test_preserve_data_reuses_original_directory_and_snapshots_preferences(self):
        root, new = self.base / 'old', self.base / 'new'
        for folder in (root / 'data', new / 'data', self.base / '用户资料'):
            folder.mkdir(parents=True)
        # Plain byte sentinels, never opened as SQLite files.
        archive = self.base / '用户资料/archive.sqlite3'
        prefs = archive.with_name('personal-preferences.sqlite3')
        seed = new / 'data/archive.sqlite3'
        archive.write_bytes(b'original')
        prefs.write_bytes(b'preferences')
        seed.write_bytes(b'seed')
        (root / 'data/desktop-session.json').write_bytes(b'old session')
        settings = ('.lianban-ebk.json', 'data/shared-announcements.json')
        for name in settings:
            (root / name).write_bytes(b'{}')
        with patch.object(updater, 'snapshot') as backup:
            updater.preserve_data(root, new, archive)
        self.assertEqual(backup.call_args_list, [call(p, new.parent / 'backups' / p.name) for p in (archive, prefs)])
        location = json.loads((new / '.lianban-storage.json').read_text(encoding='utf-8'))
        self.assertEqual(Path(location['directory']), archive.parent)
        self.assertEqual([p.read_bytes() for p in (archive, prefs, seed)], [b'original', b'preferences', b'seed'])
        for name in settings:
            self.assertEqual((new / name).read_bytes(), b'{}')
        self.assertFalse((new / 'data/desktop-session.json').exists())

    def managed(self, platform):
        base = self.base / platform
        old = base / 'versions/previous' / updater.PROJECT
        (old / '.runtime').mkdir(parents=True)
        relative = str(old.relative_to(base))
        if platform == 'win32':
            (base / 'installer-owner.json').write_text(json.dumps({'product': updater.PRODUCT}))
            marker = base / 'active-install.json'
            marker.write_text(json.dumps({'root': relative, 'product': updater.PRODUCT,
                                          'version': CURRENT, 'sha256': 'b' * 64}))
        else:
            (base / 'managed-project.txt').write_text(updater.PROJECT + '-macos\n')
            marker = base / 'active.txt'
            marker.write_text(relative + '\n')
        return base, old, marker

    def activate(self, old, stage, responses):
        new = stage / updater.PROJECT
        (new / '.runtime').mkdir(parents=True)
        candidate = Mock(pid=123)
        candidate.poll.return_value = None
        update = updater.DesktopUpdate(old, CURRENT)
        update.ready = (new, LATEST, DIGEST)
        with patch.object(updater, 'start_release', return_value=candidate) as start, \
                patch.object(updater, 'urlopen', side_effect=responses) as probe, \
                patch.object(updater.time, 'sleep'):
            success = update.restart(8912, True)
        start.assert_called_once_with(new, 8912, True)
        self.assertEqual(probe.call_count, len(responses))
        self.assertIsNone(update.ready)
        if success:
            candidate.terminate.assert_not_called()
            pointer = (old / '.runtime/next-version.txt').read_text().strip()
            self.assertRegex(pointer, r'^(versions/|\.\./\.\./)lb-[a-f0-9]{12}/lianban-archive-desktop$')
            self.assertEqual((old / pointer).resolve(), new)
        else:
            self.assertEqual(update.snapshot()['state'], 'failed')
            candidate.terminate.assert_called_once()
            candidate.wait.assert_called_once()
            self.assertFalse((old / '.runtime/next-version.txt').exists())
        return new, success

    def test_manual_install_and_second_update_keep_original_shortcut_chain(self):
        (self.base / '.runtime').mkdir()
        self.assertEqual(updater.installation(self.base), (self.base, None))
        first, ok = self.activate(self.base, self.base / 'versions/lb-111111111111', [running()])
        self.assertTrue(ok)
        self.assertEqual(updater.installation(first), (self.base, None))
        _, ok = self.activate(first, self.base / 'versions/lb-222222222222', [running()])
        self.assertTrue(ok)
        self.assertEqual((self.base / '.runtime/next-version.txt').read_text().strip(),
                         'versions/lb-111111111111/' + updater.PROJECT)

    def test_managed_installation_only_switches_after_new_pid_and_version_are_ready(self):
        for platform in ('win32', 'darwin'):
            with self.subTest(platform=platform), patch.object(updater.sys, 'platform', platform):
                base, old, marker = self.managed(platform)
                self.assertEqual(updater.installation(old), (base, marker))
                new, ok = self.activate(old, base / 'versions/lb-111111111111',
                                        [OSError(), running(pid=456), running(CURRENT), running()])
                self.assertTrue(ok)
                self.assertEqual(updater.installation(new), (base, marker))
                if platform == 'win32':
                    record = json.loads(marker.read_text())
                    self.assertEqual((record['version'], record['sha256']), (LATEST, DIGEST))
                with self.assertRaises(ValueError):
                    updater.installation(old)

    def test_unrecognized_installer_cannot_change_shared_active_record(self):
        for platform in ('win32', 'darwin'):
            with self.subTest(platform=platform), patch.object(updater.sys, 'platform', platform):
                base, old, marker = self.managed(platform)
                original = marker.read_bytes()
                if platform == 'win32':
                    (base / 'installer-owner.json').write_text('{"product":"other"}')
                else:
                    (base / 'managed-project.txt').write_text('other')
                with self.assertRaises(ValueError):
                    updater.installation(old)
                self.assertEqual(marker.read_bytes(), original)

    def test_restart_timeout_keeps_previous_managed_version_and_stops_candidate(self):
        base, old, marker = self.managed('win32')
        original = marker.read_bytes()
        with patch.object(updater.sys, 'platform', 'win32'), \
                patch.object(updater.time, 'monotonic', side_effect=[0, 0, 1000]):
            _, ok = self.activate(old, base / 'versions/lb-111111111111', [running(pid=456)])
        self.assertFalse(ok)
        self.assertEqual(marker.read_bytes(), original)

    def test_marker_write_failure_rolls_back_shortcut(self):
        base, old, marker = self.managed('darwin')
        original = marker.read_bytes()
        replace = Path.replace

        def fail_marker(source, destination):
            if destination == marker:
                raise PermissionError
            return replace(source, destination)

        with patch.object(updater.sys, 'platform', 'darwin'), patch.object(Path, 'replace', fail_marker):
            _, ok = self.activate(old, base / 'versions/lb-111111111111', [running()])
        self.assertFalse(ok)
        self.assertEqual(marker.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
