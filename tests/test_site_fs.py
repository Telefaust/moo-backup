"""Run from the repository root, including on Windows without a CIFS mount."""
import errno
import json
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import struct
import sys
import tempfile
import threading
import subprocess
import time
import unittest
from unittest.mock import Mock, patch

from remote.lib import site_fs as fs


class SiteFilesystemTests(unittest.TestCase):
    def test_receipt_transitions_and_uncertain_publication(self):
        path = Path("backup-notice.json")
        for fail in (True, False):
            with self.subTest(fail=fail), patch.object(fs, "filesystem", return_value="cifs"), \
                    patch.object(fs.tempfile, "mkstemp", return_value=(8, "temporary")), \
                    patch.object(os, "fdopen"), patch.object(os.path, "lexists", return_value=False), \
                    patch.object(fs, "identity", return_value="id"), patch.object(fs, "remember") as save, \
                    patch.object(fs, "rename_new") as rename, patch.object(os, "unlink"):
                if fail:
                    rename.side_effect = FileExistsError()
                    with self.assertRaises(FileExistsError):
                        fs.publish(path, b"x", track=True)
                else:
                    self.assertEqual(fs.publish(path, b"x", track=True), "id")
                self.assertEqual([c.args[2] for c in save.call_args_list],
                                 ["pending"] if fail else ["pending", "published"])

    def test_remove_journal_only_confirms_actual_deletion(self):
        path = Mock(spec=Path)
        with patch.object(fs, "receipt") as receipt, patch.object(fs, "identity", return_value="id"), \
                patch.object(fs, "remember") as save:
            receipt.return_value.read_text.return_value = json.dumps(dict(identity="id", phase="pending"))
            with self.assertRaises(ValueError):
                fs.remove_tracked(path, "id")
            save.assert_not_called()
            receipt.return_value.read_text.return_value = json.dumps(dict(identity="id", phase="published"))
            path.unlink.side_effect = PermissionError()
            with self.assertRaises(PermissionError):
                fs.remove_tracked(path, "id")
            self.assertEqual([c.args[2] for c in save.call_args_list], ["removing"])
            path.unlink.side_effect = None
            fs.remove_tracked(path, "id")
            self.assertEqual(save.call_args.args[2], "removed")

    @unittest.skipUnless(sys.platform == "linux", "Requires Linux supervision")
    def test_forward_term_to_worker_and_wait_for_cleanup(self):
        supervisor = Path(fs.__file__).with_name("backup_supervisor.py")
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            script = path / "worker.sh"
            script.write_text("trap 'touch cleaned; exit 143' TERM\ntouch ready\nsleep 30\ntouch success\n")
            proc = subprocess.Popen([sys.executable, str(supervisor), str(script)], cwd=root)
            try:
                for _ in range(100):
                    if (path / "ready").exists():
                        break
                    time.sleep(.05)
                self.assertTrue((path / "ready").exists())
                proc.terminate()
                self.assertEqual(proc.wait(timeout=5), 143)
                self.assertTrue((path / "cleaned").exists())
                self.assertFalse((path / "success").exists())
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=35)

    @unittest.skipUnless(sys.platform == "linux", "Requires Linux flock and renameat2")
    def test_recovery_requires_ownership_lock_and_fresh_confirmation(self):
        import fcntl
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, XDG_STATE_HOME=root):
            folder = Path(root)
            (folder / ".quiz-start.lock").touch()
            marker = folder / "backup-notice.json"
            fs.publish(marker, b"one", track=True)
            confirm = fs.inspect_marker(marker)["confirmation"]
            with (folder / ".moo-operation.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                self.assertEqual(fs.recover(folder, [marker.name, confirm]), 75)
            alternate = folder / "other"
            alternate.write_bytes(marker.read_bytes())
            alternate.replace(marker)
            self.assertFalse(fs.inspect_marker(marker)["owned"])
            with self.assertRaises(ValueError):
                fs.recover(folder, [marker.name, confirm])
            self.assertEqual(marker.read_bytes(), b"one")
            marker.unlink()
            fs.publish(marker, b"two", track=True)
            with self.assertRaises(ValueError):
                fs.recover(folder, [marker.name, confirm])
            new = fs.inspect_marker(marker)["confirmation"]
            self.assertEqual(fs.recover(folder, [marker.name, new]), 0)
            self.assertFalse(marker.exists())

    @unittest.skipUnless(sys.platform == "linux", "Requires Linux renameat2")
    def test_concurrent_publication(self):
        def attempt(content):
            gate.wait(timeout=5)
            try:
                return fs.publish(path, content), content
            except FileExistsError:
                return None

        with tempfile.TemporaryDirectory() as root, ThreadPoolExecutor(2) as pool:
            path = Path(root) / "backup-notice.json"
            for _ in range(100):
                gate = threading.Barrier(2)
                winners = list(filter(None, pool.map(attempt, (b"first", b"second"))))
                self.assertEqual(len(winners), 1)
                token, content = winners[0]
                self.assertEqual(path.read_bytes(), content)
                fs.remove_owned(path, token)
                self.assertEqual(list(Path(root).iterdir()), [])

    def test_exact_device_and_inode(self):
        info = Mock(st_dev=123, st_ino=16660155380670321548)
        line = f"1: FLOCK ADVISORY WRITE 42 00:2a:{info.st_ino} 0 EOF"
        with patch.object(os, "major", return_value=0, create=True), patch.object(
                os, "minor", return_value=42, create=True):
            self.assertTrue(fs.local_conflict(info, [line]))
            self.assertTrue(fs.local_conflict(info, [line.replace("WRITE", "READ")]))
            for wrong in ("00:2b:", "00:2a:1"):
                self.assertFalse(fs.local_conflict(info, [line.replace("00:2a:", wrong)]))
            self.assertFalse(fs.local_conflict(info, [line.replace("FLOCK", "-> FLOCK")]))

    def test_nonblocking_conflict(self):
        api = Mock(LOCK_EX=2, LOCK_NB=4)
        with patch.dict("sys.modules", fcntl=api), patch.object(fs, "confirmed_conflict") as check:
            api.flock.side_effect = BlockingIOError(errno.EAGAIN, "busy")
            self.assertEqual(fs.lock(8, "."), 75)
            check.assert_not_called()
            api.flock.side_effect = PermissionError(errno.EACCES, "SMB")
            check.return_value = True
            self.assertEqual(fs.lock(8, "."), 75)
            check.return_value = False
            with self.assertRaises(PermissionError):
                fs.lock(8, ".")
            api.flock.side_effect = OSError(errno.EIO, "I/O")
            with self.assertRaises(OSError):
                fs.lock(8, ".")

    def test_smb_query_without_proc(self):
        api = Mock(F_RDLCK=0, F_WRLCK=1, F_GETLK=5)
        with patch.dict("sys.modules", fcntl=api), patch("builtins.open", side_effect=OSError), \
                patch.object(fs, "filesystem", return_value="cifs") as kind, \
                patch.object(struct, "calcsize", return_value=8):
            for value in (0, 1, 2):
                api.fcntl.return_value = struct.pack("h", value)
                self.assertEqual(fs.confirmed_conflict(9, "."), value != 2)
            kind.return_value = "ext4"
            self.assertFalse(fs.confirmed_conflict(9, "."))

    def test_no_overwrite_fallback(self):
        with patch.object(fs.ctypes, "CDLL") as lib, patch.object(fs.ctypes, "get_errno") as code:
            rename = lib.return_value.renameat2
            rename.return_value = -1
            for number in (errno.EEXIST, errno.ENOSYS, errno.EACCES):
                code.return_value = number
                with self.assertRaises(OSError) as exc:
                    fs.rename_new("a", "b")
                self.assertEqual(exc.exception.errno, number)
                rename.assert_called_with(-100, b"a", -100, b"b", 1)

    def test_foreign_marker_retained(self):
        path = Mock(spec=Path)
        with patch.object(fs, "identity", return_value="1:2:abc"):
            for token in ("0:2:abc", "1:3:abc", "1:2:def"):
                with self.assertRaises(ValueError):
                    fs.remove_owned(path, token)
            path.unlink.assert_not_called()
            fs.remove_owned(path, "1:2:abc")
            path.unlink.assert_called_once()

    def test_smb_uses_mount_mode(self):
        for kind in ("cifs", "smb3", "ext4"):
            with patch.object(fs, "filesystem", return_value=kind), \
                    patch.object(fs.tempfile, "mkstemp", return_value=(8, "temporary")), \
                    patch.object(os, "fdopen"), patch.object(os, "fchmod", create=True) as chmod, \
                    patch.object(fs, "identity", return_value="token"), patch.object(fs, "rename_new"):
                self.assertEqual(fs.publish(Path("mark"), b"complete"), "token")
                self.assertEqual(chmod.called, kind == "ext4")
