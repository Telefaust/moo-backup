"""In-memory restore tests. No real targets are modified."""

import io
import subprocess
import tarfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from restore import restore_files as files
from restore.restore_components import local_inventory, select


class ArchiveTests(unittest.TestCase):
    def test_missing_extra(self):
        manifest = '{"components":["moodledata.tar.gz","extracode.tar.gz","extradata.tar.gz"],"extra":{"files":["extracode.tar.gz","extradata.tar.gz"]}}'
        with patch.object(Path, "read_bytes", return_value=manifest), \
                patch.object(Path, "is_file", lambda p: p.name != "extradata.tar.gz"):
            with self.assertRaisesRegex(ValueError, "extradata"):
                select(local_inventory(Path("backup")))
            select(local_inventory(Path("backup")), "moodle")

    def test_unselected_target_is_protected(self):
        root = Path.cwd()
        with patch.object(files, "mounts", return_value=set()):
            for key, other in (("extracode", "moodlecode"), ("moodlecode", "extradata")):
                with self.assertRaisesRegex(ValueError, "overlaps protected"):
                    files.plan(root / "backup", {key: str(root / "site" / "sub")}, False,
                               protected={other: [str(root / "site")]})

    def test_changed_target(self):
        tree = files.Tree("extracode", Path.cwd(), "rename", Path.cwd(), True, identity=(1, 2))
        temp = Mock()
        temp.__enter__ = Mock(return_value="stage")
        temp.__exit__ = Mock(return_value=False)
        with patch.object(files, "inspect_archive", return_value=("original", 20)), \
                patch.object(files, "check_space"), patch.object(files, "publish") as publish, \
                patch.object(files.tempfile, "TemporaryDirectory", return_value=temp), \
                patch.object(Path, "is_symlink", return_value=False), \
                patch.object(Path, "is_dir", return_value=True), patch.object(files, "mounts", return_value=set()), \
                patch.object(files, "identity", return_value=(1, 3)), patch.object(files.subprocess, "run"):
            with self.assertRaisesRegex(ValueError, "changed"):
                files.restore(Path("backup"), [tree], False, False, [])
            publish.assert_not_called()

    def inspect(self, *names):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w:gz") as tar:
            for name in names:
                item = tarfile.TarInfo(name)
                item.size = 3
                tar.addfile(item, io.BytesIO(b"abc"))
        data.seek(0)
        with patch("builtins.open", return_value=data):
            return files.inspect_archive("test.tar.gz")

    def test_original_name(self):
        root, size = self.inspect("original/config.php", "original/lib/setup.php")
        self.assertEqual(root, "original")
        self.assertGreaterEqual(size, 6)

    def test_invalid_archive(self):
        for names in [("a/config.php", "b/file"), ("a/../file",), ("/a/file",), ()]:
            with self.subTest(names=names), self.assertRaises(ValueError):
                self.inspect(*names)

    def test_last_archive_failure(self):
        trees = [files.Tree(key, Path("new"), "rename", Path("."), False)
                 for key in ("extracode", "extradata")]
        temp = Mock()
        temp.__enter__ = Mock(return_value="stage")
        temp.__exit__ = Mock(return_value=False)
        with patch.object(files, "inspect_archive", return_value=("original", 20)), \
                patch.object(files, "check_space"), patch.object(files, "publish") as publish, \
                patch.object(files.tempfile, "TemporaryDirectory", return_value=temp), \
                patch.object(Path, "is_symlink", return_value=False), \
                patch.object(Path, "is_dir", return_value=True), \
                patch.object(files.subprocess, "run", side_effect=[None, subprocess.CalledProcessError(2, "tar")]):
            with self.assertRaises(subprocess.CalledProcessError):
                files.restore(Path("backup"), trees, False, False, [])
            publish.assert_not_called()


class TargetTests(unittest.TestCase):
    def setUp(self):
        self.root = Path.cwd()
        self.folder = self.root / "backup"
        self.code = self.root / "site-test"
        for target, attr, result in [(files, "mounts", set()), (files, "is_cifs", False),
                                     (files.os, "access", True),
                                     (Path, "is_mount", False), (Path, "exists", True),
                                     (Path, "is_dir", True), (Path, "is_symlink", False),
                                     (Path, "iterdir", iter(())), (files.os.path, "lexists", False)]:
            stub = patch.object(target, attr, return_value=result)
            stub.start()
            self.addCleanup(stub.stop)

    def test_cifs_uses_local_stage_and_skips_timestamps(self):
        data = self.root / "data"
        with patch.object(files, "is_cifs", side_effect=lambda path: path == data), \
                patch.object(files.tempfile, "gettempdir", return_value=str(self.root / "tmp")), \
                patch.object(subprocess, "run") as run:
            tree, = files.plan(self.folder, {"moodledata": str(data)}, False)
            self.assertEqual(tree.stage_parent, self.root / "tmp")
            files.sync(self.folder, data, replace=True, moodledata=True)
            self.assertIn("--no-times", run.call_args.args[0])
            self.assertIn("--checksum", run.call_args.args[0])

    def test_methods(self):
        paths = {"moodlecode": str(self.code), "moodledata": str(self.root / "data")}
        code, data = files.plan(self.folder, paths, True)
        self.assertEqual((code.method, data.method), ("rename", "rsync"))
        self.assertTrue(code.previous.name.startswith("site-test.pre-restore-"))
        self.assertTrue(data.previous.name.startswith("data.pre-restore-"))
        with patch.object(files, "mounts", return_value={self.code}):
            self.assertEqual(files.plan(self.folder, paths, False)[0].method, "rsync")

    def test_overlap(self):
        for target in (self.code, self.code / "data", self.folder / "data", self.root):
            with self.subTest(target=target), self.assertRaises(ValueError):
                files.plan(self.folder, {"moodlecode": str(self.code), "extradata": str(target)}, False)

    def test_space_on_shared_volume(self):
        tree = files.Tree("extradata", self.code, "rsync", self.root, False, size=60)
        with patch.object(Path, "stat", return_value=Mock(st_dev=1)), \
                patch.object(files.shutil, "disk_usage", return_value=Mock(free=100)):
            with self.assertRaisesRegex(ValueError, "Insufficient"):
                files.check_space([tree])

    def test_only_staged_name_is_moved(self):
        tree = files.Tree("moodlecode", self.code, "rename", self.root, True,
                          self.root / "previous", self.root / "stage" / "original")
        with patch.object(Path, "rename", autospec=True) as move, patch.object(Path, "mkdir"), \
                patch.object(files.shutil, "rmtree") as remove:
            files.publish([tree], True)
            self.assertEqual([call.args for call in move.call_args_list],
                             [(self.code, tree.previous), (tree.staged, self.code)])
            remove.assert_not_called()

    def test_sync_delete_only_on_destination(self):
        with patch.object(files.subprocess, "run") as run:
            files.sync(self.code, self.folder)
            files.sync(self.folder, self.code, True)
            self.assertNotIn("--delete-after", run.call_args_list[0].args[0])
            self.assertIn("--delete-after", run.call_args_list[1].args[0])

    def test_reserved_names_excluded_from_data_and_previous_state(self):
        with patch.object(files.subprocess, "run") as run:
            files.sync(self.code, self.folder, moodledata=True)
            files.sync(self.folder, self.code, replace=True, moodledata=True)
            files.sync(self.code, self.folder, replace=True)
        for call in run.call_args_list[:2]:
            args = call.args[0]
            for name in files.SITE_FILES:
                self.assertIn("--exclude=/" + name, args)
            self.assertNotIn("--delete-excluded", args)
        self.assertNotIn("--exclude=/.quiz-start.lock", run.call_args_list[2].args[0])

    def test_locks_do_not_trigger_overwrite_confirmation(self):
        entries = [self.code / ".moo-operation.lock", self.code / ".quiz-start.lock"]
        with patch.object(Path, "iterdir", return_value=entries):
            self.assertFalse(files.populated_target(self.code, "moodledata"))
            self.assertTrue(files.populated_target(self.code, "extradata"))
            entries.append(self.code / "filedir")
            self.assertTrue(files.populated_target(self.code, "moodledata"))

    def test_no_swapping_ancestor_of_lock_directory(self):
        with patch.dict(files.os.environ, {"MOO_SITE_ROOT": str(self.code / "data")}):
            with self.assertRaisesRegex(ValueError, "site lock"):
                files.plan(self.folder, {"extracode": str(self.code)}, False)
            with self.assertRaisesRegex(ValueError, "locked dataroot"):
                files.plan(self.folder, {"moodledata": str(self.code)}, False)
