#!/usr/bin/env bash
# Exercise real Linux descriptor lifetime across PHP, Bash and a simulated backup.
set -euo pipefail
cd "$(dirname "$0")/.."
source remote/lib/site_lock.sh
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
data="$tmp/data with spaces"
mkdir "$data"
expect() {
    local expected=$1 rc=0
    shift
    "$@" || rc=$?
    [[ $rc == "$expected" ]] || { echo "Expected $expected, got $rc"; exit 1; }
}
wait_file() {
    for i in {1..200}; do
        if [[ -f $1 ]]; then return 0; fi
        sleep .05
    done
    echo "Missing $1" >&2
    exit 1
}
# Generic operation mode does not interrupt an unrelated shared reader.
php tests/start.php "$data" hold &
reader=$!
wait_file "$data/ready"
site_lock_run "$data" operation true
expect 75 site_lock_run "$data" exclusive touch "$tmp/unexpected"
touch "$data/release"
wait "$reader"
echo "PASS in-flight registration and operation-only mode"

site_lock_run "$data" exclusive bash -ec 'touch "$1/locked"; while [[ ! -e $1/done ]]; do sleep .05; done' ci "$tmp" &
writer=$!
wait_file "$tmp/locked"
expect 75 site_lock_run "$data" operation touch "$tmp/unexpected"
php tests/start.php "$data" blocked
php tests/start-s6i2.php "$data" blocked
touch "$tmp/done"
wait "$writer"
php tests/start.php "$data" allowed
php tests/start-s6i2.php "$data" allowed
mixed="$tmp/mixed"
mkdir "$mixed"
php tests/start-s6i2.php "$mixed" hold &
reader=$!
wait_file "$mixed/ready"
expect 75 site_lock_run "$mixed" exclusive true
echo '{"block_new_quiz_attempts":true}' > "$mixed/backup-notice.json"
touch "$mixed/release"
wait "$reader"
flock -n -x "$mixed/.quiz-start.lock" true
echo "PASS S6.I.2 mixed-role preflight SH lifetime"
# S6.I.6: contention with the precreation task is only needed during a block.
lab="$tmp/precreation"
mkdir "$lab"
probe_precreation() {
    php tests/start-s6i6.php "$lab" "$@"
}
probe_precreation shared allow 0 &
reader=$!
wait_file "$lab/shared.ready"
expect 75 site_lock_run "$lab" exclusive true
flock -n -x "$lab/task" true
touch "$lab/shared.go"
wait "$reader"
flock -x "$lab/.quiz-start.lock" php tests/start-s6i6.php "$lab" module allow 1
[[ $(cat "$lab/released") == 1 ]]
echo '{"block_new_quiz_attempts":true}' > "$lab/backup-notice.json"
probe_precreation hold allow 1 &
reader=$!
wait_file "$lab/hold.ready"
for mode in course module missing; do
    probe_precreation "$mode" precreatebusy 4
done
for mode in teacher view inprogress overdue; do
    probe_precreation "$mode" allow 0
done
touch "$lab/hold.go"
wait "$reader"
[[ $(cat "$lab/released") == 11 ]]
flock -n -x "$lab/task" true
probe_precreation late preventnew 1
probe_precreation notstarted preventnew 0
probe_precreation student preventnew 0
probe_precreation notify allow 1
probe_precreation snapshot previewunavailable 0
probe_precreation replica previewunavailable 0
probe_precreation unsupported previewunavailable 4
probe_precreation exception previewunavailable 4
echo "PASS S6.I.6 SH priority, cron fallback, active attempts, late commit and failure paths"
echo "PASS exclusive writer, prepared starts, active attempts, preview and release"
expect 23 site_lock_run "$data" exclusive bash -c 'exit 23'
site_lock_run "$data" exclusive true
for marker in backup-notice.json climaintenance.html; do
    echo foreign > "$data/$marker"
    expect 75 site_lock_run "$data" exclusive touch "$tmp/unexpected"
    [[ $(cat "$data/$marker") == foreign ]]
    rm "$data/$marker"
done
[[ ! -e $tmp/unexpected ]]
echo "PASS command failure, stale markers and retry"

site_fs probe "$data"
mkdir "$tmp/invalid"
ln -s "$data/.moo-operation.lock" "$tmp/invalid/.moo-operation.lock"
expect 77 site_lock_run "$tmp/invalid" operation touch "$tmp/unexpected"
[[ ! -e $tmp/unexpected ]]
source remote/lib/backup_notice.sh
log_info() { echo "$*"; }
log_warn() { echo "$*" >&2; }
MOODLE_CFG_dataroot=$data
write_backup_notice test
php tests/start.php "$data" blocked
php tests/start-s6i2.php "$data" blocked
echo other > "$data/backup-notice.json"
expect 1 remove_backup_notice
[[ -n $BACKUP_NOTICE_OWNER ]]
[[ $(cat "$data/backup-notice.json") == other ]]
rm "$data/backup-notice.json"
write_backup_notice test
echo replaced > "$data/new"
mv "$data/new" "$data/backup-notice.json"
expect 1 remove_backup_notice
[[ -n $BACKUP_NOTICE_OWNER ]]
[[ $(cat "$data/backup-notice.json") == replaced ]]
echo "PASS foreign notice retained on overwrite and replacement"
# The next independent fixture has no notice of its own.
BACKUP_NOTICE_OWNER=""

source remote/lib/maintenance.sh
log_error() { echo "$*" >&2; }
enable_maintenance
disable_maintenance
[[ ! -e $data/climaintenance.html ]]
echo foreign > "$data/climaintenance.html"
expect 1 enable_maintenance
disable_maintenance
[[ $(cat "$data/climaintenance.html") == foreign ]]
rm "$data/climaintenance.html"
enable_maintenance
echo changed > "$data/climaintenance.html"
expect 1 disable_maintenance
[[ $(cat "$data/climaintenance.html") == changed ]]
rm "$data/climaintenance.html"
enable_maintenance
cp "$data/climaintenance.html" "$data/replacement"
cp "$data/replacement" "$tmp/expected"
mv "$data/replacement" "$data/climaintenance.html"
expect 1 disable_maintenance
cmp "$data/climaintenance.html" "$tmp/expected"
echo "PASS maintenance ownership, changed content and replacement"
