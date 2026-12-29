<?php
// Small Moodle API doubles. Hold the real access rule's descriptor across processes.
namespace mod_quiz {
    class quiz_settings {
        public function get_quizid() { return 1; }
        public function get_context() { return null; }
    }
}
namespace mod_quiz\local {
    class access_rule_base {
        public function __construct(protected $quizobj, $time) {}
    }
}
namespace {
    define('MOODLE_INTERNAL', true);
    require __DIR__ . '/legacy/rule.php';
    class moodle_exception extends Exception {
        public function __construct($code, $component) {
            if ($component !== 'quizaccess_backupnotice') exit(18);
            parent::__construct($code);
        }
    }
    $CFG = (object)['dataroot' => $argv[1]];
    $USER = (object)['id' => 1, 'preview' => false];
    $DB = new class {
        public bool $prepared = false;
        public function record_exists($table, $filter) {
            if ($table !== 'quiz_attempts' || $filter != ['quiz' => 1, 'userid' => 1,
                    'state' => 'notstarted', 'preview' => 0]) exit(10);
            return $this->prepared;
        }
    };
    function has_capability($name, $context) { return $GLOBALS['USER']->preview; }
    function get_string($name, $component) { return $name; }
    $rule = quizaccess_backupnotice::make(new mod_quiz\quiz_settings(), time(), false);
    $expected = $argv[2] === 'blocked' ? 'preventnew' : false;
    $USER->preview = true;
    $DB->prepared = true;
    // Run before any ordinary checks, so they cannot lend an SH to preflight.
    if ($rule->is_preflight_check_required(null) !== ($expected !== false)) exit(11);
    if ($argv[2] === 'hold') {
        touch($argv[1] . '/ready');
        for ($i = 0; $i < 200; $i++) {
            if (is_file($argv[1] . '/release')) {
                if (!$rule->is_preflight_check_required(42)) exit(19);
                check_gate(fn() => $rule->notify_preflight_check_passed(42), true);
                exit(0);
            }
            usleep(50000);
        }
        exit(4);
    }
    function check_gate($callback, $blocked) {
        try {
            $callback();
            if ($blocked) exit(12);
        } catch (moodle_exception $e) {
            if (!$blocked || $e->getMessage() !== 'preventnew') exit(13);
        }
    }
    foreach ([null, 42] as $id) {
        $blocked = $expected !== false;
        if ($rule->is_preflight_check_required($id) !== $blocked) exit(14);
        if ($blocked) {
            $form = new class {
                public $message;
                public function addElement($type, $name, $label, $message) { $this->message = $message; }
            };
            $rule->add_preflight_check_form_fields(null, $form, $id);
            if ($form->message !== 'preventnew') exit(15);
        }
        check_gate(function () use ($rule, $id) {
            $errors = ['password' => 'invalid'];
            if ($rule->validate_preflight_check([], [], $errors, $id) !== $errors) exit(16);
        }, $blocked);
        check_gate(fn() => $rule->notify_preflight_check_passed($id), $blocked);
        if ($rule->prevent_new_attempt(0, false) !== $expected) exit(3);
        $DB->prepared = false;
        if ($rule->prevent_new_attempt(0, false) !== false || $rule->is_preflight_check_required($id)) exit(17);
        $rule->notify_preflight_check_passed($id);
        $DB->prepared = true;
        check_gate(fn() => $rule->notify_preflight_check_passed($id), $blocked);
    }
    $USER->preview = false;
    if ($rule->prevent_access() !== $expected) exit(2);
    $DB->prepared = false;
    if ($rule->prevent_new_attempt(0, false) !== $expected || $rule->prevent_access() !== false ||
            $rule->is_preflight_check_required(42)) exit(1);
}
