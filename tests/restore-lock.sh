#!/usr/bin/env bash
# Linux integration. Only the private fixture below is used for backup and restore.
set -euo pipefail
cd "$(dirname "$0")/.."
bash tests/restore-cache.sh
source remote/lib/site_lock.sh
source remote/lib/archive.sh
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
data="$tmp/target data"
backup="$tmp/archive"
mkdir -p "$data/sub" "$backup"
printf 'original\n' > "$data/sub/.quiz-start.lock"
echo normal > "$data/value"
touch "$data/.moo-operation.lock" "$data/.quiz-start.lock"
before=$(stat -c '%d:%i' "$data/.moo-operation.lock" "$data/.quiz-start.lock")
for name in backup-notice.json .backup-notice.fixture climaintenance.html .moo-maintenance.fixture; do
    echo stale > "$data/$name"
done
MOODLE_CFG_dataroot="$data"
BACKUP_DIR="$backup"
log_info() { echo "$*"; }
run_tar_gzip_progress() {
    local out=$2 parent=$3 name=$4
    shift 4
    tar -C "$parent" "$@" -czf "$out" "$name"
}
for BACKUP_FULL in false true; do
    backup_moodledata
    names=$(tar -tzf "$backup/moodledata.tar.gz")
    grep -Fxq 'target data/sub/.quiz-start.lock' <<< "$names"
    [[ $(wc -l <<< "$names") == 4 ]]
done

# Simulate an older archive containing both lock files and live markers.
tar -C "$tmp" -czf "$backup/moodledata.tar.gz" "target data"
echo '{"components":["moodledata.tar.gz"]}' > "$backup/manifest.json"
rm "$data/backup-notice.json" "$data/.backup-notice.fixture" "$data/.moo-maintenance.fixture"
echo modified > "$data/value"
restore=(bash restore/moodle-restore.sh --archive "$backup" --dataroot "$data" --components moodledata --overwrite)
busy() {
    local rc=0
    "$@" || rc=$?
    [[ $rc == 75 && $(cat "$data/value") == modified && ! -e "$backup/restore.log" ]]
}
busy "${restore[@]}"
rm "$data/climaintenance.html"
site_lock_run "$data" operation busy "${restore[@]}"
flock -s "$data/.quiz-start.lock" bash -c 'rc=0; "$@" || rc=$?; [[ $rc == 75 ]]' ci "${restore[@]}"
for duration in 0 61 bogus; do
    if "${restore[@]}" --lock-probe "$duration"; then exit 1; fi
done
"${restore[@]}" --lock-probe 4 > "$tmp/probe.log" &
probe=$!
for i in {1..200}; do
    if grep -q '^@RESTORE_LOCKED|4$' "$tmp/probe.log"; then break; fi
    sleep .05
done
grep -q '^@RESTORE_LOCKED|4$' "$tmp/probe.log"
busy site_lock_run "$data" operation false
if flock -sn "$data/.quiz-start.lock" true; then exit 1; fi
wait "$probe"
[[ ! -e "$backup/restore.log" && $(cat "$data/value") == modified ]]
site_lock_run "$data" exclusive true
"${restore[@]}" --keep-previous
[[ $(cat "$data/value") == normal ]]
[[ $(stat -c '%d:%i' "$data/.moo-operation.lock" "$data/.quiz-start.lock") == "$before" ]]
[[ ! -e "$data/climaintenance.html" && ! -e "$data/backup-notice.json" ]]
[[ ! -e "$data/.backup-notice.fixture" && ! -e "$data/.moo-maintenance.fixture" ]]
previous=("$tmp"/target\ data.pre-restore-*)
[[ $(cat "$previous/value") == modified && ! -e "$previous/.moo-operation.lock" && ! -e "$previous/.quiz-start.lock" ]]
site_lock_run "$data" exclusive true
echo "PASS full and standard filters, legacy archive, restore contention and inode preservation"
