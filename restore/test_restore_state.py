"""Previous-state checks without live databases or filesystem changes."""

import gzip
import io
import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock, mock_open, patch

from restore import restore_files as files, restore_state as state


class PreviousStateTests(unittest.TestCase):
    def snapshot(self, *keys):
        values = ["db1", "moodle", "user", "private1", "/data", "",
                  "db2", "app", "other", "private2"]
        return state.PreviousState(Path("storage") / "source", "20261224-123456", keys, values, True)

    def test_selected_only(self):
        extra = self.snapshot("extrabase", "extracode")
        self.assertEqual(extra.credentials, {"extrabase": ["db2", "app", "other", "private2"]})
        self.assertEqual(self.snapshot("moodlecode", "extradata").credentials, {})
        self.assertEqual(list(self.snapshot("database").credentials), ["database"])

    @patch.object(state, "client_args", return_value=Mock())
    def test_missing_requires_explicit_create(self, options):
        from contextlib import nullcontext
        credentials = self.snapshot("database").credentials["database"]
        options.side_effect = lambda _: nullcontext([])
        failure = Mock(returncode=1, stderr=b"ERROR 1049 (42000): Unknown database")
        with patch.object(state.subprocess, "run", return_value=failure):
            self.assertIsNone(state.estimate(credentials, True))
            with self.assertRaises(ValueError):
                state.estimate(credentials, False)
            failure.stderr = b"ERROR 1044 (42000): Access denied"
            with self.assertRaises(ValueError):
                state.estimate(credentials, True)

    def test_gzip(self):
        archive = gzip.compress(b"CREATE TABLE t(id int);")
        for data in (archive, archive[:-4], gzip.compress(b""), b"bad"):
            with self.subTest(data=data), patch("builtins.open", return_value=io.BytesIO(data)):
                if data == archive:
                    state.verify_dump(Path("dump.gz"))
                else:
                    with self.assertRaises((ValueError, EOFError, OSError)):
                        state.verify_dump(Path("dump.gz"))

    def test_snapshot_manifest(self):
        snap = self.snapshot("database", "extrabase")
        tree = files.Tree("moodledata", Path("data"), "rsync", Path("stage"), True,
                          previous=Path("data.pre-restore-20261224-123456"), identity=(1, 2))
        writer = mock_open()
        with patch.object(state, "estimate", side_effect=[12345, None, None]), \
                patch.object(state, "dump_tools"), patch.object(state.os, "access", return_value=True), \
                patch.object(state.os.path, "lexists", return_value=False), \
                patch.object(Path, "mkdir"), patch.object(Path, "open", writer), \
                patch.object(Path, "replace"), patch.object(state.os, "fsync"), \
                patch.object(state, "dump_database") as dump:
            self.assertEqual(snap.estimate_bytes(), 65536 + 12345)
            snap.save([tree])
            dump.assert_called_once_with(snap.credentials["database"], snap.directory / "database.sql.gz")
            raw = "".join(call.args[0] for call in writer().write.call_args_list)
            self.assertNotIn("private", raw)
            manifest = json.loads(raw)
            self.assertEqual(manifest["files"]["moodledata"]["previous"], str(tree.previous))
            self.assertFalse(manifest["databases"]["extrabase"]["existed"])
            self.assertIsNone(manifest["databases"]["extrabase"]["dump"])
            self.assertEqual(manifest["status"], "prepared")

    def test_failed_second_dump_stops_publication(self):
        snap = self.snapshot("database", "extrabase")
        snap.databases = {k: {"existed": True, "dump": k + ".sql.gz"} for k in snap.credentials}
        failure = subprocess.CalledProcessError(2, "mysqldump")
        with patch.object(files, "check_space"), patch.object(Path, "mkdir"), \
                patch.object(state, "dump_database", side_effect=[None, failure]), \
                patch.object(snap, "write_manifest") as manifest, patch.object(files, "publish") as publish:
            with self.assertRaises(subprocess.CalledProcessError):
                files.restore(snap.folder, [], True, False, [], snap)
            publish.assert_not_called()
            manifest.assert_not_called()

    def test_dry_run(self):
        snap = Mock()
        with patch.object(files, "check_space") as space, patch.object(files, "publish") as publish:
            files.restore(Path("backup"), [], True, True, [], snap)
            space.assert_called_once_with([], snap)
            snap.save.assert_not_called()
            publish.assert_not_called()

    def test_dump_and_staging_share_space(self):
        snap = self.snapshot("database")
        tree = files.Tree("moodlecode", Path("site"), "rename", Path("stage"), False, size=70)
        with patch.object(snap, "estimate_bytes", return_value=60), \
                patch.object(files, "existing", side_effect=lambda p: p), \
                patch.object(Path, "stat", return_value=Mock(st_dev=1)), \
                patch.object(files.shutil, "disk_usage", return_value=Mock(free=100)):
            with self.assertRaisesRegex(ValueError, "Insufficient"):
                files.check_space([tree], snap)
