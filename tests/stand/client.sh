#!/usr/bin/env bash
# Second participant in the site-lock protocol. Run only on a test site.
set -euo pipefail

mode=${1:-}
hold_seconds=${CLIENT_HOLD_SECONDS:-10}
wait_seconds=${CLIENT_WAIT_SECONDS:-30}
if [[ $# != 1 || ! $mode =~ ^(operation|exclusive|maintenance)$ ||
      ! $hold_seconds =~ ^(0|[1-9][0-9]{0,5})$ || ! $wait_seconds =~ ^(0|[1-9][0-9]{0,5})$ ||
      -z ${BIN:-} || ! -d ${MOODLEDATA:-} || ! -d ${MOODLE_ROOT:-} ]]; then
    echo 'Usage: BIN=... MOODLEDATA=... MOODLE_ROOT=... bash client.sh operation|exclusive|maintenance' >&2
    exit 64
fi
source "$BIN/lib/site_lock.sh"
# common.sh also initializes the Backup environment. Keep the fixture's Moodle root.
client_moodle_root=$MOODLE_ROOT
source "$BIN/lib/common.sh"
source "$BIN/lib/quiz.sh"
MOODLE_ROOT=$client_moodle_root
MOODLE_CFG_dataroot=$MOODLEDATA
unset MOO_TRACK_MARKERS

notice="$MOODLEDATA/backup-notice.json"
maintenance="$MOODLEDATA/climaintenance.html"
notice_token=
maintenance_token=

client_cleanup() {
    local status=$1 cleanup_failed=0
    trap '' HUP INT TERM
    if [[ -n $maintenance_token ]]; then
        site_fs remove "$maintenance" "$maintenance_token" || cleanup_failed=1
    fi
    if [[ -n $notice_token ]]; then
        site_fs remove "$notice" "$notice_token" || cleanup_failed=1
    fi
    if (( cleanup_failed )); then
        echo 'client: marker cleanup failed' >&2
        (( status != 0 )) || status=1
    fi
    exit "$status"
}

client_publish() {
    # Finish publication and return its ownership token even on group cancellation.
    trap '' HUP INT TERM
    site_fs publish "$1" <<< "$2"
}

client_guard() {
    local deadline=$1 now remaining result status zero_since= delay quiz_command_timeout quiz_guard_count_only=true
    while true; do
        now=$(quiz_monotonic_ns) || return "$EXIT_QUIZ"
        remaining=$((deadline - now))
        if (( remaining <= 0 )); then
            echo 'client: quiz guard deadline expired' >&2
            return 124
        fi
        if (( remaining > 30000000000 )); then
            remaining=30000000000
        fi
        printf -v quiz_command_timeout '%d.%09d' "$((remaining / 1000000000))" "$((remaining % 1000000000))"
        status=0
        site_fs verify "$notice" "$notice_token" || return "$EXIT_QUIZ"
        result=$(quiz_php_capture guard) || status=$?
        site_fs verify "$notice" "$notice_token" || return "$EXIT_QUIZ"
        now=$(quiz_monotonic_ns) || return "$EXIT_QUIZ"
        remaining=$((deadline - now))
        if (( remaining <= 0 )); then
            echo 'client: quiz guard deadline expired' >&2
            return 124
        fi
        if [[ $status != 0 && $status != 75 ]]; then
            printf 'client: guard failed (%s): %s\n' "$status" "$result" >&2
            return "$status"
        fi
        if quiz_stable_zero "$result" "$now"; then
            return 0
        fi
        if [[ $result == 0 ]]; then
            delay=$((zero_since + 2000000000 - now))
        else
            delay=1000000000
        fi
        if (( delay > remaining )); then
            delay=$remaining
        fi
        sleep "$(printf '%d.%09d' "$((delay / 1000000000))" "$((delay % 1000000000))")"
    done
}

client_run() {
    # site_lock_run has its own local mode (maintenance takes an exclusive lock).
    local mode=$1 deadline now quiz_validate_environment=true
    trap 'client_cleanup "$?"' EXIT
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 143' TERM

    quiz_php_capture env-check || return "$EXIT_QUIZ"
    if [[ $mode != operation ]]; then
        notice_token=$(client_publish "$notice" '{"message":"Stand client: finish active quiz attempts","block_new_quiz_attempts":true,"poll_seconds":1}')
        now=$(quiz_monotonic_ns) || return "$EXIT_QUIZ"
        deadline=$((now + wait_seconds * 1000000000))
        client_guard "$deadline" || return "$?"
        site_fs verify "$notice" "$notice_token" || return "$EXIT_QUIZ"
        now=$(quiz_monotonic_ns) || return "$EXIT_QUIZ"
        if (( now >= deadline )); then
            echo 'client: quiz guard deadline expired' >&2
            return 124
        fi
    fi
    if [[ $mode == maintenance ]]; then
        maintenance_token=$(client_publish "$maintenance" '<!doctype html><meta charset="utf-8"><title>Maintenance</title><p>Stand client maintenance simulation</p>')
    fi

    printf 'client: running %s\n' "$mode"
    sleep "$hold_seconds"
}

lock_mode=$mode
[[ $mode != maintenance ]] || lock_mode=exclusive

client_worker() {
    # Keep the group leader alive until the lock owner's cleanup completes.
    trap ':' HUP INT TERM
    site_lock_run "$MOODLEDATA" "$lock_mode" client_run "$mode"
}

# A distinct job group lets a signal sent to this script cancel the lock owner
# and its current command. Wait for the owner's EXIT trap before returning.
set -m
worker=
cancelled=0
client_cancel() {
    cancelled=$1
    if [[ -n $worker ]]; then
        kill -s "$2" -- "-$worker" 2>/dev/null || true
    fi
}
trap 'client_cancel 129 HUP' HUP
trap 'client_cancel 130 INT' INT
trap 'client_cancel 143 TERM' TERM
client_worker &
worker=$!
if (( cancelled )); then
    kill -s TERM -- "-$worker" 2>/dev/null || true
fi
status=0
wait "$worker" || status=$?
if (( cancelled )); then
    trap '' HUP INT TERM
    wait "$worker" || true
    exit "$cancelled"
fi
if (( status == 0 )); then
    printf 'client: finished %s\n' "$mode"
fi
exit "$status"
