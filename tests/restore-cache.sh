#!/usr/bin/env bash
# Run the actual restore dispatcher on an isolated fixture with a fake PHP CLI.
set -euo pipefail
cd "$(dirname "$0")/.."
source restore/moodle-restore.sh
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
WORK_DIR=$tmp
WEBROOT=$tmp/site
DATAROOT=$tmp/data
DB_HOST=localhost
DB_NAME=fixture
mkdir -p "$WEBROOT/admin/cli" "$DATAROOT"
touch "$WEBROOT/config.php" "$WEBROOT/admin/cli/purge_caches.php"
PYTHON=fixture_python
fixture_python() {
    if [[ "$2" == */restore_access.py ]]; then echo "direct off"; return; fi
    [[ "$3" == check-site && "$4" == "$WEBROOT/config.php" && "$5" == "$DATAROOT" ]] || return 1
    [[ "$MOODLE_DB" == false || ( "$6" == localhost && "$7" == fixture ) ]] || return 1
    [[ "$fault" != target ]]
}
check_databases() { :; }
restore_files() { :; }
restore_database() { :; }
restore_extra() { :; }
chown() { :; }
php() {
    if [[ "$1" == */purge_caches.php ]]; then
        echo purge >>"$tmp/calls"
        [[ "$fault" != purge ]]
    else
        [[ "$2" == versions && "$3" == "--moodle-root=$WEBROOT" ]] || return 1
        echo versions >>"$tmp/calls"
        if [[ "$fault" == mismatch ]]; then echo '"HASH_MISMATCH"'; return 6; fi
        if [[ "$fault" == silent ]]; then return 0; fi
        echo '"OK"'
    fi
}
fault=none
for MOODLE_CODE in true false; do
    for MOODLE_DB in true false; do
        for MOODLE_DATA in true false; do
            : >"$tmp/calls"
            WANT_EXTRA=true
            (run_restore) >"$tmp/result"
            if [[ "$MOODLE_CODE$MOODLE_DB$MOODLE_DATA" == falsefalsefalse ]]; then
                [[ ! -s "$tmp/calls" ]]
            else
                [[ "$(cat "$tmp/calls")" == $'purge\nversions' ]]
                grep -q 'allversionshash match' "$tmp/result"
            fi
        done
    done
done
MOODLE_DATA=true
WANT_EXTRA=false
for fault in target purge mismatch silent; do
    : >"$tmp/calls"
    (run_restore) >"$tmp/result"
    grep -q '^@MOODLE_WARNING|' "$tmp/result"
    grep -q 'completed with Moodle warnings' "$tmp/result"
    if [[ "$fault" == target ]]; then [[ ! -s "$tmp/calls" ]]; fi
done
: >"$tmp/calls"
(DRY_RUN=true; run_restore) >"$tmp/result"
[[ ! -s "$tmp/calls" ]]
echo 'PASS Moodle purge, verification, warnings, Extra only and dry run'
