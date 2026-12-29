"""Offline checks for secret handling during Deploy scripts."""
import stat
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from gui.ssh_client import SSHClient
from restore.restore_config import env_values


class RemoteEnv(unittest.TestCase):
    def setUp(self):
        self.ssh = SSHClient("example", "user", "")
        self.ssh.exec = Mock(return_value=("/home/user\r\n", "", 0))
        self.ssh.upload_file = Mock()
        self.sftp = MagicMock()
        self.sftp.__enter__.return_value = self.sftp
        self.ssh._sftp = Mock(return_value=self.sftp)
        self.stream = self.sftp.open.return_value.__enter__.return_value
        self.stream.stat.return_value.st_mode = stat.S_IFREG | 0o600
        self.sftp.lstat.side_effect = self.attrs
        self.secret = "  a' # $HOME;$(echo xyz)\\\" Ю  "
        self.folder = "/home/user/bin x"
        self.target = self.folder + "/moodle-backup.env"

    def attrs(self, path):
        if path.endswith(("/settings", "/moodle-backup.env")):
            data = self.stream.write.call_args.args[0]
            return Mock(st_mode=stat.S_IFREG | 0o600, st_size=len(data))
        return Mock(st_mode=stat.S_IFDIR | 0o700)

    def publish(self):
        self.ssh.write_remote_env("~/bin x", "/var/www/a'b", "/store/$(echo x)",
                                  {"BACKUPER_EXTRA_DB_PASS": self.secret})

    def test_roundtrip(self):
        with patch.object(Path, "write_text", side_effect=AssertionError):
            self.publish()
        self.ssh.upload_file.assert_not_called()
        self.assertNotIn(self.secret, str(self.ssh.exec.call_args_list))
        self.assertNotIn("echo x", str(self.ssh.exec.call_args_list))
        stage = self.sftp.mkdir.call_args.args[0]
        self.sftp.mkdir.assert_called_once_with(stage, mode=0o700)
        self.sftp.open.assert_called_once_with(stage + "/settings", "wx")
        self.stream.chmod.assert_called_once_with(0o600)
        self.sftp.posix_rename.assert_called_once_with(stage + "/settings", self.target)
        self.sftp.remove.assert_not_called()
        self.sftp.rmdir.assert_called_once_with(stage)
        payload = self.stream.write.call_args.args[0].decode()
        self.assertNotIn("\r", payload)
        self.assertIn("BACKUPER_STORAGE_PATH='/store/$(echo x)'", payload)
        source = Mock()
        source.read_text.return_value = payload
        self.assertEqual(env_values(source), {"BACKUPER_LOCATION": "/var/www/a'b",
                                              "BACKUPER_EXTRA_DB_PASS": self.secret})

    def test_invalid_input_never_opens_session(self):
        for extra in ({"PATH": "x"}, {"BACKUPER_EXTRA_DB_PASS": "x\nY=z"},
                      {"BACKUPER_EXTRA_CODE": "a\rb"}, {"BACKUPER_EXTRA_DATA": "a\0b"}):
            with self.assertRaises(ValueError):
                self.ssh.write_remote_env("~/bin", "/site", "/data", extra)
        self.ssh._sftp.assert_not_called()
        self.ssh.exec.assert_not_called()

    def test_mode_failure_prevents_write(self):
        self.stream.stat.return_value.st_mode = stat.S_IFREG | 0o644
        with self.assertRaises(PermissionError):
            self.publish()
        self.stream.write.assert_not_called()
        self.sftp.posix_rename.assert_not_called()
        self.sftp.remove.assert_called_once_with(self.sftp.open.call_args.args[0])

    def test_private_directory_required(self):
        self.sftp.lstat.side_effect = None
        self.sftp.lstat.return_value.st_mode = stat.S_IFDIR | 0o755
        with self.assertRaises(PermissionError):
            self.publish()
        self.sftp.open.assert_not_called()

    def test_write_failure(self):
        self.stream.write.side_effect = OSError("full")
        with self.assertRaises(OSError):
            self.publish()
        self.sftp.remove.assert_called_once_with(self.sftp.open.call_args.args[0])
        self.sftp.posix_rename.assert_not_called()

    def test_no_nonatomic_fallback(self):
        self.sftp.posix_rename.side_effect = OSError("unsupported")
        with self.assertRaises(OSError):
            self.publish()
        self.sftp.rename.assert_not_called()
        self.sftp.remove.assert_called_once_with(self.sftp.open.call_args.args[0])
        self.sftp.rmdir.assert_called_once()

    def test_collision_not_removed(self):
        self.sftp.mkdir.side_effect = FileExistsError()
        with self.assertRaises(FileExistsError):
            self.publish()
        self.sftp.remove.assert_not_called()
        self.sftp.rmdir.assert_not_called()

    def test_check_published_file(self):
        self.sftp.lstat.side_effect = lambda path: (
            Mock(st_mode=stat.S_IFLNK | 0o777) if path == self.target else self.attrs(path))
        with self.assertRaises(OSError):
            self.publish()
        self.sftp.remove.assert_not_called()
