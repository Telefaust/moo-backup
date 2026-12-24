#!/usr/bin/env bash
# Site coordination protocol v1. Linux, Bash 4.1+, util-linux flock.
# Keep this module independent of the backup environment. See docs/site-lock.md.
# Use a synchronous command. The subshell owns both descriptors through EXIT traps.
site_lock_run() (
    local root=${1:-} mode=${2:-} opfd startfd file
    [[ $# -ge 3 && -d $root && ( $mode == operation || $mode == exclusive ) ]] || exit 64
    shift 2
    command -v flock >/dev/null || { echo "Missing flock" >&2; exit 1; }

    file=$root/.moo-operation.lock
    [[ ! -L $file && ( ! -e $file || -f $file ) ]] || exit 1
    exec {opfd}>>"$file" || exit 1
    flock -n -E 75 "$opfd" || exit "$?"
    for file in "$root/backup-notice.json" "$root/climaintenance.html"; do
        if [[ -e $file || -L $file ]]; then
            echo "Existing site marker: $file" >&2
            exit 75
        fi
    done

    if [[ $mode == exclusive ]]; then
        file=$root/.quiz-start.lock
        [[ ! -L $file && ( ! -e $file || -f $file ) ]] || exit 1
        exec {startfd}>>"$file" || exit 1
        flock -n -E 75 "$startfd" || exit "$?"
    fi
    "$@"
)
