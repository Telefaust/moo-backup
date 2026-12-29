"""Offline portable distribution checks. Run with unittest discover -s tests."""
from pathlib import Path
import runpy
import shutil
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import portable_package as package


class PortableTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(dir=package.ROOT)
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def test_existing_private_data_blocks_rebuild(self):
        for name in ("gui/profiles.json", "gui/keys/customer", "remote/moodle-backup.env",
                     "restore/__pycache__/local.pyc", "_internal/token.PPK"):
            folder = self.root / str(len(list(self.root.iterdir())))
            path = folder / name
            path.parent.mkdir(parents=True)
            path.write_bytes(b"test")
            with patch.object(package, "DIST", folder), self.assertRaises(ValueError):
                package.preflight()
            self.assertEqual(path.read_bytes(), b"test")

    def test_modified_example(self):
        name = "remote/moodle-backup.env.example"
        (self.root / "remote").mkdir()
        (self.root / name).write_bytes(b"custom settings")
        with patch.multiple(package, ROOT=self.root, FILES={name}, DIST=self.root / "out"):
            with self.assertRaisesRegex(ValueError, "template"):
                package.preflight()

    def test_archive_must_match(self):
        path = self.root / "portable.zip"
        with ZipFile(path, "w") as archive:
            archive.writestr("Moo-backup/gui/keys/", b"")
            archive.writestr("Moo-backup/VERSION", b"test")
        package.verify(path, {"VERSION"})
        with self.assertRaises(ValueError):
            package.verify(path, {"VERSION", "missing"})
        with ZipFile(path, "a") as archive:
            archive.writestr("Moo-backup/gui/keys/local", b"test")
        with self.assertRaises(ValueError):
            package.verify(path, {"VERSION"})

    def test_build_with_untracked_secrets(self):
        dist = self.root / "dist/Moo-backup"
        for name in package.FILES:
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(package.ROOT / name, target)
        for kind in package.PLUGINS:
            source = Path("moodle-plugin") / kind / "backupnotice"
            shutil.copytree(package.ROOT / source, self.root / source)
        builder = runpy.run_path(str(package.ROOT / "moodle-plugin/build-zip.py"))["main"]
        builder.__globals__["DIST"] = self.root / "moodle-plugin/dist"
        builder()
        for name in ("remote/moodle-backup.env", "remote/lib/local.sh", "restore/debug.py",
                     "gui/profiles.json", "gui/keys/customer"):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"fixture-private")
        for name in ("PORTABLE.txt", "Moo-backup.exe", "_internal/base_library.zip",
                     "_internal/_tkinter.pyd", "_internal/_tk_data/tk.tcl"):
            target = dist / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"stub")
        archive = self.root / "result.zip"
        archive.write_bytes(b"previous")
        with patch.multiple(package, ROOT=self.root, DIST=dist):
            with self.assertRaisesRegex(ValueError, "runtime"):
                package.package(archive)
            self.assertEqual(archive.read_bytes(), b"previous")
            (dist / "_internal/_tcl_data").mkdir()
            (dist / "_internal/_tcl_data/init.tcl").write_bytes(b"stub")
            package.package(archive)
        with ZipFile(archive) as z:
            for name in z.namelist():
                self.assertNotIn(b"fixture-private", z.read(name))
            for name in package.FILES:
                self.assertEqual(z.read("Moo-backup/" + name), (package.ROOT / name).read_bytes())
