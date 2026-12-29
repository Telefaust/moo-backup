#!/usr/bin/env bash
# Run in a disposable local directory. Does not read a Moodle config.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
lib=lib
if [[ ! -f $lib/site_lock.sh ]]; then lib=remote/lib; fi
source "$lib/site_lock.sh"
unset SITE_EVENT_FD MOO_TRACK_MARKERS
php -l "$lib/quiz_backup.php"
python3 -I -c 'import sys; assert sys.version_info >= (3, 8)'
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
data="$tmp/data"
mkdir "$data"
export XDG_STATE_HOME="$tmp/state"
site_fs probe "$data"
site_lock_run "$data" exclusive true
attempt() {
    local expected=$1 reason=$2 actual=0
    shift 2
    SITE_EVENT_FD=8 site_lock_run "$@" 8>"$tmp/event" || actual=$?
    [[ $actual == "$expected" ]]
    python3 -I -c '
import json, sys
e = json.load(sys.stdin)
assert e["reason"] == sys.argv[1]
assert e["callback_started"] is (sys.argv[1] == "CALLBACK_ENTER")
assert e["rc"] == (0 if e["callback_started"] else int(sys.argv[2]))
' "$reason" "$expected" <"$tmp/event"
}
payload() {
    [[ -z ${SITE_EVENT_FD+x} && ! -e /proc/$BASHPID/fd/8 ]] || return 1
    return 75
}
attempt 75 CALLBACK_ENTER "$data" exclusive payload
attempt 64 INVALID_ARGUMENT "$data" invalid false
if SITE_EVENT_FD=2 site_lock_run "$data" operation true; then exit 1; else [[ $? == 77 ]]; fi
exec {reader}<"$data/.quiz-start.lock"
flock -s "$reader"
attempt 75 QUIZ_START_BUSY "$data" exclusive false
attempt 0 CALLBACK_ENTER "$data" operation true
exec {reader}<&-
exec {owner}>>"$data/.moo-operation.lock"
flock -x "$owner"
attempt 75 OPERATION_BUSY "$data" exclusive false
exec {owner}>&-
# SMB can report EACCES instead of EAGAIN, leaving PHP wouldblock unset.
# Require successful shared acquisition on both sides of the conflict.
fstype=$(findmnt -n -o FSTYPE -T "$data")
shared_probe() {
    php -r '
    $f = fopen($argv[1], "r");
    if (!$f) exit(1);
    $locked = flock($f, LOCK_SH | LOCK_NB, $blocked);
    if ($argv[2] === "free") exit($locked ? 0 : 1);
    if ($locked || (!$blocked && !in_array($argv[3], ["cifs", "smb3"], true))) exit(1);
    ' "$data/.quiz-start.lock" "$1" "$fstype"
}
shared_probe free
site_lock_run "$data" exclusive shared_probe busy
shared_probe free
for marker in backup-notice.json climaintenance.html; do
    reason=NOTICE_PRESENT
    if [[ $marker == climaintenance.html ]]; then reason=MAINTENANCE_PRESENT; fi
    token=$(printf test | site_fs publish "$data/$marker")
    attempt 75 "$reason" "$data" exclusive false
    site_fs remove "$data/$marker" "$token"
done
site_lock_run "$data" exclusive true
echo 'PASS coordination: publication, PHP/Bash contention, events and release'
