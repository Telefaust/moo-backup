"""Tests for Moodle proxy selection and staged config changes."""

import unittest
from pathlib import Path
from unittest.mock import patch

from restore import restore_access as access


def config(url, flags=""):
    return (
        "<?php\n"
        "$CFG = new stdClass();\n"
        f"$CFG->wwwroot = '{url}';\n"
        f"{flags}"
        "require_once(__DIR__ . '/lib/setup.php');\n"
    )


class RestoreAccess(unittest.TestCase):
    def resolve(self, local=None, url="", ssl="auto", reverse="auto", has_db=True):
        archived = config("https://old.example", "$CFG->sslproxy = true;\n")
        with patch.object(access, "archived_config", return_value=archived), \
                patch.object(Path, "is_file", return_value=local is not None), \
                patch.object(Path, "is_symlink", return_value=False), \
                patch.object(Path, "read_text", return_value=local):
            return access.resolve(Path("backup"), Path("site"), url, ssl, reverse, has_db)

    def test_https_uses_local_flags_for_another_host(self):
        local = config("https://site.example", "$CFG->reverseproxy = TRUE;\n")
        self.assertEqual(self.resolve(local, "https://new.example"), ("off", "on"))

    def test_code_only_preserves_current_wwwroot(self):
        local = config("http://site.example", "$CFG->reverseproxy = true;\n")
        self.assertEqual(self.resolve(local, has_db=False), ("off", "on"))
        self.assertEqual(self.resolve(local, has_db=True), ("on", "on"))

    def test_new_https_without_compatible_local_requires_choice(self):
        for local in (None, config("http://site.example")):
            with self.subTest(local=local), self.assertRaises(access.ChooseProxy):
                self.resolve(local, "https://new.example")

    def test_explicit_modes(self):
        local = config("http://site.example", "$CFG->reverseproxy = true;\n")
        url = "https://new.example"
        self.assertEqual(self.resolve(local, url, "local"), ("off", "on"))
        self.assertEqual(self.resolve(local, url, "archive", "off"), ("on", "off"))
        self.assertEqual(self.resolve(None, url, "direct", "on"), ("off", "on"))
        self.assertEqual(self.resolve(None, url, "tls"), ("on", "off"))
        with self.assertRaises(ValueError):
            self.resolve(None, "http://new.example", "tls")

    def test_invalid_requested_urls(self):
        for url in ("//site.example", "https://", "https://user@site.example",
                    "https://site.example/", "https://site.example/#",
                    "https://site.example?", "https://site.example/a b",
                    "https://site.example:wrong"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.resolve(None, url)

    def test_apply_literal_flags_and_ignore_comments(self):
        original = config("https://site.example", (
            "// $CFG->reverseproxy = true;\n"
            "$CFG->sslproxy = FALSE;\n"
        ))
        rewritten = self.apply(original, "on", "off")
        self.assertIn("// $CFG->reverseproxy = true;\n", rewritten)
        self.assertIn("$CFG->sslproxy = true;\n", rewritten)
        self.assertIn("$CFG->reverseproxy = false;\nrequire_once", rewritten)
        self.assertEqual(self.apply(rewritten, "on", "off"), rewritten)

    def test_apply_rejects_nonliteral_assignments(self):
        for flags in ("$CFG->sslproxy = getenv('SSL');\n",
                      "$CFG->sslproxy = false; $CFG->sslproxy = true;\n",
                      "if ($enable) $CFG->sslproxy = true;\n",
                      "$CFG->sslproxy |= true;\n"):
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                self.apply(config("https://site.example", flags), "on", "off")

    def test_apply_rejects_http_with_sslproxy(self):
        with self.assertRaises(ValueError):
            self.apply(config("http://site.example"), "on", "off")

    def apply(self, content, ssl, reverse):
        path = unittest.mock.MagicMock()
        stream = path.open.return_value.__enter__.return_value
        stream.read.return_value = content
        access.apply_access(path, ssl, reverse)
        return stream.write.call_args.args[0]


if __name__ == "__main__":
    unittest.main()
