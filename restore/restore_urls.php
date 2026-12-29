<?php
// CLI only. Never return setting values over SSH.
if (PHP_SAPI !== 'cli' || $argc !== 5) {
    exit(1);
}
define('CLI_SCRIPT', true);
define('NO_OUTPUT_BUFFERING', true);
[$scriptpath, $rootpath, $oldsite, $newsite, $selectionmode] = $argv;
require $rootpath . '/config.php';

function moo_scan_urls(string $old): array {
    global $DB;
    $rows = [];
    foreach (['config', 'config_plugins'] as $table) {
        $records = $DB->get_recordset_select($table, $DB->sql_like('value', ':needle'),
            ['needle' => '%' . $DB->sql_like_escape($old) . '%'], 'id ASC');
        try {
            foreach ($records as $record) {
                $count = substr_count($record->value, $old);
                if (!$count) {
                    continue;
                }
                $plugin = $record->plugin ?? '';
                $name = $record->name;
                $safe = ($table === 'config' || ($plugin !== '' && $plugin !== 'core'))
                    && !preg_match('/password|passwd|secret|token|privatekey|credential|apikey/i', $name)
                    && !preg_match('/^\s*(?:[\[{"]|<\?xml|[a-zA-Z]:\d+:)|\x00/', $record->value)
                    && !preg_match('/(?:^|[;{])s:\d+:"/', $record->value);
                $id = count($rows) + 1;
                $rows[$id] = [compact('id', 'plugin', 'name', 'count', 'safe'), $table, $record];
            }
        } finally {
            $records->close();
        }
    }
    return $rows;
}

function moo_review_urls(string $old, string $new, string $mode): void {
    global $DB, $CFG;
    if ($CFG->wwwroot !== $new || $old === '' || $new === '') {
        throw new RuntimeException();
    }
    $rows = moo_scan_urls($old);
    $answer = '';
    if ($rows && $mode === 'gui') {
        echo '@URL_PAIR|' . json_encode([$old, $new], JSON_THROW_ON_ERROR) . PHP_EOL;
        echo '@URL_SETTINGS|' . json_encode(array_column($rows, 0), JSON_THROW_ON_ERROR) . PHP_EOL;
        fflush(STDOUT);
        $answer = trim((string)fgets(STDIN));
    } else if ($rows) {
        foreach ($rows as [$meta]) {
            echo json_encode($meta, JSON_THROW_ON_ERROR) . PHP_EOL;
        }
        if ($mode === 'ask') {
            echo 'Select setting IDs (comma-separated, blank to skip): ';
            $answer = trim((string)fgets(STDIN));
        }
    }
    if ($answer !== '') {
        if (!preg_match('/^[1-9]\d*(,[1-9]\d*)*$/D', $answer)) {
            throw new RuntimeException();
        }
        $transaction = $DB->start_delegated_transaction();
        try {
            foreach (array_unique(explode(',', $answer)) as $id) {
                if (empty($rows[$id][0]['safe'])) {
                    throw new RuntimeException();
                }
                [$meta, $table, $before] = $rows[$id];
                $current = $DB->get_record($table, ['id' => $before->id], '*', MUST_EXIST);
                if ($current != $before) {
                    throw new RuntimeException();
                }
                $value = str_replace($old, $new, $before->value);
                if (!set_config($meta['name'], $value, $meta['plugin'] ?: null)
                        || $DB->get_field($table, 'value', ['id' => $before->id], MUST_EXIST) !== $value) {
                    throw new RuntimeException();
                }
            }
            $transaction->allow_commit();
        } catch (Throwable $e) {
            $transaction->rollback($e);
        }
        purge_all_caches();
    }
    $remaining = moo_scan_urls($old);
    foreach ($remaining as [$meta]) {
        echo 'Remaining URL setting: ' . json_encode($meta, JSON_THROW_ON_ERROR) . PHP_EOL;
    }
    echo '@URL_REMAINING|' . count($remaining) . PHP_EOL;
}

try {
    moo_review_urls($oldsite, $newsite, $selectionmode);
} catch (Throwable $e) {
    fwrite(STDERR, "Cannot verify or update Moodle URL settings. Check the restored site.\n");
    exit(5);
}
