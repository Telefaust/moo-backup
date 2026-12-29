<?php
// One process per request. Real flock for SH and a process-shared stand-in for GET_LOCK.
namespace mod_quiz {
    class quiz_settings {
        public function get_quizid() { return 7; }
        public function get_context() { return $this; }
        public function get_course_context() { return 'course'; }
    }
}
namespace mod_quiz\local {
    class access_rule_base {
        public function __construct(protected $quizobj, $time) {}
    }
}
namespace core\lock {
    class lock_config {
        public static function get_lock_factory($name) {
            global $mode, $calls;
            if ($name !== 'cron') exit(21);
            $calls++;
            if ($mode === 'exception') throw new \RuntimeException();
            return $mode === 'unsupported' ? new \stdClass() : new mysql_lock_factory();
        }
    }
    class mysql_lock_factory {
        public function get_lock($key, $timeout) {
            global $CFG, $DB, $mode;
            if ($key !== '\mod_quiz\task\precreate_attempts' || $timeout !== 0) exit(22);
            $handle = fopen($CFG->dataroot . '/task', 'c');
            if (!flock($handle, LOCK_EX | LOCK_NB)) return false;
            if ($mode === 'late') $DB->pending = true;
            return new class($handle) {
                public function __construct(private $handle) {}
                public function release() {
                    if (!fclose($this->handle)) exit(23);
                    file_put_contents($GLOBALS['CFG']->dataroot . '/released', '1', FILE_APPEND);
                }
            };
        }
    }
}
namespace {
    define('MOODLE_INTERNAL', true);
    define('DEBUG_DEVELOPER', 1);
    require __DIR__ . '/../moodle-plugin/quizaccess/backupnotice/rule.php';
    class moodle_exception extends Exception {
        public function __construct($code, $component) {
            if ($component !== 'quizaccess_backupnotice') exit(24);
            parent::__construct($code);
        }
    }
    function debugging($text, $level) {}
    function get_string($key, $component) { return $key; }
    function has_capability($name, $context) {
        global $mode;
        if ($name === 'mod/quiz:preview') return $mode !== 'student';
        if ($name !== 'mod/quiz:attempt') exit(25);
        if ($mode === 'teacher') return false;
        return $context === 'course' ? $mode !== 'module' : $mode !== 'course';
    }
    $mode = $argv[2];
    $calls = 0;
    $SCRIPT = $mode === 'view' ? '/mod/quiz/view.php' : '/mod/quiz/startattempt.php';
    $CFG = (object)['dataroot' => $argv[1], 'dboptions' => ['readonly' => $mode === 'replica']];
    $USER = (object)['id' => 3];
    $DB = new class {
        public bool $pending = false;
        public function is_transaction_started() { return $GLOBALS['mode'] === 'snapshot'; }
        public function get_field($table, $field, $where) {
            if ($table !== 'quiz_attempts' || $field !== 'state' ||
                    $where != ['id' => 42, 'quiz' => 7, 'userid' => 3]) exit(26);
            return $GLOBALS['mode'] === 'missing' ? false : $GLOBALS['mode'];
        }
        public function record_exists($table, $where) {
            if ($table !== 'quiz_attempts' || $where != ['quiz' => 7, 'userid' => 3,
                    'preview' => 0, 'state' => 'notstarted']) exit(27);
            return $this->pending;
        }
    };
    $DB->pending = $mode === 'notstarted';
    $id = in_array($mode, ['inprogress', 'overdue', 'notstarted', 'missing']) ? 42 : null;
    $expected = $argv[3] === 'allow' ? null : $argv[3];
    $rule = quizaccess_backupnotice::make(new mod_quiz\quiz_settings(), time(), false);
    if ($mode === 'notify') {
        // Another rule short-circuited the preflight poll.
        $rule->notify_preflight_check_passed(null);
        if ($calls !== 1) exit(28);
        $DB->pending = true;
        try {
            $rule->notify_preflight_check_passed(null);
            exit(29);
        } catch (moodle_exception $e) {
            if ($e->getMessage() !== 'preventnew') exit(30);
        }
        exit(0);
    }
    if ($rule->is_preflight_check_required($id) !== ($expected !== null)) exit(31);
    $form = new class {
        public $reason = null;
        public function addElement($kind, $name, $label, $message) { $this->reason = $message; }
    };
    $rule->add_preflight_check_form_fields(null, $form, $id);
    if ($form->reason !== $expected) exit(32);
    $errors = ['password' => 'wrong'];
    foreach ([
        fn() => $rule->validate_preflight_check([], [], $errors, $id),
        fn() => $rule->notify_preflight_check_passed($id),
    ] as $i => $action) {
        try {
            $result = $action();
            if ($expected !== null || (!$i && $result !== $errors)) exit(33);
        } catch (moodle_exception $e) {
            if ($e->getMessage() !== $expected) exit(34);
        }
    }
    if ($calls !== (int)$argv[4]) exit(35);
    if ($mode === 'hold' || $mode === 'shared') {
        touch($argv[1] . '/' . $mode . '.ready');
        for ($i = 0; $i < 200; $i++) {
            if (is_file($argv[1] . '/' . $mode . '.go')) exit(0);
            usleep(50000);
        }
        exit(36);
    }
}
