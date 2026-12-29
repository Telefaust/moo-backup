#!/usr/bin/env bash
# Run from the repository root without Moodle or a running DB.
set -euo pipefail
export TMPDIR="$PWD"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
export TMPDIR="$tmp"
mkdir "$tmp/site"
printf '{}\n' > "$tmp/manifest.json"
cat > "$tmp/site/config.php" <<'PHP'
<?php
$CFG->dbhost = 'localhost';
$CFG->dbname = 'site';
$CFG->dbuser = 'user';
$CFG->dbpass = ' #a;\n" ';
$CFG->dboptions = ['dbport' => '3311'];
PHP

(
    source remote/lib/common.sh
    source remote/lib/config.sh
    source remote/lib/database.sh
    source remote/lib/extra.sh
    MOODLE_ROOT="$tmp/site"
    php(){ echo 'MOODLE_CFG_dataroot="$MOODLE_ROOT"'; }
    log_info(){ :; }
    load_moodle_config
    create_mysql_defaults_file
    grep -Fx 'password=" #a;\\n\" "' "$MYSQL_DEFAULTS_FILE"
    grep -Fx 'port="3311"' "$MYSQL_DEFAULTS_FILE"
    EXTRA_DB_EFFECTIVE_HOST=other
    EXTRA_DB_EFFECTIVE_USER=user
    EXTRA_DB_EFFECTIVE_PASS="$MOODLE_CFG_dbpass"
    _extra_create_defaults_file
    if grep -q '^port=' "$EXTRA_MYSQL_DEFAULTS_FILE"; then exit 1; fi
    cp "$MYSQL_DEFAULTS_FILE" "$tmp/reference"
)
(
    source restore/moodle-restore.sh
    PYTHON=python3
    WORK_DIR="$tmp"
    WEBROOT="$tmp/site"
    MOODLE_CODE=false
    MOODLE_DB=true
    WANT_EXTRA=false
    resolve_credentials
    [[ "$DB_NAME" == site && "$DB_USER" == user && "$MOO_DB_PORT" == 3311 ]]
    mysql_client(){ echo fake_client; }
    fake_client(){
        cmp "$tmp/reference" "${1#--defaults-file=}"
        [[ "$(cat)" == "SQL input" ]]
    }
    database_client "$DB_HOST" "$DB_USER" "$DB_PASS" <<<"SQL input"
)
# Resolve Extra independently through the actual shell/Python boundary.
(
    source restore/moodle-restore.sh
    PYTHON=python3
    WORK_DIR="$tmp"
    WEBROOT="$tmp/site"
    MOODLE_CODE=false
    MOODLE_DB=false
    WANT_EXTRA=true
    HAS_EXTRA_DB=true
    EXTRA_DB_HOST=127.0.0.1
    EXTRA_DB_NAME=site
    EXTRA_DB_USER=another
    EXTRA_DB_PASS=fixture
    rc=0
    (resolve_credentials) 2>"$tmp/error" || rc=$?
    [[ $rc == "$EXIT_CREDENTIALS" ]]
    grep -q 'Cannot resolve DB settings' "$tmp/error"
    EXTRA_DB_NAME=app
    EXTRA_DB_HOST=localhost
    resolve_credentials
    [[ "$EXTRA_DB_NAME" == app && "$MOO_DB_PORT" == 3311 ]]
)
echo "DB options passed"
