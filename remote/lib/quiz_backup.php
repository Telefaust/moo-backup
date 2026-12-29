<?php
// This file is part of Moo-backup. The Moo-backup project is MIT licensed;
// this file is an exception because it bootstraps the Moodle runtime.
//
// This file is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.
//
// This file is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
// GNU General Public License for more details.
//
// You should have received a copy of the GNU General Public License
// along with this file. If not, see <https://www.gnu.org/licenses/>.
//
// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Andrey "Telefaust" Bogachev
//
// Moodle quiz helpers for backup preparation.
// Run as the backup user after setup-moodledata-acl.sh (Moodle CLI bootstrap).
//
// Usage:
//   php quiz_backup.php list --moodle-root=/var/www/moodle
//   php quiz_backup.php env-check --moodle-root=/var/www/moodle
//   php quiz_backup.php contrib-list --moodle-root=/var/www/moodle

define('CLI_SCRIPT', true);

const QUIZ_BACKUP_PROTOCOL = 1;
const QUIZ_BACKUP_LIBRARY_VERSION = '1.0.0';
const QUIZ_BACKUP_PLUGIN_VERSIONS = [
    'local_backupnotice' => 2026122400,
    'quizaccess_backupnotice' => 2026122900,
];

/**
 * @param array<int, string> $argv
 * @return array{command: string, moodleroot: string}
 */
function quiz_backup_parse_args(array $argv): array {
    $command = '';
    $moodleroot = '';

    for ($i = 1, $n = count($argv); $i < $n; $i++) {
        $arg = $argv[$i];
        if ($arg === '--moodle-root' && isset($argv[$i + 1])) {
            $moodleroot = $argv[++$i];
            continue;
        }
        if (strpos($arg, '--moodle-root=') === 0) {
            $moodleroot = substr($arg, strlen('--moodle-root='));
            continue;
        }
        if ($arg === '--help' || $arg === '-h') {
            $command = 'help';
            continue;
        }
        if ($command === '' && $arg[0] !== '-') {
            $command = $arg;
        }
    }

    return [
        'command' => $command,
        'moodleroot' => $moodleroot,
    ];
}

/**
 * @return never
 */
function quiz_backup_fail(string $message): void {
    fwrite(STDERR, $message . PHP_EOL);
    exit(1);
}

/**
 * @param mixed $data
 */
function quiz_backup_json($data, bool $pretty = false): void {
    while (ob_get_level() > 0) {
        ob_end_clean();
    }
    $flags = JSON_UNESCAPED_UNICODE;
    if ($pretty) {
        $flags |= JSON_PRETTY_PRINT;
    }
    echo json_encode($data, $flags) . PHP_EOL;
}

function quiz_backup_require_moodle(string $moodleroot, bool $adapter = false): void {
    global $CFG;

    if ($moodleroot === '' || !is_dir($moodleroot)) {
        if ($adapter) {
            throw new RuntimeException();
        }
        quiz_backup_fail('ERROR: --moodle-root is required and must exist');
    }

    $configphp = rtrim($moodleroot, '/') . '/config.php';
    if (!is_readable($configphp)) {
        if ($adapter) {
            throw new RuntimeException();
        }
        quiz_backup_fail('ERROR: config.php not readable in moodle root');
    }

    ob_start();
    try {
        require_once($configphp);
    } catch (mysqli_sql_exception | dml_connection_exception $error) {
        if ($adapter) {
            throw $error;
        }
        while (ob_get_level() > 0) {
            ob_end_clean();
        }
        $reason = 'Database connection failed';
        if ($error instanceof mysqli_sql_exception && $error->getCode() === 2002) {
            $reason .= ' (mysqli 2002)';
            if (stripos($error->getMessage(), 'No such file or directory') !== false) {
                $reason .= ': local socket not found';
            }
        }
        quiz_backup_fail($reason);
    }
    require_once($CFG->dirroot . '/mod/quiz/locallib.php');
    ob_end_clean();

    $CFG->debug = 0;
    $CFG->debugdisplay = 0;
}

// Keep the banner, wait loop and external guard on the same definition.
const QUIZ_BACKUP_OPEN_ATTEMPTS = "preview = 0 AND state IN ('inprogress', 'overdue')";

function quiz_backup_collect_open_attempts(): array {
    global $DB;

    $now = time();
    $records = $DB->get_records_select(
        'quiz_attempts',
        QUIZ_BACKUP_OPEN_ATTEMPTS,
        null,
        'timestart ASC'
    );

    $rows = [];
    foreach ($records as $att) {
        $quiz = $DB->get_record('quiz', ['id' => $att->quiz], 'id,name,course', MUST_EXIST);
        $course = $DB->get_record('course', ['id' => $quiz->course], 'id,shortname,fullname', MUST_EXIST);
        $user = $DB->get_record('user', ['id' => $att->userid], 'id,firstname,lastname,email', MUST_EXIST);

        $endtime = null;
        $secondsleft = null;
        $deadlineknown = false;

        try {
            $quizobj = mod_quiz\quiz_settings::create((int) $att->quiz, (int) $att->userid);
            $accessmanager = $quizobj->get_access_manager($now);
            $endtime = $accessmanager->get_end_time($att);
            if ($endtime !== false) {
                $deadlineknown = true;
                $secondsleft = max(0, (int) $endtime - $now);
            }
        } catch (dml_exception $e) {
            throw $e;
        } catch (Throwable $e) {
            // Unknown deadline for this attempt.
        }

        $rows[] = [
            'attempt_id' => (int) $att->id,
            'quiz_id' => (int) $quiz->id,
            'quiz_name' => format_string($quiz->name, true),
            'course_shortname' => $course->shortname,
            'user_id' => (int) $user->id,
            'user_name' => fullname($user),
            'user_email' => $user->email,
            'state' => $att->state,
            'timestart' => (int) $att->timestart,
            'deadline_epoch' => ($endtime === false || $endtime === null) ? null : (int) $endtime,
            'seconds_left' => $secondsleft,
            'deadline_known' => $deadlineknown,
        ];
    }

    return $rows;
}

function quiz_backup_summarize_attempts(array $attempts): array {
    $maxleft = null;
    $unknown = false;

    foreach ($attempts as $row) {
        if (empty($row['deadline_known'])) {
            $unknown = true;
            continue;
        }
        if ($row['seconds_left'] === null) {
            continue;
        }
        $maxleft = ($maxleft === null)
            ? (int) $row['seconds_left']
            : max($maxleft, (int) $row['seconds_left']);
    }

    return [
        'count' => count($attempts),
        'max_seconds_left' => $maxleft,
        'has_unknown_deadline' => $unknown,
        'attempts' => $attempts,
    ];
}

function quiz_backup_cmd_list(): void {
    quiz_backup_json(quiz_backup_summarize_attempts(quiz_backup_collect_open_attempts()));
}

function quiz_backup_plugin_display_name(string $plugintype, string $pluginname, string $plugindir): string {
    $versionphp = rtrim($plugindir, '/') . '/version.php';
    if (!is_readable($versionphp)) {
        return $pluginname;
    }

    $plugin = new stdClass();
    $plugin->component = $plugintype . '_' . $pluginname;
    $module = $plugin;

    try {
        include($versionphp);
    } catch (Throwable $e) {
        return $pluginname;
    }

    if (!empty($plugin->displayname) && is_string($plugin->displayname)) {
        return $plugin->displayname;
    }
    if (!empty($module->displayname) && is_string($module->displayname)) {
        return $module->displayname;
    }

    return $pluginname;
}

function quiz_backup_plugin_is_standard(string $plugintype, string $pluginname): bool {
    static $standardcache = [];

    if (!array_key_exists($plugintype, $standardcache)) {
        $standard = core\plugin_manager::standard_plugins_list($plugintype);
        $standardcache[$plugintype] = is_array($standard) ? array_flip($standard) : [];
    }

    return isset($standardcache[$plugintype][$pluginname]);
}

// Moodle can return a DB integer column as a decimal string.
function quiz_backup_positive_int($value): ?int {
    if (is_string($value) && (string)(int)$value === $value) {
        $value = (int)$value;
    }
    return is_int($value) && $value > 0 ? $value : null;
}

// Read version.php files via Moodle and query the tables directly. Neither
// $CFG nor plugin_manager is authoritative after a partial restore.
function quiz_backup_required_versions(string $root): array {
    global $CFG;
    $version = null;
    require($root . '/version.php');
    $disk = ['core' => $version];
    foreach (['local/backupnotice', 'mod/quiz/accessrule/backupnotice'] as $path) {
        $file = $root . '/' . $path . '/version.php';
        if (is_readable($file)) {
            $plugin = new stdClass();
            require($file);
            $expected = $path === 'local/backupnotice' ? 'local_backupnotice' : 'quizaccess_backupnotice';
            if (($plugin->component ?? null) === $expected) {
                $disk[$expected] = $plugin->version ?? null;
            }
        }
    }
    return $disk;
}

function quiz_backup_versions(array $disk): string {
    global $DB;
    $core = $DB->get_field('config', 'value', ['name' => 'version']);
    if (!is_numeric($core) || !is_numeric($disk['core'] ?? null) || $core != $disk['core']) {
        return 'CORE_MISMATCH';
    }
    $stored = $DB->get_field('config', 'value', ['name' => 'allversionshash']);
    if (!is_string($stored) || $stored === '' || $stored !== core_component::get_all_versions_hash()) {
        return 'HASH_MISMATCH';
    }
    return 'OK';
}

function quiz_backup_inventory(): string {
    global $DB;
    $disk = core_component::get_all_versions();
    $status = quiz_backup_versions($disk);
    if ($status === 'CORE_MISMATCH') {
        return $status;
    }
    $installed = $DB->get_records_menu('config_plugins', ['name' => 'version'], '', 'plugin,value');
    unset($disk['core']);
    foreach ($disk as $name => $version) {
        if ($version !== null && (!is_numeric($version) || !is_numeric($installed[$name] ?? null)
                || $installed[$name] != $version)) {
            return 'PLUGIN_MISMATCH';
        }
        unset($installed[$name]);
    }
    foreach ($installed as $name => $version) {
        if (is_numeric($version) && preg_match('/^[a-z][a-z0-9]*_[a-z0-9_]+$/D', $name)) {
            return 'PLUGIN_MISMATCH';
        }
    }
    return $status;
}

function quiz_backup_plugin_state(string $component, int $expected, array $disk, array &$state): ?string {
    global $DB;
    $info = core\plugin_manager::instance()->get_plugin_info($component);
    if ($info === null) {
        return 'PLUGIN_MISSING';
    }

    $state['versiondisk'] = quiz_backup_positive_int($disk[$component] ?? null);
    $state['versiondb'] = quiz_backup_positive_int($DB->get_field('config_plugins', 'value',
        ['plugin' => $component, 'name' => 'version']));
    $state['installed_and_upgraded'] = $state['versiondisk'] !== null
        && $state['versiondisk'] === $state['versiondb'] && $info->is_installed_and_upgraded() === true;
    $enabled = $info->is_enabled();

    if ($enabled === null && $component === 'local_backupnotice' && $info instanceof core\plugininfo\local) {
        // Moodle local plugins have no enable switch. The banner has its own setting.
        $state['enabled_applicable'] = false;
    } elseif ($enabled === null && $component === 'quizaccess_backupnotice') {
        // On Moodle versions without a quizaccess enable switch, the access manager
        // discovers each quizaccess rule.php on disk.
        $rules = core_component::get_plugin_list_with_file('quizaccess', 'rule.php', false);
        if (isset($rules['backupnotice'])) {
            $enabled = true;
        }
    }
    $state['enabled'] = is_bool($enabled) ? $enabled : null;

    if (empty($info->rootdir) || !isset($disk[$component])) {
        return 'PLUGIN_MISSING';
    }
    if ($state['versiondisk'] !== $expected || $state['versiondb'] !== $expected
            || $state['installed_and_upgraded'] === false) {
        return 'PLUGIN_VERSION_MISMATCH';
    }
    if ($state['enabled'] === false) {
        return 'PLUGIN_DISABLED';
    }
    if ($state['installed_and_upgraded'] !== true
            || ($state['enabled'] !== true && ($state['enabled_applicable'] ?? null) !== false)) {
        return 'PLUGIN_STATE_UNKNOWN';
    }
    return null;
}

function quiz_backup_locks_accessible(string $dataroot): bool {
    foreach (['.moo-operation.lock', '.quiz-start.lock'] as $name) {
        $file = $dataroot . '/' . $name;
        if (is_link($file) || !is_file($file) || !is_readable($file) || !is_writable($file)) {
            return false;
        }
    }
    return true;
}

function quiz_backup_check_environment(array &$result, bool $probe): void {
    global $CFG, $DB;

    $result['protocol'] = QUIZ_BACKUP_PROTOCOL;
    $result['library_version'] = QUIZ_BACKUP_LIBRARY_VERSION;
    $dataroot = isset($CFG->dataroot) && is_string($CFG->dataroot) ? realpath($CFG->dataroot) : false;
    if ($dataroot !== false && is_dir($dataroot) && preg_match('//u', $dataroot)) {
        $result['dataroot'] = $dataroot;
    } else {
        $result['reason'] = 'ENVIRONMENT_ERROR';
    }

    $result['flock_available'] = function_exists('flock');
    if (!$result['flock_available']) {
        $result['reason'] ??= 'FLOCK_UNAVAILABLE';
    }
    if (isset($result['dataroot'])) {
        $result['locks_accessible'] = quiz_backup_locks_accessible($dataroot);
        if (!$result['locks_accessible']) {
            $result['reason'] ??= 'LOCK_ACCESS_DENIED';
        }
    }

    // Only the two required plugins need individual checks on each guard.
    // Avoid a second full plugin scan in addition to get_all_versions_hash().
    $disk = quiz_backup_required_versions($CFG->dirroot);
    foreach (QUIZ_BACKUP_PLUGIN_VERSIONS as $component => $version) {
        $state = [];
        try {
            $reason = quiz_backup_plugin_state($component, $version, $disk, $state);
        } finally {
            $result['plugins'][$component] = (object)$state;
        }
        $result['reason'] ??= $reason;
        if ($component === 'quizaccess_backupnotice') {
            $result['quizaccess_backupnotice_installed'] = $reason !== 'PLUGIN_MISSING'
                && ($state['installed_and_upgraded'] ?? null) === true
                && ($state['enabled'] ?? null) === true
                && ($state['versiondb'] ?? 0) >= 2026062203;
        }
    }

    if ($result['reason'] === null && quiz_backup_versions($disk) !== 'OK') {
        $result['reason'] = 'PLUGIN_VERSION_MISMATCH';
    }
    $result['notice_enabled'] = in_array(get_config('local_backupnotice', 'enabled'), [true, 1, '1'], true);
    if (!$result['notice_enabled']) {
        $result['reason'] ??= 'NOTICE_DISABLED';
    }
    // Read the administrative setting from the DB, independent of CLI maintenance.
    $maintenance = $DB->get_field('config', 'value', ['name' => 'maintenance_enabled']);
    $result['admin_maintenance'] = !empty($maintenance) || !empty($CFG->maintenance_enabled);
    if ($result['admin_maintenance']) {
        $result['reason'] ??= 'ADMIN_MAINTENANCE';
    }

    if ($probe && isset($result['dataroot'])) {
        $result['filesystem'] = null;
        if (function_exists('exec')) {
            $cmd = 'python3 -I ' . escapeshellarg(__DIR__ . '/site_fs.py') .
                ' probe ' . escapeshellarg($dataroot) . ' 2>/dev/null';
            exec($cmd, $output, $status);
            if ($status === 0 && count($output) === 1 && preg_match('/\A[a-zA-Z0-9._+-]+\z/', $output[0])) {
                $result['filesystem'] = $output[0];
            }
        }
        $result['marker_publication'] = $result['filesystem'] !== null;
        if (!$result['marker_publication']) {
            $result['reason'] ??= 'MARKER_PUBLICATION_FAILED';
        }
    }
    $result['ok'] = $result['reason'] === null;
}

// Called by a coordinator already holding both site locks. No student data is returned.
function quiz_backup_cmd_guard(array &$result): int {
    global $DB;

    $environment = ['reason' => null];
    quiz_backup_check_environment($environment, false);
    if (!$environment['ok']) {
        $result['reason'] = $environment['reason'] ?? 'GUARD_FAILED';
        return 6;
    }

    $count = $DB->count_records_select('quiz_attempts', QUIZ_BACKUP_OPEN_ATTEMPTS);
    if (!is_int($count) || $count < 0) {
        throw new UnexpectedValueException();
    }
    $result = ['ok' => true, 'count' => $count];
    return $count > 0 ? 75 : 0;
}

function quiz_backup_run_adapter(string $command, string $moodleroot): void {
    ini_set('display_errors', '0');
    ini_set('log_errors', '0');
    // Discard bootstrap output even if Moodle terminates the script.
    ob_start(static function (string $output): string {
        return '';
    });
    $result = ['ok' => false, 'reason' => null];
    $status = 6;
    $bootstrapped = false;
    try {
        quiz_backup_require_moodle($moodleroot, true);
        $bootstrapped = true;
        if ($command === 'versions') {
            $check = quiz_backup_inventory();
            quiz_backup_json($check);
            exit($check === 'OK' ? 0 : 6);
        }
        if ($command === 'guard') {
            $status = quiz_backup_cmd_guard($result);
        } else {
            quiz_backup_check_environment($result, true);
            $status = $result['ok'] ? 0 : 6;
        }
    } catch (mysqli_sql_exception | dml_exception $error) {
        $result['reason'] ??= 'DATABASE_UNAVAILABLE';
        if ($error instanceof mysqli_sql_exception && $error->getCode() === 2002
                && stripos($error->getMessage(), 'No such file or directory') !== false) {
            fwrite(STDERR, "mysqli 2002: local socket not found\n");
        }
    } catch (Throwable $error) {
        $result['reason'] ??= $bootstrapped && $command === 'guard' ? 'GUARD_FAILED' : 'ENVIRONMENT_ERROR';
    }
    quiz_backup_json($result);
    exit($status);
}

function quiz_backup_cmd_contrib_list(): void {
    $types = core_component::get_plugin_types();
    ksort($types);

    foreach ($types as $plugintype => $unused) {
        $plugins = core_component::get_plugin_list($plugintype);
        ksort($plugins);

        foreach ($plugins as $pluginname => $plugindir) {
            if (quiz_backup_plugin_is_standard($plugintype, $pluginname)) {
                continue;
            }

            $component = $plugintype . '_' . $pluginname;
            $display = quiz_backup_plugin_display_name($plugintype, $pluginname, $plugindir);
            echo $component . "\t" . $display . "\n";
        }
    }
}

function quiz_backup_cmd_help(): void {
    echo <<<TXT
Moo-backup Moodle CLI helper (Moodle API — run as backup user after setup-moodledata-acl.sh).

Commands:
  list                 JSON list of in-progress/overdue quiz attempts
  contrib-list         Tab-separated list of non-standard (contrib) plugins
  versions             JSON: compare core, plugins and allversionshash with DB
  env-check            JSON: plugin readiness, locks and marker publication
  guard                Under exclusive site locks: exit 75 for open attempts, 0 if idle

Options:
  --moodle-root=PATH   Moodle installation directory (required)

TXT;
}

if (in_array($argv[1] ?? '', ['env-check', 'guard', 'versions'], true)) {
    $rootarg = $argv[2] ?? '';
    $prefix = '--moodle-root=';
    if (count($argv) === 3 && strpos($rootarg, $prefix) === 0) {
        $moodleroot = substr($rootarg, strlen($prefix));
    } elseif (count($argv) === 4 && $rootarg === '--moodle-root') {
        $moodleroot = $argv[3];
    } else {
        $moodleroot = '';
    }
    if ($moodleroot === '' || $moodleroot[0] === '-') {
        fwrite(STDERR, 'Usage: quiz_backup.php ' . $argv[1] . ' --moodle-root=PATH' . PHP_EOL);
        exit(64);
    }
    quiz_backup_run_adapter($argv[1], $moodleroot);
}

register_shutdown_function(static function (): void {
    $err = error_get_last();
    if ($err === null) {
        return;
    }
    if (!in_array($err['type'], [E_ERROR, E_PARSE, E_CORE_ERROR, E_COMPILE_ERROR], true)) {
        return;
    }
    fwrite(
        STDERR,
        'ERROR: PHP fatal: ' . $err['message'] . ' in ' . $err['file'] . ':' . $err['line'] . PHP_EOL
    );
});

$args = quiz_backup_parse_args($argv);

if ($args['command'] === '' || $args['command'] === 'help') {
    quiz_backup_cmd_help();
    exit(0);
}

quiz_backup_require_moodle($args['moodleroot']);

switch ($args['command']) {
    case 'list':
        quiz_backup_cmd_list();
        break;
    case 'contrib-list':
        quiz_backup_cmd_contrib_list();
        break;
    case 'env-check':
    case 'guard':
        exit(64);
    default:
        quiz_backup_fail('ERROR: unknown command: ' . $args['command']);
}
