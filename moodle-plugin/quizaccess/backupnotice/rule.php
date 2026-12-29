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

    /** A positive ID alone is insufficient: Moodle may pass a prepared attempt. */
    private function is_resuming($attemptid): bool {
        global $DB, $USER;
        if (!$attemptid) {
            return false;
        }
        $state = $DB->get_field('quiz_attempts', 'state', [
            'id' => $attemptid, 'quiz' => $this->quizobj->get_quizid(), 'userid' => $USER->id,
        ]);
        return in_array($state, ['inprogress', 'overdue'], true);
    }

    /** Return a language key on denial, null if this request may proceed. */
    private function start_error($attemptid): ?string {
        global $SCRIPT;
        if ($this->is_resuming($attemptid)) {
            return null;
        }
        // The view page also polls preflight before drawing the start button.
        // Unknown callers (including external functions) must take the guarded path.
        if ($SCRIPT === '/mod/quiz/view.php') {
            return $this->prevent_access() === false ? null : 'preventnew';
        }

        $context = $this->quizobj->get_context();
        $preview = has_capability('mod/quiz:preview', $context);
        if (!$preview) {
            return $this->check_start() === false ? null : 'preventnew';
        }
        // Precreation enumerates course users, not just module-level permissions.
        if (!has_capability('mod/quiz:attempt', $context) &&
                !has_capability('mod/quiz:attempt', $context->get_course_context())) {
            return $this->prevent_access() === false ? null : 'preventnew';
        }
        if ($this->check_start() === false) {
            return null;
        }
        if ($this->has_pending_attempt()) {
            return 'preventnew';
        }
        return $this->guard_preview();
    }

    /** Only the fallback for a mixed role competes with the scheduled task. */
    private function guard_preview(): ?string {
        global $CFG, $DB;
        static $lease = null;
        // A pre-existing snapshot or a lagging replica can hide a committed attempt.
        if ($DB->is_transaction_started() || !empty($CFG->dboptions['readonly'])) {
            return 'previewunavailable';
        }
        if ($lease === null) {
            try {
                $factory = \core\lock\lock_config::get_lock_factory('cron');
                // S6.I.5 verified connection lifetime and crash release for this backend.
                if (!($factory instanceof \core\lock\mysql_lock_factory)) {
                    return 'previewunavailable';
                }
                $lock = $factory->get_lock('\mod_quiz\task\precreate_attempts', 0);
                if (!$lock) {
                    return 'precreatebusy';
                }
                register_shutdown_function(static function() use ($lock) {
                    $lock->release();
                });
                $lease = $lock;
            } catch (\Throwable $e) {
                debugging('Quiz precreation lock failed: ' . get_class($e), DEBUG_DEVELOPER);
                return 'previewunavailable';
            }
        }
        // Never cache the decision. Cron may have committed between our first read
        // and acquisition. Keep the task lock through core's final lookup and commit.
        return $this->has_pending_attempt() ? 'preventnew' : null;
    }

    public function is_preflight_check_required($attemptid) {
        return $this->start_error($attemptid) !== null;
    }

    public function add_preflight_check_form_fields($quizform, $mform, $attemptid) {
        $error = $this->start_error($attemptid);
        if ($error !== null) {
            $mform->addElement('static', 'backupnoticeblocked', '', get_string($error, 'quizaccess_backupnotice'));
        }
    }

    private function require_start_permission($attemptid): void {
        $error = $this->start_error($attemptid);
        if ($error !== null) {
            throw new \moodle_exception($error, 'quizaccess_backupnotice');
        }
    }

    public function validate_preflight_check($data, $files, $errors, $attemptid) {
        $this->require_start_permission($attemptid);
        return $errors;
    }

    public function notify_preflight_check_passed($attemptid) {
        // Another rule may have requested preflight first.
        $this->require_start_permission($attemptid);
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
