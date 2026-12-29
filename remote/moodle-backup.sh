#!/usr/bin/env bash
# Moodle full site backup — run on Linux host (console or cron).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ ${MOO_SUPERVISOR_PID:-} != "$PPID" ]]; then
    exec python3 -I "$SCRIPT_DIR/lib/backup_supervisor.py" "$SCRIPT_DIR/moodle-backup.sh" "$@"
fi
unset MOO_SUPERVISOR_PID
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"
source "${SCRIPT_DIR}/lib/site_lock.sh"
# shellcheck source=lib/logging.sh
source "${SCRIPT_DIR}/lib/logging.sh"
# shellcheck source=lib/config.sh
source "${SCRIPT_DIR}/lib/config.sh"
# shellcheck source=lib/permissions.sh
source "${SCRIPT_DIR}/lib/permissions.sh"
# shellcheck source=lib/progress.sh
source "${SCRIPT_DIR}/lib/progress.sh"
# shellcheck source=lib/maintenance.sh
source "${SCRIPT_DIR}/lib/maintenance.sh"
# shellcheck source=lib/database.sh
source "${SCRIPT_DIR}/lib/database.sh"
# shellcheck source=lib/archive.sh
source "${SCRIPT_DIR}/lib/archive.sh"
# shellcheck source=lib/extra.sh
source "${SCRIPT_DIR}/lib/extra.sh"
# shellcheck source=lib/backup_notice.sh
source "${SCRIPT_DIR}/lib/backup_notice.sh"
# shellcheck source=lib/quiz.sh
source "${SCRIPT_DIR}/lib/quiz.sh"
# shellcheck source=lib/plugins.sh
source "${SCRIPT_DIR}/lib/plugins.sh"

FINAL_EXIT_CODE=0

cleanup() {
    local code=$?
    trap '' HUP INT TERM PIPE
    local saved_step="${ERROR_STEP:-}"
    if [[ ${code} -ne 0 ]]; then
        FINAL_EXIT_CODE=${code}
    fi

    local cleanup_rc=0
    disable_maintenance || cleanup_rc=$EXIT_MAINTENANCE
    if [[ -n "${saved_step}" ]]; then
        ERROR_STEP="${saved_step}"
    fi

    remove_mysql_defaults_file || true
    remove_backup_notice || cleanup_rc=$EXIT_MAINTENANCE
    backup_control_clear || true
    if (( cleanup_rc )); then
        log_error "Marker cleanup failed (primary_rc=$FINAL_EXIT_CODE cleanup_rc=$cleanup_rc)" || true
        if (( FINAL_EXIT_CODE == 0 )); then
            FINAL_EXIT_CODE=$cleanup_rc
            ERROR_STEP=marker_cleanup
        fi
    fi

    if [[ ${FINAL_EXIT_CODE} -ne 0 && -n "${BACKUP_DIR:-}" ]]; then
        write_error_log "${FINAL_EXIT_CODE}" || true
    fi

    exit "${FINAL_EXIT_CODE}"
}

main() {
    if [[ ${1:-} == --marker-status || ${1:-} == --clear-marker ]]; then
        load_env
        validate_env
        MOODLE_CFG_dataroot=$(php "$LIB_DIR/parse_config.php" "$MOODLE_ROOT" --get dataroot) || exit 1
        [[ "$MOODLE_CFG_dataroot" == /* && "$MOODLE_CFG_dataroot" != / ]] || exit 1
        site_fs "${1#--}" "$MOODLE_CFG_dataroot" "${@:2}"
        return
    fi
    load_backup_settings "$@"
    require_commands
    load_moodle_config
    # A conflict must never run cleanup or touch another job’s logs/control file.
    site_lock_run "$MOODLE_CFG_dataroot" exclusive run_locked_backup
}

run_locked_backup() {
    trap 'exit 143' TERM
    trap 'exit 129' HUP
    trap 'exit 130' INT
    init_backup_dirs
    echo "@BACKUP_DIR ${BACKUP_DIR}"
    init_logging
    check_disk_space
    validate_extra_config
    verify_acl_tools_available || true
    check_dataroot_maintenance_write "$MOODLE_CFG_dataroot" || exit "$EXIT_CONFIG"

    trap cleanup EXIT
    MOO_BACKUP_OPERATION="$(python3 -I -c 'import secrets; print(secrets.token_hex(16))')"
    export MOO_BACKUP_OPERATION
    export MOO_TRACK_MARKERS=1

    if [[ "${BACKUP_SIMULATE}" == "true" ]]; then
        log_warn "Backup simulate mode — database/code/moodledata will not be archived (${BACKUP_SIMULATE_SECONDS}s delay)"
    fi

    if [[ "${BACKUP_QUIZ_PREP}" == "true" ]]; then
        if [[ ! -f "$(quiz_php_script)" ]]; then
            log_error "quiz_backup.php not found — deploy scripts"
            exit "${EXIT_QUIZ}"
        fi
        prepare_quiz_for_backup
        wait_for_open_quiz_attempts
    else
        # Skipping exam preparation must not allow a mismatched site backup.
        local versions
        versions="$(quiz_php_capture versions)" && [[ "$versions" == '"OK"' ]] ||
            quiz_abort "Cannot verify Moodle code and DB versions. Check allversionshash and installed plugins."
    fi

    enable_maintenance || exit "$EXIT_MAINTENANCE"

    if [[ "${BACKUP_SIMULATE}" == "true" ]]; then
        simulate_backup_data
    else
        backup_database
        backup_moodle_code
        backup_moodledata
        backup_extra_database
        backup_extra_code
        backup_extra_data
    fi
    finalize_backup

    ERROR_STEP=disable_maintenance
    disable_maintenance || exit "$EXIT_MAINTENANCE"
    trap - EXIT
    report_progress "complete" 100 "Backup finished"
    log_info "Backup finished successfully"
}

trap 'rc=$?; if [[ $rc == 75 ]]; then echo "Site busy (exit 75), retry later" >&2; fi' EXIT
main "$@"
