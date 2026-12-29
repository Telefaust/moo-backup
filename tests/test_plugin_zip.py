"""The portable installer must preserve Toolboard's complete file inventory."""
from pathlib import Path
import runpy
import tempfile
import unittest
import zipfile


ROOT = Path(__file__).resolve().parents[1]


class PluginPackageTests(unittest.TestCase):
    def test_delivery_matches_portable(self):
        delivery = runpy.run_path(str(ROOT / "coordination/build-zip.py"))
        portable = runpy.run_path(str(ROOT / "moodle-plugin/build-zip.py"))
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            portable["main"].__globals__["DIST"] = folder
            portable["main"]()
            for kind in ("local", "quizaccess"):
                component = kind + "_backupnotice"
                version, _, expected = delivery["build_plugin"](component, kind)
                archive = folder / f"{component}_moodle40-{version}.zip"
                self.assertEqual(archive.read_bytes(), expected)
                with zipfile.ZipFile(archive) as plugin:
                    self.assertEqual(plugin.read("backupnotice/LICENSE.txt"),
                                     (ROOT / "moodle-plugin/LICENSE.txt").read_bytes())
