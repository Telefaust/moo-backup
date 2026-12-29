"""Offline regression checks for shared client options."""
import os
import unittest
from unittest.mock import Mock, patch

from restore import restore_config as cfg, restore_state as state
from db_options import defaults, endpoint


CONFIG = """<?php
$CFG->dbhost = 'localhost';
$CFG->dbname = 'site';
$CFG->dbuser = 'user';
$CFG->dbpass = 'secret';
$CFG->dataroot = '/data';
"""
TCP = CONFIG + "$CFG->dboptions = array('dbport'=>3307, 'dbsocket'=>'', 'dbpersist'=>0,);"
SOCKET = CONFIG + "$CFG->dboptions = ['dbsocket'=>'/srv/my sql.sock'];"


class Options(unittest.TestCase):
    def test_roundtrip(self):
        for source in (CONFIG, TCP, SOCKET, CONFIG + "$CFG->dboptions['dbport'] = '3309';"):
            for target in (("", ""), ("3310", ""), ("", "/run/a'b.sock")):
                updated = endpoint(source, target)
                self.assertEqual(endpoint(updated), target)
                if source == TCP:
                    self.assertIn("'dbpersist'=>0", updated)

    def test_reject_ambiguous(self):
        for value in ("getenv('DB')", "['dbport'=>$port]", "['dbport'=>3307,'dbport'=>3306]",
                      "['dbport'=>65536]", "['dbsocket'=>'relative']", "['dbport'=>1,'dbsocket'=>'/x']"):
            with self.assertRaises(ValueError):
                endpoint(CONFIG + "$CFG->dboptions = " + value + ";")

    def test_password(self):
        self.assertIn('password=" #a;\\\\n\\" "\n', defaults("localhost", "u", ' #a;\\n" '))
        for bad in ("\r", "\n", "\0"):
            with self.assertRaises(ValueError):
                defaults("db", "user", bad + "port=1")

    def test_previous_db(self):
        with patch.dict(os.environ, MOO_DB_HOST="localhost", MOO_DB_SOCKET="/a.sock", MOO_DB_PORT=""):
            with patch.object(state.tempfile, "NamedTemporaryFile") as tmp:
                with state.client_args(("localhost", "site", "user", "private")) as args:
                    self.assertNotIn("private", str(args))
                    written = tmp.return_value.__enter__.return_value.write.call_args[0][0]
                    self.assertIn('socket="/a.sock"', written)
                    self.assertIn('protocol="socket"', written)
            self.assertEqual(cfg.target_transport("other"), ("", ""))

    def test_local_precedence_and_update(self):
        folder, config, env = Mock(), Mock(), Mock()
        folder.__truediv__ = Mock(return_value=Mock())
        (folder / "manifest.json").read_text.return_value = "{}"
        config.read_text.return_value = TCP
        env.is_file.return_value = False
        with patch.object(cfg, "archived_config", return_value=SOCKET):
            result = cfg.resolve(folder, config, env, True, False, [""]*3 + ["new"] + [""]*4,
                                 overrides=[])
        self.assertEqual(result[8:], ["3307", ""])
        config.read_text.return_value = SOCKET
        with patch.dict(os.environ, MOO_DB_HOST="localhost", MOO_DB_PORT="3307", MOO_DB_SOCKET=""):
            cfg.update(config, result[:4])
        self.assertEqual(endpoint(config.write_text.call_args[0][0]), ("3307", ""))

    def test_explicit_and_partial(self):
        args = ["localhost", "site", "u", "p", "", "", "", ""]
        with self.assertRaises(ValueError):
            cfg.transport(SOCKET, False, SOCKET, args, True)
        with self.assertRaises(ValueError):
            cfg.transport(TCP, True, None, args, True, "3308")
        self.assertEqual(cfg.transport(SOCKET, False, SOCKET, args, True, "3308"), ("3308", ""))
        self.assertIn('protocol="tcp"', defaults("db", "u", "p", "3308"))
        with self.assertRaises(ValueError):
            defaults("remote", "u", "p", "", "/tmp/mysql.sock")
