#!/usr/bin/env bash
# Restore Moodle from a Moo-backup directory (multi-file archive).
# Runs as the current user — no implicit sudo.

set -euo pipefail

readonly EXIT_OK=0
readonly EXIT_CONFIG=1
readonly EXIT_PERMISSIONS=2
readonly EXIT_EXTRACT=3
readonly EXIT_DATABASE=4
readonly EXIT_RESTORE=5

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

ARCHIVE_PATH=""
WEBROOT=""
DATAROOT=""
DB_HOST=""
DB_PORT=""
DB_SOCKET=""
DB_NAME=""
DB_USER=""
DB_PASS=""
DB_CREATE=false
DB_STDIN=false
EXIT_CREDENTIALS=6
REPLACE_URL=""
REPLACE_WITH=""
SSL_MODE=auto
REVERSE_MODE=auto
URL_SETTINGS=skip
SHORTEN=()
ACCESS=""
SKIP_DB=false
DRY_RUN=false
LOCK_PROBE=""
KEEP_PREVIOUS=false
APPROVAL=""
WORK_DIR=""
LOG_FILE=""

# Components: all (default) | moodle | extra
ONLY="all"
ONLY_SET=false
COMPONENTS=()
MOODLE_WARNINGS=false
MOODLE_DB=false
MOODLE_CODE=false
MOODLE_DATA=false
WANT_EXTRA=false
HAS_EXTRA_DB=false
HAS_EXTRA_CODE=false
HAS_EXTRA_DATA=false
EXTRA_DB_NAME=""
EXTRA_DB_HOST=""
EXTRA_DB_USER=""
EXTRA_DB_PASS=""
EXTRA_CODE_PATH=""
EXTRA_DATA_PATH=""

log_msg() {
    local line="[$(date '+%Y-%m-%d %H:%M:%S')] $*"
    echo "${line}"
    # must not end with a failing test: set -e would abort the script while LOG_FILE is still empty
    if [[ -n "${LOG_FILE}" ]]; then
        echo "${line}" >> "${LOG_FILE}"
    fi
}

log_info()  { log_msg "INFO: $*"; }
log_warn()  { log_msg "WARN: $*"; }
log_error() { log_msg "ERROR: $*" >&2; }

usage() {
    cat <<EOF
Usage: moodle-restore.sh --archive PATH [options]
       moodle-restore.sh --check-python | --check-rsync

Required:
  --archive PATH       Path to backup directory (manifest.json + component files)

Components:
  --components LIST    Comma-separated: database,moodlecode,moodledata,extrabase,extracode,extradata
                       Use instead of --only. --skip-db excludes both databases.
  --only WHAT          all (default: Moodle + extra if present in the backup),
                       moodle (Moodle only) or extra (neighbor application only)

Target paths (default: from manifest.json inside archive):
  --webroot PATH       Moodle code directory (dirroot)
  --dataroot PATH      Target site lock and data directory (default: live config, then manifest)
  --extra-code-path P  Extra application code directory
  --extra-data-path P  Extra application data directory

Database:
  --db-host HOST
  --db-port PORT       TCP port (exclusive with --db-socket)
  --db-socket PATH     Absolute local socket path
  --db-name NAME
  --db-user USER
  --db-pass PASS
  --db-create          Create database(s) if missing (requires privileges)
  --extra-db-name NAME Extra application database
  --extra-db-host HOST
  --extra-db-user USER
  --extra-db-pass PASS
  Omitted settings: current config.php, then archived config if absent.
  Extra uses moodle-backup.env next to this script, then Moodle credentials.

URL replacement (optional):
  --replace-url OLD    Search URL in database (default: manifest wwwroot)
  --sslproxy MODE      auto, local, archive, direct or tls
  --reverseproxy MODE  auto, on or off
  --url-settings MODE  ask, skip (report only, default), gui (SSH protocol)
  --allow-shorten      Allow Moodle --shorten for longer target URLs (may truncate data)
  --replace-with NEW   Replacement URL

Other:
  --skip-db            Restore files only, skip database import (Moodle and extra)
  --dry-run            Validate and stage archives without publishing or importing
  --lock-probe SEC     Test only: hold both locks for 1..60 seconds, then exit
                       without restoring. Requires explicit existing --dataroot.
  --keep-previous      Save previous files and selected databases before replacement
  --overwrite          Confirm replacement of non-empty directories
  -h, --help           Show this help
EOF
}

parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --archive)     ARCHIVE_PATH="$2"; shift 2 ;;
            --webroot)     WEBROOT="$2"; shift 2 ;;
            --dataroot)    DATAROOT="$2"; shift 2 ;;
            --db-port)     DB_PORT="$2"; shift 2 ;;
            --db-socket)   DB_SOCKET="$2"; shift 2 ;;
            --db-host)     DB_HOST="$2"; shift 2 ;;
            --db-name)     DB_NAME="$2"; shift 2 ;;
            --db-user)     DB_USER="$2"; shift 2 ;;
            --db-pass)     DB_PASS="$2"; shift 2 ;;
            --db-stdin) DB_STDIN=true; shift ;;
            --db-create)   DB_CREATE=true; shift ;;
            --only) ONLY_SET=true; ONLY="$2"; shift 2 ;;
            --components) COMPONENTS=("$2"); shift 2 ;;
            --extra-db-name)   EXTRA_DB_NAME="$2"; shift 2 ;;
            --extra-db-host)   EXTRA_DB_HOST="$2"; shift 2 ;;
            --extra-db-user)   EXTRA_DB_USER="$2"; shift 2 ;;
            --extra-db-pass)   EXTRA_DB_PASS="$2"; shift 2 ;;
            --extra-code-path) EXTRA_CODE_PATH="$2"; shift 2 ;;
            --extra-data-path) EXTRA_DATA_PATH="$2"; shift 2 ;;
            --replace-url) REPLACE_URL="$2"; shift 2 ;;
            --replace-with) REPLACE_WITH="$2"; shift 2 ;;
            --sslproxy) SSL_MODE="$2"; shift 2 ;;
            --reverseproxy) REVERSE_MODE="$2"; shift 2 ;;
            --url-settings) URL_SETTINGS="$2"; shift 2 ;;
            --allow-shorten) SHORTEN=(--shorten); shift ;;
            --skip-db)     SKIP_DB=true; shift ;;
            --keep-previous) KEEP_PREVIOUS=true; shift ;;
            --overwrite) APPROVAL=yes; shift ;;
            --confirm-targets) APPROVAL="$2"; shift 2 ;;
            --dry-run)     DRY_RUN=true; shift ;;
            --lock-probe) LOCK_PROBE="${2:?Missing probe duration}"; shift 2 ;;
            -h|--help)     usage; exit "${EXIT_OK}" ;;
            *) log_error "Unknown option: $1"; usage; exit "${EXIT_CONFIG}" ;;
        esac
    done

    if [[ -z "${ARCHIVE_PATH}" ]]; then
        log_error "--archive is required"
        usage
        exit "${EXIT_CONFIG}"
    fi

    case "${ONLY}" in
        all|moodle|extra) ;;
        *) log_error "--only must be all, moodle or extra (got: ${ONLY})"; exit "${EXIT_CONFIG}" ;;
    esac
}

resolve_archive() {
    if [[ ! -d "${ARCHIVE_PATH}" ]]; then
        log_error "Backup directory not found: ${ARCHIVE_PATH}"
        exit "${EXIT_CONFIG}"
    fi
    if [[ ! -f "${ARCHIVE_PATH}/manifest.json" ]]; then
        log_error "No valid backup in directory: ${ARCHIVE_PATH}"
        log_error "Expected manifest.json"
        exit "${EXIT_CONFIG}"
    fi
}

select_components() {
    local selected
    if [[ "$ONLY_SET" == true && "${#COMPONENTS[@]}" != 0 ]]; then
        log_error "Use either --only or --components"
        exit "$EXIT_CONFIG"
    fi
    selected="$("$PYTHON" -B "$SCRIPT_DIR/restore_components.py" "$WORK_DIR" "$ONLY" "$SKIP_DB" "${COMPONENTS[@]}")" || exit "$EXIT_CONFIG"
    case ",$selected," in *,database,*) MOODLE_DB=true ;; esac
    case ",$selected," in *,moodlecode,*) MOODLE_CODE=true ;; esac
    case ",$selected," in *,moodledata,*) MOODLE_DATA=true ;; esac
    case ",$selected," in *,extrabase,*) HAS_EXTRA_DB=true; WANT_EXTRA=true ;; esac
    case ",$selected," in *,extracode,*) HAS_EXTRA_CODE=true; WANT_EXTRA=true ;; esac
    case ",$selected," in *,extradata,*) HAS_EXTRA_DATA=true; WANT_EXTRA=true ;; esac
    log_info "Components to restore: $selected"
    if [[ "$MOODLE_CODE" != "$MOODLE_DB" ]]; then
        log_warn "Restoring only Moodle code or only its database may cause incompatible versions. Consider --keep-previous."
    fi
}

prepare_backup_files() {
    WORK_DIR="${ARCHIVE_PATH}"
    log_info "Using backup directory: ${WORK_DIR}"
}

manifest_get() {
    # $1: key, nested keys separated by dots (e.g. dirroot, extra.database)
    local key="$1"
    local manifest="${WORK_DIR}/manifest.json"
    local val=""

    if [[ -n "$PYTHON" ]]; then
        val="$("$PYTHON" -c '
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
for part in sys.argv[2].split("."):
    d = d.get(part, "") if isinstance(d, dict) else ""
print(d if isinstance(d, (str, int, float)) else "")
' "${manifest}" "${key}" 2>/dev/null || true)"
    fi
    if [[ -z "${val}" ]] && command -v php >/dev/null 2>&1; then
        val="$(php -r '$d = json_decode(file_get_contents($argv[1]), true);
foreach (explode(".", $argv[2]) as $p) { $d = (is_array($d) && isset($d[$p])) ? $d[$p] : ""; }
echo is_scalar($d) ? $d : "";' -- "${manifest}" "${key}" 2>/dev/null || true)"
    fi
    printf '%s' "${val}"
}

read_manifest() {
    local manifest="${WORK_DIR}/manifest.json"
    if [[ ! -f "${manifest}" ]]; then
        log_error "manifest.json not found in archive"
        exit "${EXIT_EXTRACT}"
    fi

    [[ -n "${WEBROOT}" ]] || WEBROOT="$(manifest_get dirroot)"
    DATAROOT="$("$PYTHON" -B "$SCRIPT_DIR/restore_config.py" site "$WEBROOT" "$DATAROOT" "$(manifest_get dataroot)" "$WORK_DIR")" || {
        log_error "Specify a valid target --dataroot for site coordination"
        exit "$EXIT_CONFIG"
    }
    resolve_credentials

    if [[ "$MOODLE_CODE" == true ]]; then log_info "Target webroot: $WEBROOT"; fi
    if [[ "$MOODLE_DATA" == true ]]; then log_info "Target dataroot: $DATAROOT"; fi
    if [[ "$MOODLE_DB" == true ]]; then log_info "Database: $DB_NAME@$DB_HOST"; fi

    if [[ "${WANT_EXTRA}" == "true" ]]; then
        [[ -n "${EXTRA_CODE_PATH}" ]] || EXTRA_CODE_PATH="$(manifest_get extra.code_path)"
        [[ -n "${EXTRA_DATA_PATH}" ]] || EXTRA_DATA_PATH="$(manifest_get extra.data_path)"
        if [[ "${HAS_EXTRA_CODE}" == "true" ]]; then log_info "Extra code target: ${EXTRA_CODE_PATH}"; fi
        if [[ "${HAS_EXTRA_DATA}" == "true" ]]; then log_info "Extra data target: ${EXTRA_DATA_PATH}"; fi
        if [[ "${HAS_EXTRA_DB}" == "true" ]]; then log_info "Extra database: ${EXTRA_DB_NAME}@${EXTRA_DB_HOST}"; fi
    fi
    return 0
}

mysql_client() {
    if command -v mariadb >/dev/null 2>&1; then
        echo "mariadb"
    else
        echo "mysql"
    fi
}

resolve_credentials() {
    local field need_extra=false
    local -a fields=(DB_HOST DB_NAME DB_USER DB_PASS EXTRA_DB_HOST EXTRA_DB_NAME EXTRA_DB_USER EXTRA_DB_PASS)
    if [[ "$DB_STDIN" == true ]]; then
        for field in "${fields[@]}"; do
            IFS= read -r -d '' "$field" || exit "$EXIT_CONFIG"
        done
    fi
    if [[ "$SKIP_DB" != true && "$WANT_EXTRA" == true && "$HAS_EXTRA_DB" == true ]]; then need_extra=true; fi
    if [[ "$MOODLE_CODE" != true && "$MOODLE_DB" != true && "$need_extra" != true ]]; then return 0; fi
    local -a resolved
    mapfile -d '' -t resolved < <(
        printf '%s\0%s\0%s\0%s\0%s\0%s\0%s\0%s' \
            "$DB_HOST" "$DB_NAME" "$DB_USER" "$DB_PASS" \
            "$EXTRA_DB_HOST" "$EXTRA_DB_NAME" "$EXTRA_DB_USER" "$EXTRA_DB_PASS" |
            "$PYTHON" "$SCRIPT_DIR/restore_config.py" resolve "$WORK_DIR" "$WEBROOT/config.php" \
                "$SCRIPT_DIR/moodle-backup.env" "$MOODLE_DB" "$need_extra" "$MOODLE_CODE" "$DB_PORT" "$DB_SOCKET"
    )
    if [[ ${#resolved[@]} != 10 ]]; then
        log_error "Cannot resolve DB settings. Check config files, distinct database names and dbport/dbsocket. Confirm archived sockets with --db-socket."
        exit "$EXIT_CREDENTIALS"
    fi
    export MOO_DB_HOST="${resolved[0]}" MOO_DB_PORT="${resolved[8]}" MOO_DB_SOCKET="${resolved[9]}"
    for field in "${!fields[@]}"; do
        printf -v "${fields[field]}" '%s' "${resolved[field]}"
    done
}

database_client() (
    local host="$1" user="$2" pass="$3" defaults_file
    shift 3
    local port="" socket="" helper="$SCRIPT_DIR/lib/db_options.py"
    if [[ ! -f "$helper" ]]; then helper="$SCRIPT_DIR/../remote/lib/db_options.py"; fi
    if [[ "$host" == "$MOO_DB_HOST" ]]; then
        port="$MOO_DB_PORT"
        socket="$MOO_DB_SOCKET"
    fi
    defaults_file="$(mktemp)" || exit 1
    trap 'rm -f "$defaults_file"' EXIT
    printf '%s' "$pass" | "$PYTHON" -I -B "$helper" write "$host" "$user" "$port" "$socket" > "$defaults_file" || exit 1
    "$(mysql_client)" --defaults-file="$defaults_file" --host="$host" --user="$user" "$@"
)

check_database() {
    local label="$1" name="$2" host="$3" user="$4" variable="$5"
    local -a target=("--database=$name")
    if [[ -z "$host" || -z "$user" || -z "$name" || "$name" == -* || "$name" == *'`'* ]]; then
        log_error "$label: check database host, user and name"
        exit "$EXIT_CREDENTIALS"
    fi
    if [[ "$DB_CREATE" == true ]]; then target=(); fi
    while true; do
        if [[ -n "${!variable}" ]] && database_client "$host" "$user" "${!variable}" \
            "${target[@]}" -e 'SELECT 1' </dev/null >/dev/null 2>&1; then
            log_info "$label database connection OK: $name@$host"
            return 0
        fi
        log_error "$label: cannot connect to $name@$host as $user. Check credentials and access."
        if [[ "$DB_STDIN" == true || ! -t 0 ]]; then exit "$EXIT_CREDENTIALS"; fi
        IFS= read -r -s -p "$label database password (empty to cancel): " "$variable" || exit "$EXIT_CREDENTIALS"
        echo
        [[ -n "${!variable}" ]] || exit "$EXIT_CREDENTIALS"
    done
}

check_databases() {
    if [[ "$SKIP_DB" == true ]]; then return 0; fi
    local old_pass="$DB_PASS"
    if [[ "$MOODLE_DB" == true ]]; then
        check_database Moodle "$DB_NAME" "$DB_HOST" "$DB_USER" DB_PASS
    fi
    if [[ "$WANT_EXTRA" == true && "$HAS_EXTRA_DB" == true ]]; then
        if [[ "$DB_HOST" == "$EXTRA_DB_HOST" && "$DB_USER" == "$EXTRA_DB_USER" && "$EXTRA_DB_PASS" == "$old_pass" ]]; then
            EXTRA_DB_PASS="$DB_PASS"
        fi
        check_database Extra "$EXTRA_DB_NAME" "$EXTRA_DB_HOST" "$EXTRA_DB_USER" EXTRA_DB_PASS
    fi
}

import_database() {
    local label="$1" file="$2" name="$3" host="$4" user="$5" pass="$6"
    if [[ "${DB_CREATE}" == "true" ]]; then
        log_info "Creating database ${name} if not exists..."
        database_client "$host" "$user" "$pass" -e \
            "CREATE DATABASE IF NOT EXISTS \`${name}\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;" \
            || { exit "${EXIT_DATABASE}"; }
    fi

    log_info "Importing ${label} database ${name}..."
    if ! gunzip -c "${file}" | \
        database_client "$host" "$user" "$pass" "--database=$name"; then
        log_error "${label} database import failed"
        exit "${EXIT_DATABASE}"
    fi
    log_info "${label} database imported"
}

restore_database() {
    if [[ "${SKIP_DB}" == "true" ]]; then
        log_info "Skipping database restore (--skip-db)"
        return 0
    fi

    import_database "Moodle" "${WORK_DIR}/database.sql.gz" "${DB_NAME}" "${DB_HOST}" "${DB_USER}" "${DB_PASS}"
}

restore_extra() {
    if [[ "${HAS_EXTRA_DB}" == "true" ]]; then
        if [[ "${SKIP_DB}" == "true" ]]; then
            log_info "Skipping extra database restore (--skip-db)"
            return 0
        fi
        import_database "Extra" "${WORK_DIR}/extrabase.sql.gz" "${EXTRA_DB_NAME}" \
            "${EXTRA_DB_HOST}" "${EXTRA_DB_USER}" "${EXTRA_DB_PASS}"
    fi
}

restore_files() {
    local -a paths=()
    local status=0
    if [[ "$MOODLE_CODE" == true ]]; then paths+=(moodlecode "$WEBROOT"); fi
    if [[ "$MOODLE_DATA" == true ]]; then paths+=(moodledata "$DATAROOT"); fi
    if [[ "$HAS_EXTRA_CODE" == true ]]; then paths+=(extracode "$EXTRA_CODE_PATH"); fi
    if [[ "$HAS_EXTRA_DATA" == true ]]; then paths+=(extradata "$EXTRA_DATA_PATH"); fi
    if [[ "$MOODLE_DB" == true ]]; then paths+=(database ""); fi
    if [[ "$HAS_EXTRA_DB" == true ]]; then paths+=(extrabase ""); fi
    if (( ${#paths[@]} == 0 )); then return 0; fi
    printf '%s\0%s\0%s\0%s\0%s\0%s\0%s\0%s\0%s\0%s' \
        "$DB_HOST" "$DB_NAME" "$DB_USER" "$DB_PASS" "$DATAROOT" "$REPLACE_WITH" \
        "$EXTRA_DB_HOST" "$EXTRA_DB_NAME" "$EXTRA_DB_USER" "$EXTRA_DB_PASS" |
        MOO_WEBROOT="$WEBROOT" MOO_EXTRA_CODE="$EXTRA_CODE_PATH" MOO_EXTRA_DATA="$EXTRA_DATA_PATH" \
        MOO_ACCESS="$ACCESS" MOO_SITE_ROOT="$DATAROOT" "$PYTHON" -B "$SCRIPT_DIR/restore_files.py" "$WORK_DIR" "$KEEP_PREVIOUS" "$DRY_RUN" \
            "$DB_STDIN" "$APPROVAL" "$DB_CREATE" "${paths[@]}" || status=$?
    if [[ "$status" == 8 ]]; then check_rsync restore; fi
    return "$status"
}

moodle_warning() {
    MOODLE_WARNINGS=true
    log_warn "$1"
    printf '@MOODLE_WARNING|%s\n' "$1"
}

check_restored_moodle() {
    local helper="$SCRIPT_DIR/lib/quiz_backup.php" reply status=0
    local -a target=()
    if [[ "$MOODLE_DB" == true ]]; then target=("$DB_HOST" "$DB_NAME"); fi
    if [[ -z "$WEBROOT" || ! -r "$WEBROOT/config.php" ]] ||
        ! "$PYTHON" -B "$SCRIPT_DIR/restore_config.py" check-site "$WEBROOT/config.php" "$DATAROOT" "${target[@]}" 2>/dev/null; then
        moodle_warning "Cannot confirm the target Moodle site. Check config.php, dataroot and database before purging caches and checking versions manually."
        return
    fi
    if ! command -v php >/dev/null; then
        moodle_warning "PHP CLI unavailable. Purge Moodle caches and verify core and plugin versions manually."
        return
    fi
    log_info "Purging Moodle caches..."
    if [[ ! -r "$WEBROOT/admin/cli/purge_caches.php" ]] ||
        ! php "$WEBROOT/admin/cli/purge_caches.php" </dev/null >/dev/null 2>&1; then
        moodle_warning "Moodle cache purge failed. Run admin/cli/purge_caches.php before reopening the site."
    fi
    if [[ ! -f "$helper" && "${SCRIPT_DIR##*/}" == restore ]]; then
        helper="$SCRIPT_DIR/../remote/lib/quiz_backup.php"
    fi
    reply="$(php "$helper" versions --moodle-root="$WEBROOT" </dev/null 2>/dev/null)" || status=$?
    case "$status:$reply" in
        '0:"OK"') log_info "Moodle core, plugins and allversionshash match the database." ;;
        '6:"CORE_MISMATCH"') moodle_warning "Moodle core and database versions differ. Restore matching code and database before reopening the site." ;;
        '6:"PLUGIN_MISMATCH"') moodle_warning "Plugin versions on disk and in the database differ. Check the plugin overview and restore compatible versions before reopening the site." ;;
        '6:"HASH_MISMATCH"') moodle_warning "Moodle allversionshash differs or is missing. Check core and plugins before reopening the site. Do not overwrite the hash." ;;
        *) moodle_warning "Moodle version check unavailable. Check PHP CLI, the deployed scripts, config.php and database access." ;;
    esac
}

post_restore() {
    if [[ -n "${REPLACE_URL}" && -n "${REPLACE_WITH}" ]]; then
        local replace_cli="${WEBROOT}/admin/tool/replace/cli/replace.php"
        if [[ ! -f "${replace_cli}" && -f "${WEBROOT}/public/admin/tool/replace/cli/replace.php" ]]; then
            replace_cli="${WEBROOT}/public/admin/tool/replace/cli/replace.php"
        fi
        if [[ -f "${replace_cli}" ]]; then
            log_info "Replacing URL ${REPLACE_URL} -> ${REPLACE_WITH}..."
            php "${replace_cli}" \
                --search="${REPLACE_URL}" \
                --replace="${REPLACE_WITH}" \
                "${SHORTEN[@]}" \
                --non-interactive </dev/null >/dev/null || { log_error "URL replace failed after import"; exit "$EXIT_RESTORE"; }
            php "$SCRIPT_DIR/restore_urls.php" "$WEBROOT" "$REPLACE_URL" "$REPLACE_WITH" "$URL_SETTINGS" || exit "$EXIT_RESTORE"
        else
            log_error "replace.php not found after import — run URL replacement manually"
            exit "$EXIT_RESTORE"
        fi
    fi

    if command -v chown >/dev/null 2>&1; then
        local web_user="${APACHE_RUN_USER:-www-data}"
        if chown "${web_user}:${web_user}" "${WEBROOT}/config.php" 2>/dev/null; then
            log_info "Set ownership on config.php to ${web_user}"
        else
            log_warn "Cannot chown — run as root or adjust permissions manually"
        fi
    fi
}

cleanup_workdir() {
    :
}

check_python() {
    local candidate version detected=missing
    PYTHON=""
    for candidate in python3 python3.{15..8}; do
        command -v "$candidate" >/dev/null 2>&1 || continue
        version="$("$candidate" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null)" || continue
        [[ "$version" =~ ^3\.([0-9]+)\.[0-9]+$ ]] || continue
        if (( BASH_REMATCH[1] >= 8 )); then
            PYTHON="$candidate"
            log_info "Python $version ($candidate) OK"
            return 0
        fi
        detected="$version"
    done
    dependency_hint "$1" python3 "$detected"
}

check_rsync() {
    if command -v rsync >/dev/null 2>&1 && rsync --version >/dev/null 2>&1; then
        log_info "rsync OK"
        return 0
    fi
    dependency_hint "$1" rsync missing
}

dependency_hint() {
    local mode="$1" package="$2" detected="$3" marker=PYTHON code=7 label="Python >= 3.8"
    local distro=Linux manager cmd=none access=none PRETTY_NAME="" ID="" VERSION_ID=""
    if [[ "$package" == rsync ]]; then marker=RSYNC; code=8; label=rsync; fi
    if [[ -r /etc/os-release ]]; then
        source /etc/os-release
        distro="${PRETTY_NAME:-Linux}"
    fi
    for manager in apt-get dnf yum zypper apk; do
        command -v "$manager" >/dev/null 2>&1 || continue
        case "$manager" in
            apt-get) cmd="apt-get install -y --no-remove python3" ;;
            dnf|yum)
                cmd="$manager install -y python3"
                case "$ID:${VERSION_ID%%.*}" in
                    rhel:8|rocky:8|almalinux:8|centos:8|ol:8) cmd="$manager install -y python39" ;;
                esac ;;
            zypper) cmd="zypper --non-interactive install python3" ;;
            apk) cmd="apk add python3" ;;
        esac
        if [[ "$package" == rsync ]]; then cmd="${cmd% *} rsync"; fi
        break
    done
    if (( EUID == 0 )); then access=root
    elif command -v sudo >/dev/null 2>&1; then access=sudo
    fi
    log_error "$label required on $distro (detected: $detected)"
    if [[ "$cmd" != none ]]; then
        log_error "Install as root: $cmd"
    else
        log_error "Install $label using the system package manager."
    fi
    if [[ "$mode" == probe ]]; then
        printf '@%s|%s|%s|%s|%s\n' "$marker" "$detected" "$access" "$cmd" "$distro"
    fi
    return "$code"
}

main() {
    if [[ "$#" == 1 && "$1" == --check-rsync ]]; then
        check_rsync probe
        return
    fi
    if [[ "$#" == 1 && "$1" == --check-python ]]; then
        check_python probe
        return
    fi
    parse_args "$@"
    if [[ -n $LOCK_PROBE ]]; then
        if [[ ! $LOCK_PROBE =~ ^([1-9]|[1-5][0-9]|60)$ || $DRY_RUN == true ||
              $DATAROOT != /* || ! -d $DATAROOT || -L $DATAROOT ||
              ! -f $DATAROOT/.moo-operation.lock || ! -f $DATAROOT/.quiz-start.lock ]]; then
            log_error "Lock probe requires 1..60 seconds and existing absolute dataroot with both locks"
            exit "$EXIT_CONFIG"
        fi
    fi
    check_python restore
    resolve_archive

    log_info "Moodle restore started (user: $(whoami))"
    log_info "Source: ${ARCHIVE_PATH}"

    prepare_backup_files
    select_components
    read_manifest

    if [[ ( "$MOODLE_CODE" == true && ( -z "$WEBROOT" || -z "$DATAROOT" ) ) || ( "$MOODLE_DATA" == true && -z "$DATAROOT" ) ]]; then
        log_error "webroot/dataroot not set and not found in manifest"
        exit "${EXIT_CONFIG}"
    fi
    if [[ "${WANT_EXTRA}" == "true" ]]; then
        if [[ "${HAS_EXTRA_CODE}" == "true" && -z "${EXTRA_CODE_PATH}" ]]; then
            log_error "extra code path not set and not found in manifest"
            exit "${EXIT_CONFIG}"
        fi
        if [[ "${HAS_EXTRA_DATA}" == "true" && -z "${EXTRA_DATA_PATH}" ]]; then
            log_error "extra data path not set and not found in manifest"
            exit "${EXIT_CONFIG}"
        fi
        if [[ "${HAS_EXTRA_DB}" == "true" && "${SKIP_DB}" != "true" && -z "${EXTRA_DB_NAME}" ]]; then
            log_error "extra database name not set and not found in manifest"
            exit "$EXIT_CREDENTIALS"
        fi
    fi

    case "$URL_SETTINGS" in ask|skip|gui) ;; *) exit "$EXIT_CONFIG";; esac
    if [[ -n "$REPLACE_URL" || -n "$REPLACE_WITH" || "$URL_SETTINGS" != skip ]]; then
        if [[ "$MOODLE_DB" != true || "$MOODLE_CODE" != true || "$MOODLE_DATA" != true ]]; then
            log_error "URL replacement requires all three Moodle components"
            exit "$EXIT_CONFIG"
        fi
        [[ -n "$REPLACE_URL" ]] || REPLACE_URL="$(manifest_get wwwroot)"
        if [[ ! "$REPLACE_URL" =~ ^https?://[^[:space:]@?#]+$ || -z "$REPLACE_WITH" ]]; then
            log_error "Expected an original site URL and --replace-with"
            exit "$EXIT_CONFIG"
        fi
        if [[ "$REPLACE_URL" == "$REPLACE_WITH" ]]; then
            REPLACE_URL=""
        elif (( ${#REPLACE_WITH} > ${#REPLACE_URL} && ! ${#SHORTEN[@]} )); then
            log_error "Longer URL requires --allow-shorten. Moodle may truncate values."
            if [[ "$URL_SETTINGS" == gui ]]; then echo '@SHORTEN|choose'; fi
            exit 11
        fi
        php -l "$SCRIPT_DIR/restore_urls.php" >/dev/null || exit "$EXIT_CONFIG"
    fi
    if [[ "$MOODLE_CODE" != true && ( "$SSL_MODE" != auto || "$REVERSE_MODE" != auto ) ]]; then
        log_error "Proxy settings require Moodle code"
        exit "$EXIT_CONFIG"
    fi
    if [[ "$DRY_RUN" == true ]]; then
        run_restore
        return
    fi
    local library="$SCRIPT_DIR/lib/site_lock.sh"
    if [[ ! -f "$library" && "${SCRIPT_DIR##*/}" == restore ]]; then
        library="$SCRIPT_DIR/../remote/lib/site_lock.sh"
    fi
    source "$library"
    if [[ ! -d "$DATAROOT" ]]; then
        if [[ "$MOODLE_DATA" != true ]]; then
            log_error "Missing site lock directory. Set --dataroot to the existing Moodle data directory."
            exit "$EXIT_CONFIG"
        fi
        mkdir -p -- "$DATAROOT"
    fi
    SITE_PYTHON="$PYTHON" site_lock_run "$DATAROOT" exclusive run_restore
}

run_restore() {
    if [[ -n $LOCK_PROBE ]]; then
        printf '@RESTORE_LOCKED|%s\n' "$LOCK_PROBE"
        sleep "$LOCK_PROBE"
        return
    fi
    LOG_FILE="$WORK_DIR/restore.log"
    log_info "Restore target dataroot: $DATAROOT"
    if [[ "$MOODLE_CODE" == true ]]; then
        local status=0
        ACCESS="$("$PYTHON" -B "$SCRIPT_DIR/restore_access.py" "$WORK_DIR" "$WEBROOT" "$REPLACE_WITH" "$SSL_MODE" "$REVERSE_MODE" "$MOODLE_DB")" || status=$?
        if (( status )); then
            if (( status == 10 )); then log_error "Specify --sslproxy direct or --sslproxy tls"; fi
            exit "$status"
        fi
        log_info "Target sslproxy / reverseproxy: $ACCESS"
        if [[ "$ACCESS" == *" on" && "$REVERSE_MODE" == auto && ( -n "$REPLACE_WITH" || "$SSL_MODE" == direct ) ]]; then
            log_warn "Inherited reverseproxy=true may block direct access. Use --reverseproxy off for direct connections."
            if [[ "$DB_STDIN" == true ]]; then
                echo '@REVERSE|choose'
                exit 12
            fi
        fi
    fi
    check_databases
    restore_files
    if [[ "$DRY_RUN" == true ]]; then
        log_info "[dry-run] Archives and targets checked, no files replaced or databases imported."
        exit "$EXIT_OK"
    fi
    if [[ "$MOODLE_DB" == true ]]; then restore_database; fi
    if [[ "$MOODLE_CODE" == true || "$MOODLE_DB" == true || "$MOODLE_DATA" == true ]]; then
        check_restored_moodle
    fi
    # URL replacement and ownership changes still require a full restore.
    if [[ "$MOODLE_CODE" == true && "$MOODLE_DB" == true && "$MOODLE_DATA" == true ]]; then
        post_restore
    fi
    if [[ "${WANT_EXTRA}" == "true" ]]; then
        restore_extra
        log_warn "Check the Extra application configuration and database credentials manually."
    fi

    if [[ "$MOODLE_WARNINGS" == true ]]; then
        log_warn "Restore completed with Moodle warnings. Verify the site before use."
    else
        log_info "Restore completed successfully"
    fi
    cleanup_workdir
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    trap cleanup_workdir EXIT
    main "$@"
fi
