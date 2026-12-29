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
    require __DIR__ . '/../moodle-plugin/quizaccess/backupnotice/rule.php';
    $CFG = (object)['dataroot' => $argv[1]];
    $USER = (object)['id' => 1, 'preview' => false];
    $DB = new class {
        public bool $prepared = false;
        public function record_exists($table, $filter) {
            return $this->prepared && $filter['state'] === 'notstarted';
        }
    };
    function has_capability($name, $context) { return $GLOBALS['USER']->preview; }
    function get_string($name, $component) { return $name; }
    $rule = quizaccess_backupnotice::make(new mod_quiz\quiz_settings(), time(), false);
    $expected = $argv[2] === 'blocked' ? 'preventnew' : false;
    if ($rule->prevent_new_attempt(0, false) !== $expected || $rule->prevent_access() !== false) exit(1);
    $DB->prepared = true;
    if ($rule->prevent_access() !== $expected) exit(2);
    $USER->preview = true;
    if ($rule->prevent_new_attempt(0, false) !== $expected) exit(3);
    $DB->prepared = false;
    if ($rule->prevent_new_attempt(0, false) !== false) exit(5);
    if ($argv[2] === 'hold') {
        touch($argv[1] . '/ready');
        for ($i = 0; $i < 200; $i++) {
            if (is_file($argv[1] . '/release')) exit(0);
            usleep(50000);
        }
        exit(4);
    }
}
