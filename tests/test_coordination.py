"""Portable S4.0 contract vectors. No network, Moodle or site access."""
import hashlib
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures"
if not FIXTURES.is_dir():
    FIXTURES = ROOT / "coordination/fixtures"


def unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate key")
    return data


def invalid(_):
    raise ValueError("invalid number")


def parse(text):
    try:
        obj = json.loads(text, object_pairs_hook=unique, parse_constant=invalid)
        return obj if isinstance(obj, dict) else {}
    except (ValueError, RecursionError):
        return {}


def lock_decision(case):
    event = parse(case["events"])
    if type(event.get("rc")) is not int:
        return "stop"
    if (event.get("phase") == "callback" and event.get("reason") == "CALLBACK_ENTER"
            and event.get("callback_started") is True and event["rc"] == 0):
        return "entered"
    if (event.get("phase") == "lock" and event.get("callback_started") is False
            and event.get("reason") in ("OPERATION_BUSY", "QUIZ_START_BUSY")
            and case["process_rc"] == event["rc"] == 75):
        return "retry_eligible"
    return "stop"


def guard_decision(case):
    body = parse(case["stdout"])
    n = body.get("count")
    if body.get("ok") is True and body.get("reason") is None and type(n) is int:
        if case["rc"] == 0 and n == 0:
            return "zero"
        if case["rc"] == 75 and n > 0:
            return "wait"
    return "abort"


def timing_decision(case):
    if case["cancelled"]:
        return "cancel"
    if case["decision_ms"] >= case["deadline_ms"]:
        return "timeout"
    since = None
    for now, count in case["observations"]:
        if count:
            since = None
        elif since is None:
            since = now
    return "apply_eligible" if since is not None and now - since >= 2000 else "hold"


def environment_decision(case):
    # Synthetic site policy. Compare types as well as values, allowing future fields.
    expected = load("env-ok")
    body = parse(case["stdout"])
    if body.get("filesystem") == "cifs":
        expected["filesystem"] = "cifs"
    local = body.get("plugins", {}).get("local_backupnotice", {})
    if local.get("enabled") is True:
        expected["plugins"]["local_backupnotice"].update(enabled=True, enabled_applicable=True)
        local.setdefault("enabled_applicable", True)

    def matches(want, got):
        if type(want) is not type(got):
            return False
        if isinstance(want, dict):
            return all(k in got and matches(v, got[k]) for k, v in want.items())
        return want == got

    return "ready" if case["rc"] == 0 and matches(expected, body) else "reject"


def load(name):
    return json.loads((FIXTURES / (name + ".json")).read_text(encoding="utf-8"))


class CoordinationTests(unittest.TestCase):
    def test_vectors(self):
        seen = set()
        for name, decide in (("guard", guard_decision), ("env", environment_decision),
                             ("timing", timing_decision), ("lock", lock_decision)):
            for case in load(name + "-cases"):
                with self.subTest(case=case["id"]):
                    self.assertNotIn(case["id"], seen)
                    seen.add(case["id"])
                    self.assertEqual(decide(case), case["expected"])
        self.assertEqual(len(seen), 68)

    def test_old_quizaccess(self):
        for fields in (("versiondisk",), ("versiondb",), ("versiondisk", "versiondb")):
            env = load("env-ok")
            for key in fields:
                env["plugins"]["quizaccess_backupnotice"][key] = 2026122400
            self.assertEqual(environment_decision({"stdout": json.dumps(env), "rc": 0}), "reject")

    def test_rc4_requires_coordinated_upgrade(self):
        for old_library, old_plugin in ((True, False), (False, True), (True, True)):
            env = load("env-ok")
            if old_library:
                env["library_version"] = "1.0.0-rc.4"
            if old_plugin:
                env["plugins"]["quizaccess_backupnotice"].update(
                    versiondisk=2026122801, versiondb=2026122801)
            self.assertEqual(environment_decision({"stdout": json.dumps(env), "rc": 0}), "reject")

    def test_delivery(self):
        if not (ROOT / "MANIFEST.json").exists():
            self.skipTest("Run in extracted library")
        manifest = parse((ROOT / "MANIFEST.json").read_text(encoding="utf-8"))
        self.assertIs(manifest["example_only"], False)
        self.assertEqual(manifest["library_version"], (ROOT / "VERSION").read_text().strip())
        self.assertEqual(manifest["protocol"], 1)
        env = load("env-ok")
        self.assertEqual(manifest["library_version"], env["library_version"])
        for field in ("versiondisk", "versiondb"):
            self.assertEqual(manifest["allowed_plugin_pairs"], [
                {name: info[field] for name, info in env["plugins"].items()}])
        files = {f.relative_to(ROOT).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
                 for f in ROOT.rglob("*") if f.is_file() and "__pycache__" not in f.parts}
        del files["SHA256SUMS"]
        lines = (ROOT / "SHA256SUMS").read_text().splitlines()
        self.assertEqual(len(lines), len(files))
        self.assertEqual(files, {line[66:]: line[:64] for line in lines})
        del files["MANIFEST.json"]
        self.assertEqual(files, manifest["files"])


if __name__ == "__main__":
    unittest.main()
