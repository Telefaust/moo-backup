#!/usr/bin/env bash
# Optional extra components: database, code and data of a neighbor application.
# Configured with BACKUPER_EXTRA_* in moodle-backup.env; an empty value = component skipped.
# Artifacts: extrabase.sql.gz, extracode.tar.gz, extradata.tar.gz (same directory as Moodle).

EXTRA_DB_EFFECTIVE_HOST=""
EXTRA_DB_EFFECTIVE_USER=""
EXTRA_DB_EFFECTIVE_PASS=""

extra_db_enabled()   { [[ -n "${BACKUPER_EXTRA_DB}" ]]; }
extra_code_enabled() { [[ -n "${BACKUPER_EXTRA_CODE}" ]]; }
extra_data_enabled() { [[ -n "${BACKUPER_EXTRA_DATA}" ]]; }

extra_enabled() {
    extra_db_enabled || extra_code_enabled || extra_data_enabled
}

_extra_normalize_path() {
    local p="$1"
    while [[ "${p}" != "/" && "${p}" == */ ]]; do
        p="${p%/}"
    done
    printf '%s' "${p}"
}

# $1 label, $2 name of the variable holding the path (normalized in place)
_validate_extra_dir() {
    local label="$1"
    local var="$2"
    local path ref

    path="${!var}"
    [[ -n "${path}" ]] || return 0
    path="$(_extra_normalize_path "${path}")"

    if [[ "${path}" != /* || "${path}" == "/" ]]; then
        log_error "${label} must be an absolute path other than / (got: ${!var})"
        exit "${EXIT_CONFIG}"
    fi
    if [[ ! -d "${path}" ]]; then
        log_error "${label} not found: ${path}"
        exit "${EXIT_CONFIG}"
    fi
    if [[ ! -r "${path}" || ! -x "${path}" ]]; then
        log_error "${label}: no read permission on ${path}"
        exit "${EXIT_CONFIG}"
    fi

    for ref in "${MOODLE_ROOT%/}" "${MOODLE_CFG_dataroot%/}"; do
        if [[ "${path}" == "${ref}" ]]; then
            log_error "${label} duplicates a Moodle directory: ${path}"
            exit "${EXIT_CONFIG}"
        fi
        if [[ "${path}" == "${ref}"/* || "${ref}" == "${path}"/* ]]; then
            log_warn "${label} (${path}) overlaps with Moodle directory ${ref}: files will be archived twice"
        fi
    done

    printf -v "${var}" '%s' "${path}"
}

_extra_create_defaults_file() {
    local port="" socket=""
    if [[ "$EXTRA_DB_EFFECTIVE_HOST" == "$MOODLE_CFG_dbhost" ]]; then
        port="$MOODLE_CFG_dbport"
        socket="$MOODLE_CFG_dbsocket"
    fi
    EXTRA_MYSQL_DEFAULTS_FILE="$(mktemp)" || exit "$EXIT_DATABASE"
    printf '%s' "$EXTRA_DB_EFFECTIVE_PASS" |
        python3 -I -B "$LIB_DIR/db_options.py" write "$EXTRA_DB_EFFECTIVE_HOST" "$EXTRA_DB_EFFECTIVE_USER" \
            "$port" "$socket" > "$EXTRA_MYSQL_DEFAULTS_FILE" || exit "$EXIT_DATABASE"
}

_validate_extra_db() {
    extra_db_enabled || return 0

    local name_re='^[A-Za-z0-9_$-]+$'
    if [[ "$BACKUPER_EXTRA_DB" == -* || ! "$BACKUPER_EXTRA_DB" =~ ${name_re} ]]; then
        log_error "Extra database name has unsupported characters: ${BACKUPER_EXTRA_DB}"
        exit "${EXIT_CONFIG}"
    fi

    # Empty extra credentials fall back to the Moodle database account.
    EXTRA_DB_EFFECTIVE_HOST="${BACKUPER_EXTRA_DB_HOST:-${MOODLE_CFG_dbhost}}"
    EXTRA_DB_EFFECTIVE_USER="${BACKUPER_EXTRA_DB_USER:-${MOODLE_CFG_dbuser}}"
    EXTRA_DB_EFFECTIVE_PASS="${BACKUPER_EXTRA_DB_PASS:-${MOODLE_CFG_dbpass}}"

    if [[ "${BACKUPER_EXTRA_DB}" == "${MOODLE_CFG_dbname}" && "${EXTRA_DB_EFFECTIVE_HOST}" == "${MOODLE_CFG_dbhost}" ]]; then
        log_error "Extra database duplicates the Moodle database (${MOODLE_CFG_dbname})"
        exit "${EXIT_CONFIG}"
    fi

    local account="Moodle account"
    [[ -n "${BACKUPER_EXTRA_DB_USER}" ]] && account="own account"
    log_info "Extra database: ${BACKUPER_EXTRA_DB} (host ${EXTRA_DB_EFFECTIVE_HOST}, user ${EXTRA_DB_EFFECTIVE_USER}, ${account})"

    if [[ "${BACKUP_SIMULATE}" == "true" ]]; then
        return 0
    fi

    local client err
    client="$(mysql_client_binary)"
    _extra_create_defaults_file
    if ! err="$("${client}" --defaults-file="${EXTRA_MYSQL_DEFAULTS_FILE}" -N -e "SELECT 1" "${BACKUPER_EXTRA_DB}" 2>&1)"; then
        log_error "Cannot access extra database ${BACKUPER_EXTRA_DB} as ${EXTRA_DB_EFFECTIVE_USER}@${EXTRA_DB_EFFECTIVE_HOST}: ${err}"
        remove_mysql_defaults_file || true
        exit "${EXIT_DATABASE}"
    fi
    remove_mysql_defaults_file || true
}

# Validate extra settings before maintenance mode is enabled.
validate_extra_config() {
    extra_enabled || return 0
    ERROR_STEP="validate_extra_config"
    _validate_extra_dir "Extra code path" BACKUPER_EXTRA_CODE
    _validate_extra_dir "Extra data path" BACKUPER_EXTRA_DATA
    _validate_extra_db
    log_info "Extra components: db=${BACKUPER_EXTRA_DB:--} code=${BACKUPER_EXTRA_CODE:--} data=${BACKUPER_EXTRA_DATA:--}"
}

backup_extra_database() {
    extra_db_enabled || return 0
    ERROR_STEP="backup_extra_database"
    local out="${BACKUP_DIR}/extrabase.sql.gz"
    local dump_cmd client est_bytes size

    dump_cmd="$(dump_binary)"
    client="$(mysql_client_binary)"

    log_info "Dumping extra database ${BACKUPER_EXTRA_DB}..."

    _extra_create_defaults_file
    est_bytes="$(estimate_database_bytes "${client}" "${EXTRA_MYSQL_DEFAULTS_FILE}" "${BACKUPER_EXTRA_DB}")"

    if ! run_dump_gzip_progress "extrabase" "${out}" "${dump_cmd}" \
        "${EXTRA_MYSQL_DEFAULTS_FILE}" "${BACKUPER_EXTRA_DB}" "${est_bytes}"; then
        log_error "Extra database dump failed"
        remove_mysql_defaults_file || true
        exit "${EXIT_DATABASE}"
    fi
    remove_mysql_defaults_file || true

    size="$(stat -c%s "${out}" 2>/dev/null || stat -f%z "${out}" 2>/dev/null || echo 0)"
    log_info "Extra database dump complete: $(human_size "${size}")"
}

backup_extra_code() {
    extra_code_enabled || return 0
    ERROR_STEP="backup_extra_code"
    local out="${BACKUP_DIR}/extracode.tar.gz"
    local parent name
    parent="$(dirname "${BACKUPER_EXTRA_CODE}")"
    name="$(basename "${BACKUPER_EXTRA_CODE}")"

    log_info "Archiving extra code (full tree, no exclusions): ${BACKUPER_EXTRA_CODE}"
    run_tar_gzip_progress "extracode" "${out}" "${parent}" "${name}"
}

backup_extra_data() {
    extra_data_enabled || return 0
    ERROR_STEP="backup_extra_data"
    local out="${BACKUP_DIR}/extradata.tar.gz"
    local parent name
    parent="$(dirname "${BACKUPER_EXTRA_DATA}")"
    name="$(basename "${BACKUPER_EXTRA_DATA}")"

    log_info "Archiving extra data (full tree, no exclusions): ${BACKUPER_EXTRA_DATA}"
    run_tar_gzip_progress "extradata" "${out}" "${parent}" "${name}"
}

# Progress steps of enabled extra components (one per line).
extra_steps() {
    if extra_db_enabled; then echo "extrabase"; fi
    if extra_code_enabled; then echo "extracode"; fi
    if extra_data_enabled; then echo "extradata"; fi
}

# Extra artifact names for manifest "components"/"files" (one per line).
extra_files() {
    if extra_db_enabled; then echo "extrabase.sql.gz"; fi
    if extra_code_enabled; then echo "extracode.tar.gz"; fi
    if extra_data_enabled; then echo "extradata.tar.gz"; fi
}

# Lines for the manifest "components" array (before contrib-plugins.txt).
extra_components_json_lines() {
    local f
    while IFS= read -r f; do
        [[ -n "${f}" ]] && printf '    "%s",\n' "${f}"
    done < <(extra_files)
    return 0
}

# Manifest "extra" object, prefixed with a comma; empty when extra is not configured.
extra_manifest_json() {
    extra_enabled || return 0
    local files="" f
    while IFS= read -r f; do
        [[ -n "${f}" ]] || continue
        [[ -n "${files}" ]] && files+=", "
        files+="\"${f}\""
    done < <(extra_files)

    printf ',\n  "extra": {\n'
    printf '    "database": "%s",\n' "$(json_escape "${BACKUPER_EXTRA_DB}")"
    printf '    "db_host": "%s",\n' "$(json_escape "${EXTRA_DB_EFFECTIVE_HOST}")"
    printf '    "db_user": "%s",\n' "$(json_escape "${EXTRA_DB_EFFECTIVE_USER}")"
    printf '    "code_path": "%s",\n' "$(json_escape "${BACKUPER_EXTRA_CODE}")"
    printf '    "data_path": "%s",\n' "$(json_escape "${BACKUPER_EXTRA_DATA}")"
    printf '    "files": [%s]\n' "${files}"
    printf '  }'
}
