#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Souta Autonomous Service Robot — Verified Rollback (Phase 2)
# ==============================================================================
# Checks out a previous known-good commit, rebuilds cleanly with colcon,
# validates, and ONLY updates LAST_GOOD_COMMIT after verification passes.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/build_artifacts.sh"
WORKSPACE_DIR="${DEPLOY_WORKSPACE_DIR:-$(cd "${SCRIPT_DIR}/.." && pwd)}"
STATE_DIR="${WORKSPACE_DIR}/.deploy"
STATE_FILE="${STATE_DIR}/state.env"
LOCK_FILE="${STATE_DIR}/deploy.lock"
LOG_DIR="${STATE_DIR}/logs"

ROS_SETUP="${DEPLOY_ROS_SETUP:-/opt/ros/humble/setup.bash}"
COLCON_BIN="${DEPLOY_COLCON_BIN:-colcon}"

DRY_RUN=false
TARGET_COMMIT=""
NO_TEST=false

LAST_GOOD_COMMIT=""
PREVIOUS_GOOD_COMMIT=""
LAST_BUILD_STATUS=""
LAST_FAILED_COMMIT=""
FAILED_PACKAGES=""

log_info()  { printf '[INFO] %s\n' "$*"; }
log_error() { printf '[ERROR] %s\n' "$*" >&2; }

usage() {
    cat <<EOF
Usage: ./deploy/rollback.sh [OPTIONS]

Options:
  --dry-run        Show rollback plan without modifying workspace or state.
  --to <commit>    Explicit commit to roll back to (default: PREVIOUS_GOOD_COMMIT,
                   or LAST_GOOD_COMMIT when last build failed).
  --no-test        Skip post-rollback colcon test check.
  -h, --help       Show this help message.
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run) DRY_RUN=true ;;
        --to)      TARGET_COMMIT="${2:-}"; shift ;;
        --no-test) NO_TEST=true ;;
        -h|--help) usage; exit 0 ;;
        *)         log_error "Unknown option: $1"; usage; exit 1 ;;
    esac
    shift
done

save_state() {
    if [[ "${DRY_RUN}" == true ]]; then
        return 0
    fi
    mkdir -p "${STATE_DIR}"
    local tmp_file
    tmp_file="$(mktemp "${STATE_DIR}/state.env.XXXXXX")"
    cat > "${tmp_file}" <<EOF
LAST_GOOD_COMMIT="${LAST_GOOD_COMMIT}"
PREVIOUS_GOOD_COMMIT="${PREVIOUS_GOOD_COMMIT}"
LAST_BUILD_STATUS="${LAST_BUILD_STATUS}"
LAST_FAILED_COMMIT="${LAST_FAILED_COMMIT}"
FAILED_PACKAGES="${FAILED_PACKAGES}"
EOF
    mv -f "${tmp_file}" "${STATE_FILE}"
}

mkdir -p "${STATE_DIR}" "${LOG_DIR}"
exec 9>"${LOCK_FILE}"
if ! flock -n 9; then
    log_error "Another deployment is currently running (lock held: ${LOCK_FILE})."
    exit 1
fi

if [[ -f "${STATE_FILE}" ]]; then
    # shellcheck source=/dev/null
    source "${STATE_FILE}"
fi

if [[ -n "$(git -C "${WORKSPACE_DIR}" status --porcelain --ignore-submodules=none)" ]]; then
    log_error "Working tree is not clean. Refusing to roll back (no automatic reset/clean)."
    exit 1
fi

if [[ -z "${TARGET_COMMIT}" ]]; then
    if [[ "${LAST_BUILD_STATUS}" != "ok" && -n "${LAST_GOOD_COMMIT}" ]]; then
        TARGET_COMMIT="${LAST_GOOD_COMMIT}"
    elif [[ -n "${PREVIOUS_GOOD_COMMIT}" ]]; then
        TARGET_COMMIT="${PREVIOUS_GOOD_COMMIT}"
    fi
fi

if [[ -z "${TARGET_COMMIT}" ]]; then
    log_error "No rollback target commit found. Specify --to <commit>."
    exit 1
fi

TARGET_COMMIT="$(git -C "${WORKSPACE_DIR}" rev-parse "${TARGET_COMMIT}")"
current_head="$(git -C "${WORKSPACE_DIR}" rev-parse HEAD)"

log_info "Current HEAD    : ${current_head:0:7}"
log_info "Rollback target : ${TARGET_COMMIT:0:7}"
log_info "Build strategy  : full colcon build --symlink-install (verified restore)"

if [[ "${DRY_RUN}" == true ]]; then
    log_info "[DRY-RUN] No changes applied."
    exit 0
fi

log_file="${LOG_DIR}/rollback-$(date +%Y%m%d-%H%M%S).log"
exec > >(tee -a "${log_file}") 2>&1
log_info "Log file: ${log_file}"

if [[ "${DEPLOY_SKIP_PROC_CHECK:-0}" != "1" ]]; then
    pattern='(robot_ui_kiosk|nav2_|amcl|controller_manager|sllidar|esp_bridge|astra_camera_node|yolo_node|hand_wave_detection)'
    if pgrep -af "${pattern}" 2>/dev/null | grep -v "rollback.sh" | grep -v "pgrep" >/dev/null; then
        log_error "Active robot process(es) detected. Stop the robot before rolling back."
        exit 1
    fi
fi

LAST_BUILD_STATUS="failed"
LAST_FAILED_COMMIT="${TARGET_COMMIT}"
FAILED_PACKAGES=""
save_state

log_info "Checking out ${TARGET_COMMIT:0:7} (detached HEAD)..."
git -C "${WORKSPACE_DIR}" checkout --detach "${TARGET_COMMIT}"

git -C "${WORKSPACE_DIR}" submodule sync --recursive
git -C "${WORKSPACE_DIR}" submodule update --init --recursive

if [[ -f "${ROS_SETUP}" ]]; then
    set +u
    # shellcheck source=/dev/null
    source "${ROS_SETUP}"
    set -u
fi

archive_build_artifacts "${WORKSPACE_DIR}" "${STATE_DIR}"
log_info "Rebuilding workspace..."
if ! (cd "${WORKSPACE_DIR}" && "${COLCON_BIN}" build --symlink-install); then
    log_error "Rollback build failed at ${TARGET_COMMIT:0:7}. State remains 'failed'."
    exit 1
fi

if [[ "${NO_TEST}" == false ]]; then
    log_info "Running post-rollback validation..."
    if ! (cd "${WORKSPACE_DIR}" && "${COLCON_BIN}" test --event-handlers console_cohesion+ --return-code-on-test-failure && "${COLCON_BIN}" test-result --all --verbose); then
        log_error "Rollback validation failed at ${TARGET_COMMIT:0:7}. State remains 'failed'."
        exit 1
    fi
fi

if [[ -n "${LAST_GOOD_COMMIT}" && "${LAST_GOOD_COMMIT}" != "${TARGET_COMMIT}" ]]; then
    PREVIOUS_GOOD_COMMIT="${LAST_GOOD_COMMIT}"
fi
LAST_GOOD_COMMIT="${TARGET_COMMIT}"
LAST_BUILD_STATUS="ok"
LAST_FAILED_COMMIT=""
FAILED_PACKAGES=""
save_state
log_info "Rollback verified and complete at ${TARGET_COMMIT:0:7}."
