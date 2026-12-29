#!/usr/bin/env bash
# Archive Moodle code, moodledata, manifest (no extra tarball wrapper).

backup_moodle_code() {
    ERROR_STEP="backup_moodle_code"
    local out="${BACKUP_DIR}/moodlecode.tar.gz"
    local parent name
    parent="$(dirname "${MOODLE_ROOT}")"
    name="$(basename "${MOODLE_ROOT}")"

    log_info "Archiving Moodle code (full tree, no exclusions): ${MOODLE_ROOT}"
    run_tar_gzip_progress "moodlecode" "${out}" "${parent}" "${name}"
}

backup_moodledata() {
    ERROR_STEP="backup_moodledata"
    local out="${BACKUP_DIR}/moodledata.tar.gz"
    local parent name
    parent="$(dirname "${MOODLE_CFG_dataroot}")"
    name="$(basename "${MOODLE_CFG_dataroot}")"
    # Match only root entries. Keep ordinary files with these names in subdirectories.
    local -a excludes=(--anchored --no-wildcards-match-slash
        '--exclude=*/.moo-operation.lock' '--exclude=*/.quiz-start.lock'
        '--exclude=*/backup-notice.json' '--exclude=*/.backup-notice.*'
        '--exclude=*/climaintenance.html' '--exclude=*/.moo-maintenance.*'
        --no-anchored --wildcards-match-slash)
    local ex

    if [[ "${BACKUP_FULL}" != "true" ]]; then
        while IFS= read -r ex; do
            excludes+=("${ex}")
        done < <(moodledata_excludes)
        log_info "Archiving moodledata (standard, excluding volatile dirs)..."
    else
        log_info "Archiving moodledata (full, excluding coordination files)..."
    fi

    run_tar_gzip_progress "moodledata" "${out}" "${parent}" "${name}" "${excludes[@]}"
}

simulate_backup_data() {
    ERROR_STEP="simulate_backup_data"
    local delay="${BACKUP_SIMULATE_SECONDS:-5}"
    log_warn "Simulate mode: skipping database, code and moodledata (${delay}s stand-in delay)"
    local -a steps=(database moodlecode moodledata)
    local step
    while IFS= read -r step; do
        [[ -n "${step}" ]] && steps+=("${step}")
    done < <(extra_steps)
    for step in "${steps[@]}"; do
        report_progress "${step}" 0 "Simulated"
    done
    sleep "${delay}"
    for step in "${steps[@]}"; do
        report_progress "${step}" 100 "Simulated"
    done
    log_info "Simulate delay complete (${delay}s)"
}

moodledata_excludes() {
    if [[ "${BACKUP_FULL}" == "true" ]]; then
        return 0
    fi
    echo "--exclude=cache"
    echo "--exclude=localcache"
    echo "--exclude=temp"
    echo "--exclude=sessions"
    echo "--exclude=trashdir"
}

write_manifest() {
    ERROR_STEP="write_manifest"
    local manifest="${BACKUP_DIR}/manifest.json"
    local mode="standard"
    [[ "${BACKUP_FULL}" == "true" ]] && mode="full"
    local simulated="false"
    local simulate_seconds="0"
    [[ "${BACKUP_SIMULATE}" == "true" ]] && simulated="true"
    [[ "${BACKUP_SIMULATE}" == "true" ]] && simulate_seconds="${BACKUP_SIMULATE_SECONDS:-5}"
    local php_ver
    php_ver="$(php -r 'echo PHP_VERSION;' 2>/dev/null || echo unknown)"

    cat > "${manifest}" <<EOF
{
  "moo_backup_version": "${MOOBACKUP_VERSION}",
  "timestamp": "$(date -Iseconds 2>/dev/null || date)",
  "backup_dir": "$(basename "${BACKUP_DIR}")",
  "format": "multi-file",
  "mode": "${mode}",
  "simulated": ${simulated},
  "simulate_seconds": ${simulate_seconds},
  "hostname": "$(hostname -f 2>/dev/null || hostname)",
  "php_version": "${php_ver}",
  "moodle_version": "${MOODLE_VERSION}",
  "moodle_release": "${MOODLE_RELEASE}",
  "wwwroot": "${MOODLE_CFG_wwwroot}",
  "dirroot": "${MOODLE_ROOT}",
  "dataroot": "${MOODLE_CFG_dataroot}",
  "dbhost": "${MOODLE_CFG_dbhost}",
  "dbname": "${MOODLE_CFG_dbname}",
  "dbuser": "${MOODLE_CFG_dbuser}",
  "dbtype": "${MOODLE_CFG_dbtype}",
  "dbprefix": "${MOODLE_CFG_dbprefix}",
  "components": [
    "database.sql.gz",
    "moodlecode.tar.gz",
    "moodledata.tar.gz",
$(extra_components_json_lines)    "contrib-plugins.txt",
    "manifest.json",
    "RESTORE.md"
  ]$(extra_manifest_json)
}
EOF
    log_info "Manifest written"
}

copy_restore_readme() {
    local dest="${BACKUP_DIR}/RESTORE.md"
    local src="${REMOTE_BIN_DIR}/RESTORE.md"
    local alt="${REMOTE_BIN_DIR}/../restore/RESTORE.md"
    if [[ -f "${src}" ]]; then
        cp "${src}" "${dest}"
    elif [[ -f "${alt}" ]]; then
        cp "${alt}" "${dest}"
    else
        cat > "${dest}" <<'EOF'
# Moodle backup restore

See project README.md and moodle-restore.sh on the backup host.
EOF
    fi
}

backup_total_size() {
    local total=0 f size
    for f in "$@"; do
        if [[ -f "${BACKUP_DIR}/${f}" ]]; then
            size="$(stat -c%s "${BACKUP_DIR}/${f}" 2>/dev/null || stat -f%z "${BACKUP_DIR}/${f}" 2>/dev/null || echo 0)"
            total=$(( total + size ))
        fi
    done
    echo "${total}"
}

finalize_backup() {
    ERROR_STEP="finalize_backup"

    write_contrib_plugins_list
    write_manifest
    copy_restore_readme

    local total elapsed f
    local -a archives=(database.sql.gz moodlecode.tar.gz moodledata.tar.gz)
    while IFS= read -r f; do
        archives+=("$f")
    done < <(extra_files)
    total="$(backup_total_size "${archives[@]}")"
    elapsed=$(( $(date +%s) - BACKUP_START_EPOCH ))
    log_info "Archive prepared in ${elapsed}s"
    log_info "Backup directory: ${BACKUP_DIR}"
    log_info "Total size: $(human_size "${total}")"
    local components=""
    for f in "${archives[@]}" contrib-plugins.txt manifest.json RESTORE.md; do
        components+="${f}, "
    done
    log_info "Components: ${components%, }"
}
