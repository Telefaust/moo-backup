#!/usr/bin/env bash
set -euo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../remote/lib" && pwd)"
source "${LIB_DIR}/common.sh"
source "${LIB_DIR}/logging.sh"
source "${LIB_DIR}/quiz.sh"

tmp="$(mktemp -d)"
trap 'rm -rf -- "${tmp}"' EXIT
export TMPDIR="${tmp}" QUIZ_TEST_STATE="${tmp}/state"
export QUIZ_TEST_REAL_PHP="$(command -v php || true)"
export MOOBACKUP_QUIZ_PHP="${tmp}/php-fixture"
MOODLE_ROOT="${tmp}"
BACKUP_DIR="${tmp}"
LOG_FILE="${tmp}/log"

cat >"${MOOBACKUP_QUIZ_PHP}" <<'EOF'
#!/usr/bin/env bash
case "$1" in
    -r)
        if [[ -n "${QUIZ_TEST_REAL_PHP}" ]]; then
            exec "${QUIZ_TEST_REAL_PHP}" "$@"
        fi
        # The wait case has one fixed successful snapshot before the failed poll.
        [[ "$4" == summary ]] || exit 1
        printf '1 120\n'
        cat
        ;;
    *)
        case "${QUIZ_TEST_MODE}:$2" in
            fatal:list)
                echo 'PHP Fatal error: Uncaught TypeError in /private/config.php secret-password' >&2
                exit 255
                ;;
            wait:list)
                if [[ ! -e "${QUIZ_TEST_STATE}" ]]; then
                    : >"${QUIZ_TEST_STATE}"
                    echo '{"count":1,"attempts":[{}],"max_seconds_left":120,"has_unknown_deadline":false}'
                    exit 0
                fi
                echo 'dml_read_exception: query contained student@example.test' >&2
                exit 1
                ;;
            socket:env-check)
                echo 'ERROR: Database connection failed: secret-password'
                echo 'Warning: mysqli::real_connect(): (HY000/2002): No such file or directory' >&2
                echo '@QUIZ_ERROR student@example.test'
                exit 1
                ;;
            *)
                exit 1
                ;;
        esac
        ;;
esac
EOF
chmod +x "${MOOBACKUP_QUIZ_PHP}"

assert_failure() {
    local mode="$1" reason="$2" rc=0
    shift 2
    : >"${LOG_FILE}"
    (export QUIZ_TEST_MODE="${mode}"; "$@") >"${tmp}/stdout" 2>"${tmp}/stderr" || rc=$?
    [[ "${rc}" == 6 ]]
    [[ "$(grep -c '^@QUIZ_ERROR ' "${tmp}/stdout")" == 1 ]]
    grep -Eq "^@QUIZ_ERROR .*${reason}" "${tmp}/stdout"
    grep -Eq "\[ERROR\] .*${reason}" "${LOG_FILE}"
    [[ ! -s "${tmp}/stderr" ]]
    ! grep -Eiq 'secret-password|student@example\.test|/private/|setup-moodledata-acl|check moodledata ACL' \
        "${tmp}/stdout" "${LOG_FILE}"
}

assert_failure socket 'local socket missing' prepare_quiz_for_backup
assert_failure fatal 'PHP CLI failed' quiz_php list
assert_failure wait 'database query failed' wait_for_open_quiz_attempts
grep -q '^@BACKUP_WAIT start ' "${tmp}/stdout"

guard_reply() {
    local status=$1 expected=$2 data=$3 count
    if count="$(printf '%b' "${data}" | quiz_validate_reply guard "${status}")"; then
        [[ "${count}" == "${expected}" ]]
    else
        [[ "${expected}" == reject ]]
    fi
}

guard_reply 0 0 '{"ok":true,"count":0}\n'
guard_reply 75 2 '{"ok":true,"count":2}'
guard_reply 0 reject '{"ok":true,"count":1,"c\\u006funt":0}'
guard_reply 0 reject '{"ok":true,"count":0e0}'
guard_reply 0 reject '{"ok":true,"count":0,"extra":{"a":1,"a":2}}'
guard_reply 0 reject '{"ok":true,"count":0}\x00'
guard_reply 75 reject '{"ok":true,"count":0}'
guard_reply 124 reject '{"ok":true,"count":0}'

quiz_zero_still_waiting() {
    if quiz_stable_zero "$@"; then
        printf 'Unexpectedly accepted a stable zero for count=%s at %s ns\n' "$@" >&2
        return 1
    fi
}

zero_since=
quiz_zero_still_waiting 0 0
quiz_zero_still_waiting 0 1999999999
quiz_stable_zero 0 2000000000
quiz_zero_still_waiting 1 2001000000
quiz_zero_still_waiting 0 3000000000
quiz_zero_still_waiting 0 4000000000
quiz_stable_zero 0 5000000000
[[ "$BACKUP_QUIZ_UNKNOWN_MAX" == $((14400 + BACKUP_QUIZ_BUFFER)) ]]
rc=0
(
    BACKUP_CONTROL_FILE="$tmp/control"
    BACKUP_NOTICE_OWNER=test
    BACKUP_QUIZ_UNKNOWN_MAX=0
    quiz_read_attempts(){ count=1; maxleft=-2; quiz_attempts_json='{}'; }
    site_fs(){ :; }
    backup_notice_path(){ echo ignored; }
    quiz_monotonic_ns(){ echo 1; }
    quiz_php_capture(){ echo 1; return 75; }
    wait_for_open_quiz_attempts
) >"$tmp/timeout" 2>&1 || rc=$?
[[ $rc == 6 ]] && grep -q '^@BACKUP_WAIT timeout 1' "$tmp/timeout" || { cat "$tmp/timeout"; exit 1; }
BACKUP_FORCE=true wait_for_open_quiz_attempts
echo 'Quiz diagnostics passed'
