#!/usr/bin/env bash
# Invoke quiz_backup.php as the backup user (requires CLI bootstrap ACL in setup-moodledata-acl.sh).
# Used by GUI poll and manual CLI; moodle-backup.sh uses quiz.sh instead.
set -euo pipefail

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REMOTE_BIN_DIR="$(cd "${LIB_DIR}/.." && pwd)"

# shellcheck source=common.sh
source "${LIB_DIR}/common.sh"
# shellcheck source=logging.sh
source "${LIB_DIR}/logging.sh"
# shellcheck source=quiz.sh
source "${LIB_DIR}/quiz.sh"

if [[ $# -lt 2 ]]; then
    echo "Usage: run_quiz_php.sh MOODLE_ROOT command [args...]" >&2
    echo "Example: run_quiz_php.sh /var/www/moodle list" >&2
    exit 1
fi

load_env
MOODLE_ROOT="$1"
shift
validate_env

quiz_php "$@"
