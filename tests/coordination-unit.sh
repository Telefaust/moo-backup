#!/usr/bin/env bash
# Test Bash control flow without PHP, flock or Moodle (also works in Git Bash).
set -euo pipefail
cd "$(dirname "$0")/.."
source remote/lib/site_lock.sh
source remote/lib/backup_notice.sh
source remote/lib/maintenance.sh
SITE_PYTHON=true
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
site_fs() {
    if [[ $1 == lock ]]; then
        if [[ $3 == "$opfd" ]]; then return "$first"; fi
        return "$second"
    fi
    return 1
}
log_warn() { :; }
log_error() { :; }
check_callback() {
    [[ -z ${SITE_EVENT_FD+x} ]] || return 1
    if (: >&8) 2>/dev/null; then return 2; fi
    return 75
}
attempt() {
    local first=$1 second=$2 rc=0
    SITE_EVENT_FD=8 site_lock_run "$tmp" exclusive check_callback 8>"$tmp/event" || rc=$?
    [[ $rc == "$3" ]]
    grep -q "$4" "$tmp/event"
    [[ $(wc -l <"$tmp/event") == 1 ]]
}
attempt 0 0 75 CALLBACK_ENTER
attempt 75 0 75 OPERATION_BUSY
attempt 0 75 75 QUIZ_START_BUSY
attempt 0 77 77 LOCK_ERROR
touch "$tmp/climaintenance.html"
attempt 0 0 75 MAINTENANCE_PRESENT
touch "$tmp/backup-notice.json"
attempt 0 0 75 NOTICE_PRESENT
MOODLE_CFG_dataroot=$tmp
BACKUP_NOTICE_OWNER=token
if remove_backup_notice; then exit 1; fi
[[ $BACKUP_NOTICE_OWNER == token ]]
if enable_maintenance; then exit 1; fi
[[ $MAINTENANCE_ENABLED == false ]]
echo 'PASS lock entry classification, callback isolation and failed cleanup'
