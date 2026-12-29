#!/usr/bin/env bash
# Real dispatcher, deadline logic and EXIT trap, no actual site or maintenance.
set -euo pipefail
cd "$(dirname "$0")/.."
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
mkdir "$tmp/lib" "$tmp/site"
touch "$tmp/site/config.php" "$tmp/lib/quiz_backup.php"
cp remote/moodle-backup.sh "$tmp/"
cp remote/lib/*.sh "$tmp/lib/"
cat > "$tmp/moodle-backup.env" <<'ENV'
BACKUPER_LOCATION="$SCRIPT_DIR/site"
BACKUPER_STORAGE_PATH="$SCRIPT_DIR"
BACKUP_SIMULATE=false
ENV
cat >> "$tmp/lib/plugins.sh" <<'STUB'

require_commands(){ :; }
load_moodle_config(){ MOODLE_CFG_dataroot="$SCRIPT_DIR/data"; }
site_lock_run(){ "$3"; }
init_backup_dirs(){ BACKUP_DIR="$SCRIPT_DIR"; }
init_logging(){ LOG_FILE="$SCRIPT_DIR/test.log"; }
check_disk_space(){ :; }
validate_extra_config(){ :; }
verify_acl_tools_available(){ :; }
check_dataroot_maintenance_write(){ :; }
prepare_quiz_for_backup(){ BACKUP_NOTICE_OWNER=test; echo notice; }
site_fs(){ :; }
backup_notice_path(){ echo ignored; }
quiz_read_attempts(){ count=1; maxleft="$LEFT"; quiz_attempts_json='{}'; }
quiz_monotonic_ns(){
    if [[ -s "$SCRIPT_DIR/clock" ]]; then echo 14520000000000
    else echo tick > "$SCRIPT_DIR/clock"; echo 0; fi
}
quiz_php_capture(){ echo 1; return 75; }
backup_control_read(){ echo "$ACTION"; }
backup_control_clear(){ echo cleared; }
remove_backup_notice(){ echo removed; }
enable_maintenance(){ echo enabled; }
disable_maintenance(){ :; }
simulate_backup_data(){ echo simulated; }
finalize_backup(){ :; }
write_error_log(){ :; }
sleep(){ exit 99; }
STUB

check() {
    local rc=0 output="$tmp/output"
    : > "$tmp/clock"
    # Start each virtual clock at zero in a fresh process.
    LEFT=$1 ACTION=$2 MOO_SUPERVISOR_PID=$BASHPID \
        bash "$tmp/moodle-backup.sh" --simulate > "$output" 2>&1 || rc=$?
    [[ $rc == "$3" ]] || { cat "$output"; exit 1; }
    grep -qx 'notice' "$output"
    grep -q '^@BACKUP_WAIT start 14520 ' "$output"
    grep -qx 'cleared' "$output"
    if [[ $rc == 0 ]]; then
        grep -qx 'enabled' "$output"
        grep -qx 'simulated' "$output"
    else
        grep -qx 'removed' "$output"
        if grep -Eq '^(enabled|simulated)$' "$output"; then exit 1; fi
        if [[ $rc == 6 ]]; then grep -qx '@BACKUP_WAIT timeout 1' "$output"; fi
    fi
}
unset BACKUP_QUIZ_UNKNOWN_MAX BACKUP_QUIZ_BUFFER
check 14400 "" 6
check -2 "" 6
check 14400 cancel 5
check 14400 force 0
echo 'PASS timed and unlimited quiz deadlines, cleanup, cancel and force'
