import unittest
from unittest.mock import Mock

from gui.restore_python import ensure_dependency, ensure_python


class PythonCheck(unittest.TestCase):
    def setUp(self):
        self.marker = "@PYTHON|3.6.8|sudo|dnf install -y python39|Rocky Linux 8"
        self.statuses = [7, 0, 0]
        self.calls = []
        self.messages = []
        self.confirm = Mock(return_value="test password")

    def exec_without_pty(self, command, log, payload=b""):
        self.calls.append((command, payload))
        code = self.statuses.pop(0)
        if code in (7, 8):
            log(self.marker)
        return code

    def check(self):
        return ensure_python(self, "/bin/restore", self.messages.append, self.confirm)

    def test_available(self):
        self.statuses = [0]
        self.assertTrue(self.check())
        self.confirm.assert_not_called()

    def test_rsync(self):
        self.marker = "@RSYNC|missing|sudo|apt-get install -y --no-remove rsync|Debian"
        self.statuses = [8, 0, 0]
        self.assertTrue(ensure_dependency(self, "/bin/restore", self.messages.append, self.confirm, "rsync"))
        self.assertIn("--check-rsync", self.calls[0][0])
        self.assertEqual(self.calls[0], self.calls[2])
        self.assertEqual(self.calls[1][0], "sudo -S -p '' -- apt-get install -y --no-remove rsync")

    def test_rsync_cancel(self):
        self.marker = "@RSYNC|missing|root|apk add rsync|Alpine"
        self.statuses = [8]
        self.confirm.return_value = None
        self.assertFalse(ensure_dependency(self, "/bin/restore", self.messages.append, self.confirm, "rsync"))
        self.assertEqual(len(self.calls), 1)

    def test_cancel(self):
        self.confirm.return_value = None
        self.assertFalse(self.check())
        self.assertEqual(len(self.calls), 1)

    def test_sudo_and_recheck(self):
        self.assertTrue(self.check())
        self.assertEqual(self.calls[0], self.calls[2])
        self.assertEqual(self.calls[1], ("sudo -S -p '' -- dnf install -y python39", b"test password\n"))
        self.assertNotIn("test password", str(self.messages))

    def test_root(self):
        self.marker = self.marker.replace("|sudo|", "|root|")
        self.assertTrue(self.check())
        self.assertEqual(self.calls[1], ("dnf install -y python39", b""))

    def test_passwordless_sudo_failure(self):
        self.confirm.return_value = ""
        self.statuses = [7, 1]
        with self.assertRaisesRegex(RuntimeError, "installation failed"):
            self.check()
        self.assertEqual(self.calls[1], ("sudo -n -- dnf install -y python39", b""))

    def test_still_old(self):
        self.statuses = [7, 0, 7]
        with self.assertRaisesRegex(RuntimeError, "still unavailable"):
            self.check()

    def test_unrecognized_command(self):
        self.marker = self.marker.replace("python39", "unexpected")
        with self.assertRaisesRegex(RuntimeError, "Unsupported"):
            self.check()
        self.confirm.assert_not_called()
