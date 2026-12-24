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
touch "$tmp/done"
wait "$writer"
php tests/start.php "$data" allowed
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

source remote/lib/backup_notice.sh
log_info() { echo "$*"; }
log_warn() { echo "$*" >&2; }
MOODLE_CFG_dataroot=$data
write_backup_notice test
php tests/start.php "$data" blocked
echo other > "$data/backup-notice.json"
remove_backup_notice
[[ $(cat "$data/backup-notice.json") == other ]]
rm "$data/backup-notice.json"
write_backup_notice test
echo replaced > "$data/new"
mv "$data/new" "$data/backup-notice.json"
remove_backup_notice
[[ $(cat "$data/backup-notice.json") == replaced ]]
echo "PASS foreign notice retained on overwrite and replacement"
