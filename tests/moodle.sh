#!/usr/bin/env bash
# Run only against the ephemeral database service created by GitHub Actions.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && -n ${RUNNER_TEMP:-} ]] || exit 1
cd "$(dirname "$0")/.."
tmp=$(mktemp -d "$RUNNER_TEMP/moo-ci.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
m="$tmp/moodle"
data="$tmp/data"
mkdir "$m" "$data"
cp -R remote "$tmp/bin"
cp VERSION "$tmp/"
sha=e5429f2831597d512042d1e1b2f0e192e60fd7c4
curl --retry 2 -fsSL "https://codeload.github.com/moodle/moodle/tar.gz/$sha" -o "$tmp/src.tgz"
tar xzf "$tmp/src.tgz" --strip-components=1 -C "$m"
grep -F '5.1.3+ (Build: 20260227)' "$m/public/version.php"
unzip -q moodle-plugin/dist/quizaccess_backupnotice_moodle40-2026122900.zip -d "$m/public/mod/quiz/accessrule"
unzip -q moodle-plugin/dist/local_backupnotice_moodle40-*.zip -d "$m/public/local"
mariadb --no-defaults --host=127.0.0.1 --user=ci --password=ci moodle \
    -e 'ALTER DATABASE moodle CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci'
php -d max_input_vars=6000 "$m/admin/cli/install.php" --non-interactive --agree-license --lang=en \
    --wwwroot=http://127.0.0.1:18080 --dataroot="$data" --dbtype=mariadb --dbhost=127.0.0.1 \
    --dbuser=ci --dbpass=ci --dbname=moodle --fullname=Test --shortname=Test \
    --adminuser=ciadmin --adminemail=ciadmin@example.org --adminpass="Ci1!$(openssl rand -hex 16)" > "$tmp/install.log" 2>&1 ||
    { tail -30 "$tmp/install.log"; exit 1; }
touch "$data/.moo-operation.lock" "$data/.quiz-start.lock"
php "$tmp/bin/lib/quiz_backup.php" env-check --moodle-root="$m" | grep -Eq '"ok": *true'
bash "$tmp/bin/setup-moodledata-acl.sh" --check-only --skip-cli-bootstrap --dataroot "$data"
backup=(bash "$tmp/bin/moodle-backup.sh" --simulate --simulate-seconds 3 --storage "$tmp/storage" --moodle-root "$m")
source "$tmp/bin/lib/site_lock.sh"
site_lock_run "$data" exclusive php "$tmp/bin/lib/quiz_backup.php" guard --moodle-root="$m" | grep -Eq '"count": *0'
busy() {
    local rc=0
    "$@" || rc=$?
    [[ $rc == 75 ]] || { echo "Expected busy, got $rc"; exit 1; }
}
# A different participant already owns the site, even when force is requested.
flock "$data/.moo-operation.lock" bash -c 'rc=0; "$@" --force || rc=$?; [[ $rc == 75 ]]' ci "${backup[@]}"
[[ ! -e $tmp/storage ]]
echo "PASS external operation prevents backup before setup"
SITE_EVENT_FD=8 "${backup[@]}" 8>"$tmp/entry" > "$tmp/backup.log" 2>&1 &
pid=$!
for i in {1..600}; do
    if [[ -f $data/climaintenance.html ]]; then break; fi
    if ! kill -0 "$pid" 2>/dev/null; then cat "$tmp/backup.log"; exit 1; fi
    sleep .05
done
[[ -f $data/climaintenance.html ]]
busy site_lock_run "$data" operation false
busy "${backup[@]}" --no-quiz-prep
[[ -f $data/climaintenance.html ]]
wait "$pid" || { cat "$tmp/backup.log"; exit 1; }
grep -q '"reason":"CALLBACK_ENTER"' "$tmp/entry"
grep -F 'Backup notice written' "$tmp/backup.log"
grep -F 'Backup finished successfully' "$tmp/backup.log"
[[ ! -e $data/backup-notice.json && ! -e $data/climaintenance.html ]]
site_lock_run "$data" exclusive true
echo "PASS Moodle simulation, competing backup and operation, cleanup and retry"
