"""Run from the project root with python -B -m unittest restore.test_restore_config."""

import io
from pathlib import Path
import tempfile
import tarfile
import unittest
from unittest.mock import Mock, patch

from restore import restore_config as cfg


CONFIG = r"""<?php
// $CFG->dbhost = 'obsolete';
$CFG->dbhost = 'localhost';
$CFG->dbname = 'moodle';
$CFG->dbuser = 'user';
$CFG->dbpass = 'old;pass';
$CFG->dataroot = '/data';
"""


class RestoreSettings(unittest.TestCase):
    def test_cache_target(self):
        with tempfile.TemporaryDirectory() as folder:
            site = Path(folder)
            config = site / "config.php"
            config.write_text(CONFIG.replace("/data", site.as_posix()), encoding="utf-8")
            cfg.check_site(config, site)
            cfg.check_site(config, site, "localhost", "moodle")
            for target in [(site.parent,), (site, "other", "moodle"), (site, "localhost", "other")]:
                with self.assertRaises(ValueError):
                    cfg.check_site(config, *target)
            config.write_text(CONFIG.replace("'/data'", "getenv('DATA')"), encoding="utf-8")
            with self.assertRaises(ValueError):
                cfg.check_site(config, site)

    def setUp(self):
        self.folder = Mock()
        self.folder.__truediv__ = Mock(return_value=Mock())
        (self.folder / "manifest.json").read_text.return_value = '{"extra":{"database":"app"}}'
        self.live = Mock()
        self.live.read_text.return_value = CONFIG.replace("old;pass", "current")
        self.env = Mock()
        self.env.read_text.return_value = ""
        archived = patch.object(cfg, "archived_config", return_value=CONFIG)
        archived.start()
        self.addCleanup(archived.stop)

    def resolve(self, moodle=True, extra=True, **values):
        args = [values.get(k, "") for k in cfg.FIELDS + tuple("extra_" + f for f in cfg.FIELDS)]
        return cfg.resolve(self.folder, self.live, self.env, moodle, extra, args)

    def test_current_and_shared(self):
        self.assertEqual(self.resolve(), ["localhost", "moodle", "user", "current",
                                         "localhost", "app", "user", "current"])

    def test_clean_server(self):
        self.live.read_text.side_effect = FileNotFoundError
        self.assertEqual(self.resolve(extra=False)[3], "old;pass")

    def test_access_denied(self):
        self.live.read_text.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            self.resolve()

    def test_extra_env_and_overrides(self):
        self.env.read_text.return_value = (
            "BACKUPER_EXTRA_DB='app2'\nBACKUPER_EXTRA_DB_USER='other'\n"
            "BACKUPER_EXTRA_DB_PASS='a'\\''b # c'\n")
        self.assertEqual(self.resolve(moodle=False)[4:], ["localhost", "app2", "other", "a'b # c"])
        self.assertEqual(self.resolve(dbpass="new", extra_dbpass="override")[3::4], ["new", "override"])

    def test_host_override_does_not_forward_password(self):
        self.assertEqual(self.resolve(dbhost="different")[3], "")

    def test_independent_extra(self):
        self.live.read_text.side_effect = PermissionError
        self.env.read_text.return_value = (
            "BACKUPER_EXTRA_DB=app\nBACKUPER_EXTRA_DB_HOST=db\n"
            "BACKUPER_EXTRA_DB_USER=other\nBACKUPER_EXTRA_DB_PASS=secret\n")
        self.assertEqual(self.resolve(moodle=False)[4:], ["db", "app", "other", "secret"])

    def test_unselected_database_is_protected(self):
        for host in ("localhost", "127.0.0.1"):
            with self.assertRaises(ValueError):
                self.resolve(moodle=False, extra_dbhost=host, extra_dbname="moodle",
                             extra_dbuser="other", extra_dbpass="override")
        with self.assertRaises(ValueError):
            self.resolve(extra=False, dbname="app")

    def test_collision(self):
        with self.assertRaises(ValueError):
            self.resolve(extra_dbname="moodle")

    def test_update(self):
        password = " a;'b\\c$1# "
        cfg.update(self.live, ["localhost", "moodle", "user", password, "/new", ""])
        content = self.live.write_text.call_args[0][0]
        self.assertIn("// $CFG->dbhost = 'obsolete';", content)
        self.assertEqual(cfg.decode(cfg.literals(content)["dbpass"]["value"]), password)
        self.assertIn("'/new'", content)


class Archive(unittest.TestCase):
    def test_top_level_config(self):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w:gz") as tar:
            for name in ("site/sub/config.php", "site/config.php"):
                item = tarfile.TarInfo(name)
                item.size = len(name)
                tar.addfile(item, io.BytesIO(name.encode()))
        data.seek(0)
        with patch("builtins.open", return_value=data):
            self.assertEqual(cfg.archived_config("archive.tar.gz"), "site/config.php")
