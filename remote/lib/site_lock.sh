#!/usr/bin/env bash
# Site coordination protocol v1. Linux, Bash 4.1+, Python 3.8+ and site_fs.py.
# Keep this module independent of the backup environment. See docs/site-lock.md.
# Use a synchronous command. The subshell owns both descriptors through EXIT traps.
SITE_FS_HELPER="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/site_fs.py"

site_fs() {
    "${SITE_PYTHON:-python3}" -I "$SITE_FS_HELPER" "$@"
}

# Only the lock owner emits this line. Never mix it with guard or publish stdout.
_site_entry() {
    local phase=$1 reason=$2 rc=$3 started=false
    if [[ $rc == 0 ]]; then started=true; fi
    if [[ -n $eventfd ]]; then
        trap '' PIPE
        printf '{"phase":"%s","reason":"%s","rc":%s,"callback_started":%s}\n' \
            "$phase" "$reason" "$rc" "$started" >&"$eventfd" || exit 77
        exec {eventfd}>&- || exit 77
        trap - PIPE
    fi
    if (( rc )); then exit "$rc"; fi
}

_site_acquire() {
    local status=0
    site_fs lock "$root" "$1" || status=$?
    case $status in
        0) ;;
        75) _site_entry lock "$2" 75 ;;
        *) _site_entry lock LOCK_ERROR 77 ;;
    esac
}

site_lock_run() (
    local root=${1:-} mode=${2:-} opfd startfd file eventfd=${SITE_EVENT_FD-}
    if [[ ${SITE_EVENT_FD+x} ]]; then
        [[ $eventfd =~ ^[1-9][0-9]{0,8}$ && $eventfd -gt 2 ]] || exit 77
        : >&"$eventfd" || exit 77
        unset SITE_EVENT_FD
    fi
    [[ $# -ge 3 && -d $root && ( $mode == operation || $mode == exclusive ) ]] || _site_entry args INVALID_ARGUMENT 64
    shift 2
    [[ -r "$SITE_FS_HELPER" ]] && command -v "${SITE_PYTHON:-python3}" >/dev/null || { echo "Missing site_fs.py or python3" >&2; _site_entry lock LOCK_ERROR 77; }

    file=$root/.moo-operation.lock
    [[ ! -L $file && ( ! -e $file || -f $file ) ]] || _site_entry lock LOCK_ERROR 77
    exec {opfd}>>"$file" || _site_entry lock LOCK_ERROR 77
    _site_acquire "$opfd" OPERATION_BUSY
    for file in "$root/backup-notice.json" "$root/climaintenance.html"; do
        if [[ -e $file || -L $file ]]; then
            echo "Existing site marker: $file" >&2
            if [[ $file == */backup-notice.json ]]; then _site_entry marker NOTICE_PRESENT 75; fi
            _site_entry marker MAINTENANCE_PRESENT 75
        fi
    done

    if [[ $mode == exclusive ]]; then
        file=$root/.quiz-start.lock
        [[ ! -L $file && ( ! -e $file || -f $file ) ]] || _site_entry lock LOCK_ERROR 77
        exec {startfd}>>"$file" || _site_entry lock LOCK_ERROR 77
        _site_acquire "$startfd" QUIZ_START_BUSY
    fi
    _site_entry callback CALLBACK_ENTER 0
    "$@"
)
