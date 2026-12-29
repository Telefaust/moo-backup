<?php
// This file is part of Moodle - http://moodle.org/

defined('MOODLE_INTERNAL') || die();

use mod_quiz\local\access_rule_base;
use mod_quiz\quiz_settings;

/**
 * Blocks new quiz attempts while Moo-backup writes backup-notice.json to dataroot.
 *
 * Pre-created attempts use prevent_access(). Active students can continue.
 *
 * @package    quizaccess_backupnotice
 * @copyright  2026 Andrey "Telefaust" Bogachev
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class quizaccess_backupnotice extends access_rule_base {

    /** @var string Same file as local_backupnotice / Moo-backup scripts. */
    public const NOTICE_FILENAME = 'backup-notice.json';

    public static function make(quiz_settings $quizobj, $timenow, $canignoretimelimits) {
        // A maintenance operation may start between rule creation and validation.
        return new self($quizobj, $timenow);
    }

    /**
     * Whether backup prep is active and new attempts should be blocked.
     */
    public static function should_block_new_attempts(): bool {
        global $CFG;

        $path = $CFG->dataroot . '/' . self::NOTICE_FILENAME;
        if (!is_readable($path)) {
            return false;
        }

        $raw = @file_get_contents($path);
        if ($raw === false || trim($raw) === '') {
            return false;
        }

        $data = json_decode($raw, false);
        if (!is_object($data)) {
            return false;
        }

        if (property_exists($data, 'block_new_quiz_attempts') && empty($data->block_new_quiz_attempts)) {
            return false;
        }

        return true;
    }

    private function has_pending_attempt(): bool {
        global $DB, $USER;
        // Core can select a prepared row even with a null attemptid and preview capability.
        return $DB->record_exists('quiz_attempts', ['quiz' => $this->quizobj->get_quizid(),
                'userid' => $USER->id, 'state' => 'notstarted', 'preview' => 0]);
    }

    public function prevent_access() {
        return $this->has_pending_attempt() ? $this->check_start() : false;
    }

    public function prevent_new_attempt($numprevattempts, $lastattempt) {
        if (has_capability('mod/quiz:preview', $this->quizobj->get_context()) && !$this->has_pending_attempt()) {
            return false;
        }
        return $this->check_start();
    }

    public function is_preflight_check_required($attemptid) {
        // Preview-capable users can bypass ordinary messages. Only skip the form for
        // a prepared start after acquiring SH. This callback also runs on the view page.
        return $this->prevent_access() !== false;
    }

    public function add_preflight_check_form_fields($quizform, $mform, $attemptid) {
        $mform->addElement('static', 'backupnoticeblocked', '', get_string('preventnew', 'quizaccess_backupnotice'));
    }

    private function require_start_permission(): void {
        if ($this->prevent_access() !== false) {
            throw new \moodle_exception('preventnew', 'quizaccess_backupnotice');
        }
    }

    public function validate_preflight_check($data, $files, $errors, $attemptid) {
        $this->require_start_permission();
        return $errors;
    }

    public function notify_preflight_check_passed($attemptid) {
        // Another rule may have requested preflight first. Never cache approval in the session.
        $this->require_start_permission();
    }

    private function check_start() {
        global $CFG;
        // Hold the shared lock through registration and commit, until request teardown.
        static $lease = null;

        $path = $CFG->dataroot . '/.quiz-start.lock';
        if (!$lease && !self::should_block_new_attempts() && !is_link($path)) {
            $handle = is_file($path) ? @fopen($path, 'r') : @fopen($path, 'c');
            if ($handle && flock($handle, LOCK_SH | LOCK_NB)) {
                $lease = $handle;
            }
        }
        clearstatcache();
        if ($lease && !self::should_block_new_attempts()) {
            return false;
        }
        return get_string('preventnew', 'quizaccess_backupnotice');
    }

    public function description() {
        if (!self::should_block_new_attempts()) {
            return '';
        }

        return get_string('ruledescription', 'quizaccess_backupnotice');
    }
}
