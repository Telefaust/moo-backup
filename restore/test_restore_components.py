import itertools
import json
import unittest
from unittest.mock import Mock, patch

from restore import restore_config
from restore.restore_components import AVAILABLE, FILES, inventory, select


class Components(unittest.TestCase):
    def test_inventory_matrix(self):
        keys = tuple(FILES)
        combinations = [{k for i, k in enumerate(keys) if mask & (1 << i)} for mask in range(64)]
        for declared, actual in itertools.product(combinations[1:], combinations):
            manifest = {"components": [FILES[k] for k in declared],
                        "extra": {"files": [FILES[k] for k in declared if k.startswith("extra")]}}
            items = inventory(json.dumps(manifest), {FILES[k] for k in actual})
            self.assertEqual(set(items), declared | actual)
            self.assertEqual({k for k in items if items[k] == AVAILABLE}, declared & actual)
            for key in keys:
                if key in declared & actual:
                    self.assertEqual(select(items, components=key), [key])
                else:
                    with self.assertRaises(ValueError):
                        select(items, components=key)

    def test_legacy_and_unexpected_extra(self):
        moodle = ["database", "moodlecode", "moodledata"]
        raw = json.dumps({"components": [FILES[k] for k in moodle] + ["manifest.json"]})
        items = inventory(raw, set(FILES.values()))
        self.assertEqual(select(items), moodle)
        self.assertEqual(select(items, "moodle", True), moodle[1:])
        with self.assertRaises(ValueError):
            select(items, "extra")

    def test_all_extra_missing(self):
        items = inventory(json.dumps({"components": list(FILES.values())}),
                          {v for k, v in FILES.items() if not k.startswith("extra")})
        self.assertEqual(select(items, "moodle"), list(FILES)[:3])
        with self.assertRaisesRegex(ValueError, "extrabase.sql.gz"):
            select(items)

    def test_disagreeing_lists_block_only_affected_items(self):
        raw = json.dumps({"components": ["database.sql.gz", "extrabase.sql.gz"],
                          "extra": {"files": ["extradata.tar.gz"]}})
        items = inventory(raw, set(FILES.values()))
        self.assertEqual(select(items, components="database"), ["database"])
        for key in ("extrabase", "extradata"):
            with self.assertRaisesRegex(ValueError, "Manifest conflict"):
                select(items, components=key)

    def test_invalid_manifest_or_request(self):
        for raw in ("{", "null", "{}", '{"components":[]}', '{"components":"database.sql.gz"}',
                    '{"components":["database.sql.gz"],"extra":{"files":false}}'):
            with self.assertRaises(ValueError):
                inventory(raw, set())
        for request in ("database,database", "", "unknown", "extrabase,"):
            with self.assertRaises(ValueError):
                select({"database": AVAILABLE}, components=request)

    def test_database_without_code(self):
        folder = Mock()
        folder.__truediv__ = Mock(return_value=Mock())
        (folder / "manifest.json").read_text.return_value = json.dumps({
            "components": ["database.sql.gz"], "dbhost": "db", "dbname": "lms", "dbuser": "user"})
        config = Mock()
        config.read_text.side_effect = FileNotFoundError
        with patch.object(restore_config, "local_inventory", return_value={"database": AVAILABLE}), \
                patch.object(restore_config, "archived_config") as archive:
            values = restore_config.resolve(folder, config, Mock(**{"is_file.return_value": False}), True, False,
                                            ["", "", "", "manual", "", "", "", ""], code=False)
            self.assertEqual(values[:4], ["db", "lms", "user", "manual"])
            archive.assert_not_called()
