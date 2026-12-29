#!/usr/bin/env bash
# Quiz preparation and wait logic for Moodle backup.

BACKUP_CONTROL_FILE=""
BACKUP_QUIZ_PREP=true
BACKUP_FORCE=false
BACKUP_QUIZ_POLL="${BACKUP_QUIZ_POLL:-30}"
BACKUP_QUIZ_BUFFER="${BACKUP_QUIZ_BUFFER:-120}"
BACKUP_QUIZ_UNKNOWN_MAX="${BACKUP_QUIZ_UNKNOWN_MAX:-$((14400 + BACKUP_QUIZ_BUFFER))}"

quiz_php_script() {
    echo "${LIB_DIR}/quiz_backup.php"
}

quiz_php_bin() {
    if [[ -n "${MOOBACKUP_QUIZ_PHP:-}" ]]; then
        if [[ -x "${MOOBACKUP_QUIZ_PHP}" ]]; then
            echo "${MOOBACKUP_QUIZ_PHP}"
            return 0
        fi
        echo ""
        return 1
    fi
    if [[ -x /usr/bin/php ]]; then
        echo "/usr/bin/php"
        return 0
    fi
    local php
    php="$(command -v php 2>/dev/null || true)"
    if [[ -z "${php}" || ! -x "${php}" ]]; then
        echo ""
        return 1
    fi
    echo "${php}"
}

quiz_php_error_reason() {
    # Never relay PHP/Moodle output: it can include credentials, queries and student data.
    if grep -Eiq 'mysqli|mysql|mariadb' "$@" &&
        grep -Eiq '(^|[^[:digit:]])2002([^[:digit:]]|$)|mysqli.*connect|mysql[^[:alnum:]]+socket|local mysql server through socket' "$@" &&
        grep -Eiq 'no such file or directory|socket.*(not found|does not exist)' "$@"; then
        echo "Moodle CLI cannot reach MySQL/MariaDB (local socket missing). Check the database service and PHP CLI socket settings."
    elif grep -Eiq 'DATABASE_UNAVAILABLE|dml_connection_exception|database connection failed|could not connect to (the )?database|mysqli.*(connect|2002|1045)|sqlstate.*(08006|08001)' "$@"; then
        echo "Moodle CLI database connection failed. Check the database service and connection settings."
    elif grep -Eq 'PLUGIN_MISSING|PLUGIN_VERSION_MISMATCH|PLUGIN_DISABLED|PLUGIN_STATE_UNKNOWN' "$@"; then
        echo "Check Moodle core, allversionshash and installation and activation of local_backupnotice (2026122400) and quizaccess_backupnotice (2026122900)."
    elif grep -q 'NOTICE_DISABLED' "$@"; then
        echo "Enable notifications in local_backupnotice before quiz preparation."
    elif grep -q 'ADMIN_MAINTENANCE' "$@"; then
        echo "Moodle administrative maintenance is already enabled."
    elif grep -Eq 'LOCK_ACCESS_DENIED|FLOCK_UNAVAILABLE|MARKER_PUBLICATION_FAILED' "$@"; then
        echo "Check site locks, permissions and safe marker publication with env-check."
    elif grep -Eiq 'dml_(read|write|missing_record)_exception|error (reading|writing) (from|to) database|sqlstate' "$@"; then
        echo "Moodle CLI database query failed."
    elif grep -Fq 'ERROR: config.php not readable in moodle root' "$@"; then
        echo "Moodle config.php is not readable by the backup user."
    elif grep -Eiq 'php (fatal|parse) error|php fatal:|syntax error|uncaught (error|typeerror|parseerror)' "$@"; then
        echo "PHP CLI failed while running the Moodle quiz helper."
    else
        echo "Moodle CLI quiz helper failed."
    fi
}

quiz_monotonic_ns() {
    python3 -I -c 'from time import monotonic_ns; print(monotonic_ns())'
}

# Update the caller's zero_since only after a validated observation.
quiz_stable_zero() {
    local count=$1 now=$2
    if [[ "${count}" != 0 ]]; then
        zero_since=""
    elif [[ -z "${zero_since}" ]]; then
        zero_since="${now}"
    elif (( now - zero_since >= 2000000000 )); then
        return 0
    fi
    return 1
}

quiz_validate_reply() {
    python3 -I -c '
import json
import os
import subprocess
import sys

def object_without_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result

def reject_constant(value):
    raise ValueError("invalid constant")

command, status, expected_root = sys.argv[1:]
try:
    reply = json.loads(sys.stdin.buffer.read().decode("utf-8"),
                       object_pairs_hook=object_without_duplicates,
                       parse_constant=reject_constant)
    if not isinstance(reply, dict) or reply.get("ok") is not True or reply.get("reason") is not None:
        sys.exit(1)
    if command == "guard":
        count = reply.get("count")
        if type(count) is not int or not ((status == "0" and count == 0) or (status == "75" and count > 0)):
            sys.exit(1)
        print(count)
        sys.exit(0)
    if status != "0" or type(reply.get("protocol")) is not int or reply["protocol"] != 1:
        sys.exit(1)
    if reply.get("library_version") != "1.0.0" or "reason" not in reply:
        sys.exit(1)
    dataroot = reply.get("dataroot")
    if not isinstance(dataroot, str) or not os.path.isabs(dataroot) or not os.path.isabs(expected_root):
        sys.exit(1)
    if not os.path.isdir(dataroot) or os.path.realpath(dataroot) != os.path.realpath(expected_root):
        sys.exit(1)
    filesystem = reply.get("filesystem")
    if not isinstance(filesystem, str) or not filesystem:
        sys.exit(1)
    mount_type = subprocess.check_output(
        ["findmnt", "-n", "-o", "FSTYPE", "-T", expected_root], text=True,
    ).strip()
    if filesystem != mount_type:
        sys.exit(1)
    if any(reply.get(key) is not True for key in ("flock_available", "locks_accessible",
           "marker_publication", "quizaccess_backupnotice_installed", "notice_enabled")):
        sys.exit(1)
    if reply.get("admin_maintenance") is not False:
        sys.exit(1)
    plugins = reply.get("plugins")
    if not isinstance(plugins, dict):
        sys.exit(1)
    for name, version in (("local_backupnotice", 2026122400), ("quizaccess_backupnotice", 2026122900)):
        plugin = plugins.get(name)
        if not isinstance(plugin, dict) or plugin.get("installed_and_upgraded") is not True:
            sys.exit(1)
        for key in ("versiondisk", "versiondb"):
            if type(plugin.get(key)) is not int or plugin[key] != version:
                sys.exit(1)
        if plugin.get("enabled") is True and plugin.get("enabled_applicable", True) is True:
            continue
        if (name == "local_backupnotice" and "enabled" in plugin and plugin["enabled"] is None
                and plugin.get("enabled_applicable") is False):
            continue
        sys.exit(1)
except (ValueError, OSError, RecursionError, subprocess.SubprocessError):
    sys.exit(1)
' "$1" "$2" "${MOODLE_CFG_dataroot:-}"
}

quiz_php_capture() {
    local script php_bin tmp errtmp rc=0
    script="$(readlink -f "$(quiz_php_script)" 2>/dev/null || quiz_php_script)"
    if ! php_bin="$(quiz_php_bin)"; then
        echo "PHP CLI executable not found. Check MOOBACKUP_QUIZ_PHP in moodle-backup.env."
        return "${EXIT_QUIZ}"
    fi
    if [[ ! -r "${script}" ]]; then
        echo "Moodle CLI quiz helper (quiz_backup.php) is not readable."
        return "${EXIT_QUIZ}"
    fi
    if ! tmp="$(mktemp "${TMPDIR:-/tmp}/moobackup-quiz.XXXXXX" 2>/dev/null)"; then
        echo "Could not capture Moodle CLI quiz helper output."
        return "${EXIT_QUIZ}"
    fi
    if ! errtmp="$(mktemp "${TMPDIR:-/tmp}/moobackup-quiz.XXXXXX" 2>/dev/null)"; then
        rm -f -- "${tmp}"
        echo "Could not capture Moodle CLI quiz helper diagnostics."
        return "${EXIT_QUIZ}"
    fi

    if [[ "${1:-}" == guard ]]; then
        python3 -I -c '
import subprocess
import sys

try:
    status = subprocess.call(sys.argv[2:], timeout=float(sys.argv[1]))
except subprocess.TimeoutExpired:
    sys.exit(124)
except OSError:
    sys.exit(6)
sys.exit(status if status >= 0 else 128 - status)
' "${quiz_command_timeout:-30}" "${php_bin}" "${script}" "$@" --moodle-root="${MOODLE_ROOT}" \
            >"${tmp}" 2>"${errtmp}" || rc=$?
    else
        "${php_bin}" "${script}" "$@" --moodle-root="${MOODLE_ROOT}" >"${tmp}" 2>"${errtmp}" || rc=$?
    fi
    if [[ "${1:-}" == guard && ( "${rc}" -eq 0 || "${rc}" -eq 75 ) ]]; then
        local count
        if ! count="$(quiz_validate_reply guard "${rc}" <"${tmp}" 2>/dev/null)"; then
            echo "Moodle CLI returned invalid quiz guard data."
            rc="${EXIT_QUIZ}"
        fi
        if [[ "${rc}" -ne "${EXIT_QUIZ}" ]]; then
            if [[ ${quiz_guard_count_only:-false} == true ]]; then
                printf '%s\n' "${count}"
            else
                printf '{"ok":true,"count":%s}\n' "${count}"
            fi
        fi
    elif [[ "${1:-}" == guard && "${rc}" -eq 124 ]]; then
        echo "Moodle CLI quiz guard timed out."
        rc="${EXIT_QUIZ}"
    elif [[ "${1:-}" == env-check && "${rc}" -eq 0 && ${quiz_validate_environment:-false} == true ]]; then
        if ! quiz_validate_reply env-check "${rc}" <"${tmp}" 2>/dev/null; then
            echo "Moodle CLI quiz environment check failed."
            rc="${EXIT_QUIZ}"
        fi
    elif [[ "${rc}" -eq 0 ]]; then
        cat -- "${tmp}"
    else
        quiz_php_error_reason "${tmp}" "${errtmp}"
        rc="${EXIT_QUIZ}"
    fi
    rm -f -- "${tmp}" "${errtmp}"
    return "${rc}"
}

quiz_report_error() {
    log_error "$1"
    printf '@QUIZ_ERROR %s\n' "$1"
}

quiz_abort() {
    quiz_report_error "$1"
    exit "${EXIT_QUIZ}"
}

quiz_php() {
    local out json rc=0
    out="$(quiz_php_capture "$@")" || rc=$?
    if [[ "${rc}" -eq "${EXIT_QUIZ}" ]]; then
        quiz_report_error "${out}"
        return "${EXIT_QUIZ}"
    fi
    if [[ "${1:-}" == list ]]; then
        if ! json="$(quiz_extract_json list <<< "${out}")"; then
            quiz_report_error "Moodle CLI returned an invalid quiz attempt list."
            return "${EXIT_QUIZ}"
        fi
        out="${json}"
    fi
    printf '%s\n' "${out}"
    return "${rc}"
}

# Moodle bootstrap may write text around the JSON. Validate before emitting any of it.
quiz_extract_json() {
    local php_bin
    php_bin="$(quiz_php_bin)" || return 1
    "${php_bin}" -r '
        $in = stream_get_contents(STDIN);
        if (!preg_match("/\{.*\}/s", $in, $m)) {
            exit(1);
        }
        $j = json_decode($m[0], true);
        if (!is_array($j)) {
            exit(1);
        }
        if ($argv[1] !== "env-check" &&
                (!is_int($j["count"] ?? null) || $j["count"] < 0 ||
                    !is_array($j["attempts"] ?? null) ||
                    $j["count"] !== count($j["attempts"]) ||
                    !array_key_exists("max_seconds_left", $j) ||
                    ($j["max_seconds_left"] !== null && !is_int($j["max_seconds_left"])) ||
                    !is_bool($j["has_unknown_deadline"] ?? null))) {
            exit(1);
        }
        if ($argv[1] === "summary") {
            $maxleft = $j["max_seconds_left"] ?? ($j["has_unknown_deadline"] ? -2 : 0);
            printf("%d %d\n", $j["count"], $maxleft);
        }
        echo json_encode($j, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE);
    ' -- "$1" 2>/dev/null
}

init_quiz_backup_paths() {
    BACKUP_CONTROL_FILE="${BACKUP_DIR}/control"
    rm -f "${BACKUP_CONTROL_FILE}"
}

backup_control_read() {
    if [[ ! -f "${BACKUP_CONTROL_FILE}" ]]; then
        echo ""
        return 0
    fi
    tr -d '\r\n' < "${BACKUP_CONTROL_FILE}"
}

backup_control_clear() {
    rm -f "${BACKUP_CONTROL_FILE}"
}

# Fill the caller's local count, maxleft and quiz_attempts_json from one snapshot.
quiz_read_attempts() {
    local raw snapshot
    raw="$(quiz_php_capture list)" || quiz_abort "${raw}"
    snapshot="$(quiz_extract_json summary <<< "${raw}")" ||
        quiz_abort "Moodle CLI returned an invalid quiz attempt list."
    read -r count maxleft <<< "${snapshot%%$'\n'*}"
    quiz_attempts_json="${snapshot#*$'\n'}"
}

report_quiz_attempts() {
    printf '@QUIZ_ATTEMPTS %s\n' "${quiz_attempts_json}"
}

compute_banner_maintenance_at() {
    local maxleft="$1"
    local target
    if [[ "${maxleft}" -lt 0 ]]; then
        target=$(( $(date +%s) + BACKUP_QUIZ_UNKNOWN_MAX ))
    else
        target=$(( $(date +%s) + maxleft + BACKUP_QUIZ_BUFFER ))
    fi
    date -d "@${target}" -Iseconds 2>/dev/null || date -r "${target}" -Iseconds 2>/dev/null || echo ""
}

quiz_require_backupnotice_access() {
    local out quiz_validate_environment=true
    out="$(quiz_php_capture env-check)" || quiz_abort "${out}"
    log_info "quizaccess_backupnotice: OK (new quiz attempts blocked via backup-notice.json)"
}

prepare_quiz_for_backup() {
    ERROR_STEP="prepare_quiz_for_backup"
    local count maxleft quiz_attempts_json maintenance_at

    init_quiz_backup_paths
    log_info "Quiz runner: $(id -un 2>/dev/null || true) (quiz_backup.php via Moodle CLI bootstrap)"
    quiz_require_backupnotice_access

    quiz_read_attempts

    log_info "Open quiz attempts before preparation: ${count}"
    report_quiz_attempts

    maintenance_at="$(compute_banner_maintenance_at "${maxleft}")"
    write_backup_notice "" "${maintenance_at}" "${BACKUP_QUIZ_POLL}"
}

wait_for_open_quiz_attempts() {
    ERROR_STEP="wait_for_open_quiz_attempts"
    local count maxleft quiz_attempts_json waited=0 wait_limit="" unknown_limit="${BACKUP_QUIZ_UNKNOWN_MAX}"
    local start_ns end_ns now zero_since="" guard_count guard_status quiz_guard_count_only=true

    if [[ "${BACKUP_FORCE}" == "true" ]]; then
        log_warn "Skipping quiz wait (--force)"
        return 0
    fi

    quiz_read_attempts
    start_ns="$(quiz_monotonic_ns)" || quiz_abort "Could not read the monotonic clock."
    if [[ "${count}" != 0 ]]; then
        quiz_begin_wait
    fi

    while true; do
        if quiz_wait_force_or_cancel; then
            return 0
        fi

        if [[ -n "${wait_limit}" && -z "${zero_since}" ]]; then
            quiz_read_attempts
            report_quiz_attempts
        fi
        site_fs verify "$(backup_notice_path)" "$BACKUP_NOTICE_OWNER" || quiz_abort "Backup notice lost or changed."
        guard_status=0
        guard_count="$(quiz_php_capture guard)" || guard_status=$?
        site_fs verify "$(backup_notice_path)" "$BACKUP_NOTICE_OWNER" || quiz_abort "Backup notice lost or changed."
        if quiz_wait_force_or_cancel; then
            return 0
        fi
        if [[ "${guard_status}" -ne 0 && "${guard_status}" -ne 75 ]]; then
            quiz_abort "${guard_count}"
        fi
        now="$(quiz_monotonic_ns)" || quiz_abort "Could not read the monotonic clock."
        if quiz_stable_zero "${guard_count}" "${now}"; then
            log_info "No open quiz attempts for at least 2 seconds — continuing"
            if [[ -n "${wait_limit}" ]]; then
                echo "@BACKUP_WAIT done 0"
            fi
            backup_control_clear
            return 0
        fi
        if [[ "${guard_count}" == 0 ]]; then
            sleep 2
            continue
        fi

        if [[ -z "${wait_limit}" ]]; then
            quiz_read_attempts
            report_quiz_attempts
            count="${guard_count}"
            start_ns="${now}"
            quiz_begin_wait
        fi
        waited=$(( (now - start_ns) / 1000000000 ))
        if [[ "${now}" -ge "${end_ns}" ]]; then
            log_warn "Quiz wait timeout (${wait_limit}s) with ${guard_count} attempt(s) still open — cancelling"
            echo "@BACKUP_WAIT timeout ${guard_count}"
            backup_control_clear
            quiz_abort "Quiz wait timed out with active attempts. Backup cancelled before maintenance."
        fi

        local remaining=$(( wait_limit - waited ))
        local pct=0
        if [[ "${wait_limit}" -gt 0 ]]; then
            pct=$(( waited * 100 / wait_limit ))
        fi
        report_progress "quizwait" "${pct}" "${guard_count} open, ~${remaining}s max wait left"
        echo "@BACKUP_WAIT poll ${guard_count} ${remaining}"

        if (( BACKUP_QUIZ_POLL < remaining )); then
            sleep "${BACKUP_QUIZ_POLL}"
        else
            sleep "${remaining}"
        fi
    done
}

quiz_begin_wait() {
    if [[ "${maxleft}" -eq -2 ]]; then
        wait_limit="${unknown_limit}"
        log_warn "Open quiz attempts without known deadline — waiting up to ${wait_limit}s (force to skip)"
    elif [[ "${maxleft}" -gt 0 ]]; then
        wait_limit=$(( maxleft + BACKUP_QUIZ_BUFFER ))
    else
        wait_limit="${BACKUP_QUIZ_BUFFER}"
    fi
    end_ns=$(( start_ns + wait_limit * 1000000000 ))
    log_info "Waiting for ${count} open quiz attempt(s), up to ${wait_limit}s (poll ${BACKUP_QUIZ_POLL}s)"
    echo "@BACKUP_WAIT start ${wait_limit} ${BACKUP_QUIZ_POLL}"
}

quiz_wait_force_or_cancel() {
    local control
    control="$(backup_control_read)"
    case "${control}" in
        cancel)
            log_warn "Backup cancelled by operator during quiz wait"
            backup_control_clear
            # The Backup EXIT trap owns marker cleanup and reports failures.
            exit "${EXIT_CANCELLED}"
            ;;
        force)
            log_warn "Backup forced by operator — proceeding with open quiz attempts"
            backup_control_clear
            return 0
            ;;
    esac
    return 1
}
