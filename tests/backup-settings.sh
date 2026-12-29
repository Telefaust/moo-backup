#!/usr/bin/env bash
# Exercise the backup entry point without PHP, site locks or a running Moodle.
set -euo pipefail
cd "$(dirname "$0")/.."
tmp="$(mktemp -d "$PWD/.settings-test.XXXXXXXX")"
trap 'rm -rf -- "$tmp"' EXIT
bin="$tmp/bin"
site="$tmp/CLI site"
other="$tmp/env site"
mkdir -p "$bin/lib" "$site" "$other"
touch "$site/config.php" "$other/config.php"
cp remote/moodle-backup.sh "$bin/"
cp remote/lib/*.sh "$bin/lib/"
# The copy stops before the first external dependency or site operation.
cat >> "$bin/lib/plugins.sh" <<'STUB'

require_commands() {
    printf '%s\n' "$MOODLE_ROOT" "$BACKUPER_STORAGE_PATH" \
        "$BACKUP_FULL $BACKUP_SIMULATE $BACKUP_SIMULATE_SECONDS $BACKUP_FORCE $BACKUP_QUIZ_PREP" \
        "$BACKUPER_EXTRA_DB"
    exit 0
}
STUB
cat >> "$bin/lib/quiz.sh" <<'STUB'

quiz_php() { printf '%s\n' "$MOODLE_ROOT" "$@"; }
STUB
backup() {
    MOO_SUPERVISOR_PID=$BASHPID bash "$bin/moodle-backup.sh" "$@"
}
check() {
    local expected actual
    printf -v expected '%s\n%s\n%s\n%s' "$1" "$2" "$3" "$4"
    shift 4
    actual="$(backup "$@"; printf .)"
    [[ "$actual" == "$expected"$'\n.' ]] || { echo "Unexpected settings: $actual" >&2; exit 1; }
}
reject() {
    local rc=0
    backup "$@" >/dev/null 2>"$tmp/error" || rc=$?
    [[ $rc == 1 ]] && grep -q '^ERROR:' "$tmp/error" || exit 1
}
defaults='false false 5 false true'
envfile="$bin/moodle-backup.env"
check "$site" "$tmp/store" "$defaults" "" --moodle-root "$site" --storage "$tmp/store"
cat > "$envfile" <<EOF
BACKUPER_LOCATION='$other'
BACKUPER_STORAGE_PATH='$tmp/env store'
BACKUPER_EXTRA_DB=app
BACKUP_FULL=false
BACKUP_SIMULATE=false
BACKUP_SIMULATE_SECONDS=7
BACKUP_FORCE=false
BACKUP_QUIZ_PREP=true
EOF
check "$other" "$tmp/env store" 'false false 7 false true' app
check "$other" "$tmp/new store" 'false false 7 false true' app --storage "$tmp/new store"
check "$site" "$tmp/env store" 'false false 7 false true' app --moodle-root "$site"
echo "MOODLE_ROOT='$tmp/missing'" >> "$envfile"
reject
check "$site" "$tmp/new store" 'true true 8 true false' app \
    --full --force --no-quiz-prep --simulate --simulate-seconds 008 \
    --storage ignored --storage "$tmp/new store" --moodle-root "$site"
[[ "$(bash "$bin/lib/run_quiz_php.sh" "$site" list)" == "$site"$'\nlist' ]]
reject --moodle-root "$site" --simulate-seconds 0
reject --moodle-root "$site" --storage ""
reject --storage --simulate
reject --moodle-root
reject --simulate-seconds
echo 'exit 42' > "$envfile"
backup --help > "$tmp/help"
grep -q '^Usage:' "$tmp/help"
echo 'Backup settings passed'
