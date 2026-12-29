#!/usr/bin/env bash
# Check moodledata permissions for backup and maintenance mode.

ACL_SETUP_SCRIPT="${REMOTE_BIN_DIR}/setup-moodledata-acl.sh"

check_dataroot_read_access() {
    local dataroot="$1"
    if [[ ! -r "${dataroot}" || ! -x "${dataroot}" ]]; then
        log_error "No read/traverse access to dataroot: ${dataroot}"
        _permissions_reminder "${dataroot}"
        exit "${EXIT_CONFIG}"
    fi
}

can_create_file_in_dataroot() {
    local dataroot="$1"
    local probe
    if probe=$(mktemp "$dataroot/.backup-notice.probe.XXXXXXXX"); then
        rm -f "${probe}"
        return 0
    fi
    return 1
}

check_dataroot_maintenance_write() {
    local dataroot="$1"
    if can_create_file_in_dataroot "${dataroot}"; then
        log_info "Dataroot write access OK (maintenance mode available)"
        return 0
    fi

    log_warn "Insufficient write access to dataroot for maintenance mode: ${dataroot}"
    _permissions_reminder "${dataroot}"
    return 1
}

_permissions_reminder() {
    local dataroot="$1"
    local user
    user="$(whoami)"
    case $(findmnt -n -o FSTYPE -T "$dataroot") in
        cifs|smb3) log_warn "Check SMB share permissions, mount uid/gid and modes for $user"; return 0 ;;
    esac
    log_warn "Ensure POSIX ACL is configured for the backup user"
    if [[ -f "${ACL_SETUP_SCRIPT}" ]]; then
        log_warn "Run once as root: sudo ${ACL_SETUP_SCRIPT} --user ${user} --dataroot ${dataroot}"
    else
        log_warn "Run setup-moodledata-acl.sh as root (see project README)"
    fi
    if command -v setfacl >/dev/null 2>&1; then
        :
    else
        log_warn "ACL tools not installed — install package 'acl' (apt install acl)"
    fi
}

verify_acl_tools_available() {
    case $(findmnt -n -o FSTYPE -T "$MOODLE_CFG_dataroot") in
        cifs|smb3) return 0 ;;
    esac
    if command -v setfacl >/dev/null 2>&1 && command -v getfacl >/dev/null 2>&1; then
        return 0
    fi
    log_warn "setfacl/getfacl not found — install package 'acl' to use setup-moodledata-acl.sh"
    return 1
}
