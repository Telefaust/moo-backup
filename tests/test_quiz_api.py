"""Contract tests for the PHP CLI adapters with a minimal Moodle bootstrap."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


PHP = shutil.which("php")
SCRIPT = Path(__file__).resolve().parents[1] / "remote/lib/quiz_backup.php"
if not SCRIPT.is_file():
    SCRIPT = Path(__file__).resolve().parents[1] / "lib/quiz_backup.php"

CONFIG = r"""<?php
namespace core\plugininfo {
    class local {
        public $rootdir = '/local/backupnotice';
        public $versiondisk = 2026122400;
        public $versiondb = '2026122400';
        public function is_installed_and_upgraded() { return true; }
        public function is_enabled() { return null; }
    }

    class quizaccess extends local {
        public $versiondisk = 2026122900;
        public $versiondb = '2026122900';
    }
}
namespace core {
    class plugin_manager {
        public static function instance() { return new self(); }
        public function get_plugin_info($name) {
            if ($name === 'local_backupnotice') {
                return new plugininfo\local();
            }
            $info = new plugininfo\quizaccess();
            if (getenv('MOO_TEST_FAILURE') === 'legacy') {
                $info->versiondisk = 2026122400;
                $info->versiondb = '2026122400';
            }
            if (getenv('MOO_TEST_FAILURE') === 'version') {
                $info->versiondb = '2026062203';
            }
            return $info;
        }
    }
}
namespace {
    class dml_exception extends \Exception {}
    class dml_connection_exception extends dml_exception {}

    class core_component {
        public static function get_all_versions() {
            return ['core' => 2025100600.00, 'local_backupnotice' => 2026122400,
                'quizaccess_backupnotice' => getenv('MOO_TEST_FAILURE') === 'disk' ? 2026122400 : 2026122900];
        }
        public static function get_all_versions_hash() {
            return str_repeat('a', 40);
        }
        public static function get_plugin_list_with_file($type, $file, $include) {
            return ['backupnotice' => '/mod/quiz/accessrule/backupnotice/rule.php'];
        }
    }

    function get_config($plugin, $name) {
        return getenv('MOO_TEST_FAILURE') === 'notice' ? '0' : '1';
    }

    class test_database {
        public function get_records_menu($table, $conditions, $sort, $fields) {
            return ['local_backupnotice' => '2026122400',
                'quizaccess_backupnotice' => $this->get_field('config_plugins', 'value',
                    ['plugin' => 'quizaccess_backupnotice', 'name' => 'version'])];
        }
        public function get_field($table, $field, $conditions) {
            $failure = getenv('MOO_TEST_FAILURE');
            if ($table === 'config_plugins' && $conditions['name'] === 'version') {
                if ($conditions['plugin'] === 'local_backupnotice') {
                    return '2026122400';
                }
                return in_array($failure, ['version', 'legacy', 'staledb']) ? '2026122400' : '2026122900';
            }
            if ($table === 'config' && $conditions['name'] === 'allversionshash') {
                return $failure === 'missinghash' ? false : str_repeat($failure === 'hash' ? 'b' : 'a', 40);
            }
            if ($table === 'config' && $conditions['name'] === 'version') {
                return $failure === 'core' ? '2025100500.00' : '2025100600.00';
            }
            if ($table !== 'config' || $field !== 'value'
                    || $conditions !== ['name' => 'maintenance_enabled']) {
                throw new \RuntimeException();
            }
            return getenv('MOO_TEST_FAILURE') === 'maintenance' ? '1' : false;
        }

        public function count_records_select($table, $selector) {
            if ($table !== 'quiz_attempts' || $selector !== "preview = 0 AND state IN ('inprogress', 'overdue')") {
                throw new \RuntimeException();
            }
            if (getenv('MOO_TEST_FAILURE') === 'query') {
                throw new dml_exception('mock-credential-or-private-student-data');
            }
            return (int)getenv('MOO_TEST_ATTEMPTS');
        }
    }

    echo 'mock-private-bootstrap-output';
    if (getenv('MOO_TEST_FAILURE') === 'connect') {
        throw new dml_connection_exception('mock-credential-or-private-student-data');
    }

    global $CFG, $DB;
    $CFG = (object)['dirroot' => __DIR__, 'dataroot' => __DIR__ . '/data'];
    $DB = new test_database();
}
"""


@unittest.skipUnless(PHP, "PHP CLI is required")
class QuizAdapterTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        self.root = directory / "moodle"
        locallib = self.root / "mod/quiz/locallib.php"
        locallib.parent.mkdir(parents=True)
        locallib.write_text("<?php\n", encoding="utf-8")
        (self.root / "config.php").write_text(CONFIG, encoding="utf-8")
        (self.root / "version.php").write_text("<?php $version = 2025100600.00;", encoding="utf-8")
        for path, component, version in [
            ("local/backupnotice", "local_backupnotice", "2026122400"),
            ("mod/quiz/accessrule/backupnotice", "quizaccess_backupnotice",
             "(getenv('MOO_TEST_FAILURE') === 'disk' ? 2026122400 : 2026122900)"),
        ]:
            folder = self.root / path
            folder.mkdir(parents=True)
            (folder / "version.php").write_text(
                f"<?php $plugin->component = '{component}'; $plugin->version = {version};", encoding="utf-8")
        self.data = self.root / "data"
        self.data.mkdir()
        for name in (".moo-operation.lock", ".quiz-start.lock"):
            (self.data / name).touch()
        self.script = directory / SCRIPT.name
        shutil.copyfile(SCRIPT, self.script)
        (directory / "site_fs.py").write_text("print('ext4')\n", encoding="utf-8")

    def invoke(self, command, failure="", attempts=0, extra=()):
        env = dict(os.environ, MOO_TEST_FAILURE=failure, MOO_TEST_ATTEMPTS=str(attempts))
        return subprocess.run(
            [PHP, str(self.script), command, f"--moodle-root={self.root}", *extra],
            env=env, capture_output=True, text=True, timeout=10,
        )

    def result(self, completed, status):
        self.assertEqual(completed.returncode, status)
        self.assertEqual(completed.stderr, "")
        return json.loads(completed.stdout)

    @unittest.skipUnless(os.name == "posix" and shutil.which("python3"), "POSIX probe requires python3")
    def test_env_check_ready(self):
        result = self.result(self.invoke("env-check"), 0)
        plugin = {"versiondisk": 2026122400, "versiondb": 2026122400, "installed_and_upgraded": True}
        self.assertEqual(result, {
            "ok": True, "reason": None, "protocol": 1, "library_version": "1.0.0",
            "dataroot": str(self.data.resolve()), "filesystem": "ext4", "flock_available": True,
            "locks_accessible": True, "marker_publication": True, "notice_enabled": True,
            "quizaccess_backupnotice_installed": True, "admin_maintenance": False,
            "plugins": {
                "local_backupnotice": dict(plugin, enabled=None, enabled_applicable=False),
                "quizaccess_backupnotice": dict(plugin, enabled=True, versiondisk=2026122900, versiondb=2026122900),
            },
        })

    def test_env_check_refusal(self):
        for failure, reason in [
            ("connect", "DATABASE_UNAVAILABLE"),
            ("maintenance", "ADMIN_MAINTENANCE"),
            ("notice", "NOTICE_DISABLED"),
            ("version", "PLUGIN_VERSION_MISMATCH"),
            ("legacy", "PLUGIN_VERSION_MISMATCH"),
        ]:
            with self.subTest(failure=failure):
                result = self.result(self.invoke("env-check", failure=failure), 6)
                self.assertIs(result["ok"], False)
                self.assertEqual(result["reason"], reason)

    def test_uncached_versions(self):
        for fault, expected in [("", "OK"), ("core", "CORE_MISMATCH"), ("hash", "HASH_MISMATCH"),
                                ("missinghash", "HASH_MISMATCH"), ("disk", "PLUGIN_MISMATCH"),
                                ("staledb", "PLUGIN_MISMATCH")]:
            with self.subTest(fault=fault):
                self.assertEqual(self.result(self.invoke("versions", failure=fault), 6 if fault else 0), expected)
                if fault:
                    for command in ("guard", "env-check"):
                        reply = self.result(self.invoke(command, failure=fault), 6)
                        self.assertEqual(reply["reason"], "PLUGIN_VERSION_MISMATCH")
                        self.assertFalse(reply["ok"])

    def test_guard_observation(self):
        for attempts, status in [(0, 0), (2, 75)]:
            with self.subTest(attempts=attempts):
                result = self.result(self.invoke("guard", attempts=attempts), status)
                self.assertEqual(result, {"ok": True, "count": attempts})

    def test_guard_failure_has_no_count_or_private_data(self):
        for failure, reason in [
            ("connect", "DATABASE_UNAVAILABLE"),
            ("query", "DATABASE_UNAVAILABLE"),
            ("maintenance", "ADMIN_MAINTENANCE"),
        ]:
            with self.subTest(failure=failure):
                result = self.result(self.invoke("guard", failure=failure), 6)
                self.assertEqual(result, {"ok": False, "reason": reason})

    def test_adapter_usage_error(self):
        completed = self.invoke("guard", extra=("--unexpected",))
        self.assertEqual(completed.returncode, 64)
        self.assertEqual(completed.stdout, "")
