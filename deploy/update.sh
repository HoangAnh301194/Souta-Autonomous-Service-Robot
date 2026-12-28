#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Souta Autonomous Service Robot — Native Incremental Update (Phase 2)
# ==============================================================================
# In-place incremental deployment for a single Jetson Orin Nano workspace.
# Uses `colcon list` and `colcon build --symlink-install --packages-above`.
#
# Never runs `git reset --hard`, never deletes local config/maps/models/secrets,
# never upgrades JetPack/CUDA/TensorRT, and never kills/restarts the robot.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="${DEPLOY_WORKSPACE_DIR:-$(cd "${SCRIPT_DIR}/.." && pwd)}"
STATE_DIR="${WORKSPACE_DIR}/.deploy"
STATE_FILE="${STATE_DIR}/state.env"
LOCK_FILE="${STATE_DIR}/deploy.lock"
LOG_DIR="${STATE_DIR}/logs"

ROS_SETUP="${DEPLOY_ROS_SETUP:-/opt/ros/humble/setup.bash}"
COLCON_BIN="${DEPLOY_COLCON_BIN:-colcon}"

DRY_RUN=false
FULL_BUILD=false
SKIP_FETCH=false
NO_TEST=false
BRANCH=""
TARGET_REF=""

LAST_GOOD_COMMIT=""
PREVIOUS_GOOD_COMMIT=""
LAST_BUILD_STATUS=""
LAST_FAILED_COMMIT=""
FAILED_PACKAGES=""

BUILD_IN_PROGRESS=false
CURRENT_TARGET_COMMIT=""
CURRENT_SELECTED_PKGS=""

usage() {
    cat <<EOF
Usage: ./deploy/update.sh [OPTIONS]

Options:
  --dry-run          Show update and build plan without modifying workspace or state.
  --full-build       Force a full colcon build of all packages.
  --branch <name>    Branch to fetch/update from origin (default: current branch).
  --target <ref>     Specific commit/ref to update to (implies fast-forward check).
  --skip-fetch       Skip git fetch (use already-fetched refs).
  --no-test          Skip post-build colcon test check.
  -h, --help         Show this help message.
EOF
}

log_info()  { printf '[INFO] %s\n' "$*"; }
log_warn()  { printf '[WARN] %s\n' "$*" >&2; }
log_error() { printf '[ERROR] %s\n' "$*" >&2; }

parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --dry-run)    DRY_RUN=true ;;
            --full-build) FULL_BUILD=true ;;
            --skip-fetch) SKIP_FETCH=true ;;
            --no-test)    NO_TEST=true ;;
            --branch)     BRANCH="${2:-}"; shift ;;
            --target)     TARGET_REF="${2:-}"; shift ;;
            -h|--help)    usage; exit 0 ;;
            *)            log_error "Unknown option: $1"; usage; exit 1 ;;
        esac
        shift
    done
}

load_state() {
    LAST_GOOD_COMMIT=""
    PREVIOUS_GOOD_COMMIT=""
    LAST_BUILD_STATUS=""
    LAST_FAILED_COMMIT=""
    FAILED_PACKAGES=""
    if [[ -f "${STATE_FILE}" ]]; then
        # shellcheck source=/dev/null
        source "${STATE_FILE}"
    fi
}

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

on_interrupt() {
    if [[ "${BUILD_IN_PROGRESS}" == true && "${DRY_RUN}" == false ]]; then
        LAST_BUILD_STATUS="interrupted"
        LAST_FAILED_COMMIT="${CURRENT_TARGET_COMMIT}"
        FAILED_PACKAGES="${CURRENT_SELECTED_PKGS}"
        save_state
        log_error "Deployment interrupted mid-build. Workspace may contain partial artifacts; state marked 'interrupted'."
    fi
    exit 130
}

check_running_robot() {
    if [[ "${DEPLOY_SKIP_PROC_CHECK:-0}" == "1" ]]; then
        return 0
    fi
    local pattern='(robot_ui_kiosk|nav2_|amcl|controller_manager|sllidar|esp_bridge|astra_camera_node|yolo_node|hand_wave_detection)'
    local hits=""
    hits="$(pgrep -af "${pattern}" 2>/dev/null | grep -v "update.sh" | grep -v "pgrep" || true)"
    if [[ -n "${hits}" ]]; then
        log_error "Active robot process(es) detected. Stop the robot before deploying:"
        printf '%s\n' "${hits}" >&2
        exit 1
    fi
}

check_clean_working_tree() {
    local dirty
    dirty="$(git -C "${WORKSPACE_DIR}" status --porcelain)"
    if [[ -n "${dirty}" ]]; then
        log_error "Working tree is not clean. Refusing to update (no automatic reset/clean):"
        printf '%s\n' "${dirty}" >&2
        exit 1
    fi
}

check_submodules() {
    if ! git -C "${WORKSPACE_DIR}" submodule status >/dev/null 2>&1; then
        log_error "Git submodule inconsistency detected. Run 'git submodule status' to inspect before deploying."
        exit 1
    fi
}

is_doc_only_path() {
    local p="$1"
    # Markdown/text inside runtime data directories is NOT documentation.
    if [[ "${p}" == *"rag_docs/"* || "${p}" == config/* || "${p}" == my_map/* || \
          "${p}" == *"audio/"* || "${p}" == *"souta_robot/"* || "${p}" == *"maps/"* ]]; then
        return 1
    fi
    case "${p}" in
        *.md|*.txt|docs/*|.agent/*|.github/*|LICENSE|readme.md|README.md)
            return 0
            ;;
        *)
            return 1
            ;;
    esac
}

# Print "BUILD_MODE|REASON|PKG1 PKG2 ..."
plan_build() {
    local base_commit="$1"
    local target_commit="$2"

    if [[ "${FULL_BUILD}" == true ]]; then
        echo "full|--full-build requested|"
        return 0
    fi

    if [[ -z "${base_commit}" ]] || ! git -C "${WORKSPACE_DIR}" cat-file -e "${base_commit}^{commit}" 2>/dev/null; then
        echo "full|no valid LAST_GOOD_COMMIT recorded yet|"
        return 0
    fi

    local -a changed_files=()
    while IFS= read -r f; do
        [[ -n "${f}" ]] && changed_files+=("${f}")
    done < <(git -C "${WORKSPACE_DIR}" diff --name-only "${base_commit}" "${target_commit}")

    # Case: C reverted B so diff(A, C) is empty, BUT previous build failed/interrupted.
    if [[ ${#changed_files[@]} -eq 0 ]]; then
        if [[ "${LAST_BUILD_STATUS}" != "ok" && -n "${LAST_BUILD_STATUS}" ]]; then
            if [[ -n "${FAILED_PACKAGES}" ]]; then
                echo "selective|previous build ${LAST_BUILD_STATUS}; rebuilding previously failed packages to clear partial artifacts|${FAILED_PACKAGES}"
            else
                echo "full|previous build ${LAST_BUILD_STATUS} with empty diff; forcing full rebuild|"
            fi
            return 0
        fi
        echo "skip|no changes between ${base_commit:0:7} and ${target_commit:0:7}|"
        return 0
    fi

    # Build map of pkg_path -> pkg_name from `colcon list`
    local colcon_table=""
    if ! colcon_table="$("${COLCON_BIN}" list --base-paths "${WORKSPACE_DIR}/src" 2>/dev/null)"; then
        echo "full|colcon list failed; falling back to full build|"
        return 0
    fi

    local -a pkg_paths=()
    local -a pkg_names=()
    while IFS=$'\t' read -r pname ppath _ptype; do
        [[ -z "${pname}" || -z "${ppath}" ]] && continue
        # Normalize relative to WORKSPACE_DIR
        ppath="${ppath#"${WORKSPACE_DIR}/"}"
        ppath="${ppath#./}"
        ppath="${ppath%/}"
        pkg_names+=("${pname}")
        pkg_paths+=("${ppath}")
    done <<< "${colcon_table}"

    local needs_full=false
    local full_reason=""
    local has_runtime_change=false
    local -a affected_pkgs=()

    local -a deleted_or_renamed=()
    while IFS= read -r drf; do
        [[ -n "${drf}" ]] && deleted_or_renamed+=("${drf}")
    done < <(git -C "${WORKSPACE_DIR}" diff --name-only --diff-filter=DR "${base_commit}" "${target_commit}")

    local f
    for f in "${deleted_or_renamed[@]:-}"; do
        if [[ "${f}" == src/* ]]; then
            echo "full|deleted/renamed path under src/ (${f})|"
            return 0
        fi
    done

    for f in "${changed_files[@]}"; do
        if [[ "${f}" == deploy/dependencies/* || "${f}" == ".gitmodules" ]]; then
            needs_full=true
            full_reason="dependency or submodule definition changed (${f})"
            break
        fi

        if is_doc_only_path "${f}"; then
            continue
        fi

        # Non-src runtime/script changes that don't require rebuilding ROS packages
        if [[ "${f}" == deploy/* || "${f}" == "kill_all.sh" || "${f}" == ".gitignore" ]]; then
            continue
        fi

        has_runtime_change=true

        if [[ "${f}" == src/* ]]; then
            # Find the longest matching package path prefix (handles nested packages).
            local best_len=-1
            local best_pkg=""
            local i
            for i in "${!pkg_paths[@]}"; do
                local pp="${pkg_paths[$i]}"
                if [[ "${f}" == "${pp}/"* || "${f}" == "${pp}" ]]; then
                    if [[ ${#pp} -gt ${best_len} ]]; then
                        best_len=${#pp}
                        best_pkg="${pkg_names[$i]}"
                    fi
                fi
            done

            if [[ -z "${best_pkg}" ]]; then
                needs_full=true
                full_reason="file under src/ does not map to any package in colcon list (${f})"
                break
            fi

            local already=false
            local existing
            for existing in "${affected_pkgs[@]:-}"; do
                if [[ "${existing}" == "${best_pkg}" ]]; then
                    already=true
                    break
                fi
            done
            if [[ "${already}" == false ]]; then
                affected_pkgs+=("${best_pkg}")
            fi
        fi
    done

    if [[ "${needs_full}" == true ]]; then
        echo "full|${full_reason}|"
        return 0
    fi

    if [[ "${has_runtime_change}" == false || ${#affected_pkgs[@]} -eq 0 ]]; then
        if [[ "${LAST_BUILD_STATUS}" != "ok" && -n "${LAST_BUILD_STATUS}" ]]; then
            if [[ -n "${FAILED_PACKAGES}" ]]; then
                echo "selective|previous build ${LAST_BUILD_STATUS}; rebuilding previously failed packages|${FAILED_PACKAGES}"
            else
                echo "full|previous build ${LAST_BUILD_STATUS}; forcing full rebuild|"
            fi
            return 0
        fi
        echo "skip|documentation/non-runtime changes only|"
        return 0
    fi

    # If previous build failed/interrupted, union FAILED_PACKAGES so nothing is missed.
    if [[ "${LAST_BUILD_STATUS}" != "ok" && -n "${FAILED_PACKAGES}" ]]; then
        local fp
        for fp in ${FAILED_PACKAGES}; do
            local found=false
            local existing
            for existing in "${affected_pkgs[@]}"; do
                if [[ "${existing}" == "${fp}" ]]; then
                    found=true
                    break
                fi
            done
            [[ "${found}" == false ]] && affected_pkgs+=("${fp}")
        done
    fi

    echo "selective|changed packages (${#affected_pkgs[@]}): ${affected_pkgs[*]}|${affected_pkgs[*]}"
}

source_ros_if_available() {
    if [[ -f "${ROS_SETUP}" ]]; then
        set +u
        # shellcheck source=/dev/null
        source "${ROS_SETUP}"
        set -u
    fi
}

execute_build() {
    local mode="$1"
    local pkgs="$2"
    local -a cmd=("${COLCON_BIN}" build --symlink-install)

    if [[ "${mode}" == "selective" && -n "${pkgs}" ]]; then
        # shellcheck disable=SC2206
        local -a pkg_arr=(${pkgs})
        cmd+=(--packages-above "${pkg_arr[@]}")
    fi

    log_info "Running: ${cmd[*]}"
    source_ros_if_available
    (cd "${WORKSPACE_DIR}" && "${cmd[@]}")
}

execute_tests() {
    local mode="$1"
    local pkgs="$2"
    if [[ "${NO_TEST}" == true ]]; then
        log_info "Skipping colcon test (--no-test)."
        return 0
    fi
    local -a cmd=("${COLCON_BIN}" test --event-handlers console_cohesion+)
    if [[ "${mode}" == "selective" && -n "${pkgs}" ]]; then
        # shellcheck disable=SC2206
        local -a pkg_arr=(${pkgs})
        cmd+=(--packages-select "${pkg_arr[@]}")
    fi
    log_info "Running validation: ${cmd[*]}"
    source_ros_if_available
    (cd "${WORKSPACE_DIR}" && "${cmd[@]}")
    (cd "${WORKSPACE_DIR}" && "${COLCON_BIN}" test-result --all --verbose)
}

main() {
    parse_args "$@"
    mkdir -p "${STATE_DIR}" "${LOG_DIR}"

    # Acquire exclusive deployment lock (fail fast if another deployment is active).
    exec 9>"${LOCK_FILE}"
    if ! flock -n 9; then
        log_error "Another deployment is currently running (lock held: ${LOCK_FILE})."
        exit 1
    fi

    if [[ "${DRY_RUN}" == false ]]; then
        local log_file
        log_file="${LOG_DIR}/update-$(date +%Y%m%d-%H%M%S).log"
        exec > >(tee -a "${log_file}") 2>&1
        log_info "Log file: ${log_file}"
    fi

    trap on_interrupt INT TERM

    load_state
    check_clean_working_tree
    check_running_robot
    check_submodules

    if [[ -z "${BRANCH}" ]]; then
        BRANCH="$(git -C "${WORKSPACE_DIR}" branch --show-current)"
    fi
    if [[ -z "${BRANCH}" ]]; then
        log_error "Detached HEAD detected. Specify --branch <name> or checkout a branch."
        exit 1
    fi

    local head_commit
    head_commit="$(git -C "${WORKSPACE_DIR}" rev-parse HEAD)"

    if [[ "${SKIP_FETCH}" == false && -z "${TARGET_REF}" ]]; then
        log_info "Fetching origin/${BRANCH}..."
        if ! git -C "${WORKSPACE_DIR}" fetch origin "${BRANCH}"; then
            log_error "git fetch failed (network error or remote unavailable). Workspace untouched."
            exit 1
        fi
    fi

    local target_commit
    if [[ -n "${TARGET_REF}" ]]; then
        target_commit="$(git -C "${WORKSPACE_DIR}" rev-parse "${TARGET_REF}")"
    elif git -C "${WORKSPACE_DIR}" rev-parse --verify "origin/${BRANCH}" >/dev/null 2>&1; then
        target_commit="$(git -C "${WORKSPACE_DIR}" rev-parse "origin/${BRANCH}")"
    else
        target_commit="${head_commit}"
    fi

    log_info "Branch: ${BRANCH}"
    log_info "Current HEAD:     ${head_commit:0:7}"
    log_info "Target commit:    ${target_commit:0:7}"
    log_info "Last good commit: ${LAST_GOOD_COMMIT:+${LAST_GOOD_COMMIT:0:7}}${LAST_GOOD_COMMIT:-<none>}"
    log_info "Last build status: ${LAST_BUILD_STATUS:-<none>}"

    local plan_output
    plan_output="$(plan_build "${LAST_GOOD_COMMIT}" "${target_commit}")"
    local mode reason pkgs
    IFS='|' read -r mode reason pkgs <<< "${plan_output}"

    log_info "Build plan: mode=${mode} | reason=${reason}"
    if [[ -n "${pkgs}" ]]; then
        log_info "Selected packages (with --packages-above downstream): ${pkgs}"
    fi

    if [[ "${DRY_RUN}" == true ]]; then
        log_info "[DRY-RUN] No changes applied to git, build artifacts, or state."
        exit 0
    fi

    # Update source only via fast-forward (never reset --hard).
    if [[ "${head_commit}" != "${target_commit}" ]]; then
        log_info "Fast-forwarding source to ${target_commit:0:7}..."
        if ! git -C "${WORKSPACE_DIR}" merge --ff-only "${target_commit}"; then
            log_error "Cannot fast-forward ${head_commit:0:7} -> ${target_commit:0:7}. Resolve divergence manually."
            exit 1
        fi
    fi

    if [[ "${mode}" == "skip" ]]; then
        PREVIOUS_GOOD_COMMIT="${LAST_GOOD_COMMIT}"
        LAST_GOOD_COMMIT="${target_commit}"
        LAST_BUILD_STATUS="ok"
        LAST_FAILED_COMMIT=""
        FAILED_PACKAGES=""
        save_state
        log_info "Skipped build (${reason}). State updated to ${target_commit:0:7}."
        exit 0
    fi

    # Record failed/in-progress state BEFORE building so interruptions never look 'ok'.
    BUILD_IN_PROGRESS=true
    CURRENT_TARGET_COMMIT="${target_commit}"
    CURRENT_SELECTED_PKGS="${pkgs}"
    LAST_BUILD_STATUS="failed"
    LAST_FAILED_COMMIT="${target_commit}"
    FAILED_PACKAGES="${pkgs}"
    save_state

    log_info "Syncing git submodules..."
    git -C "${WORKSPACE_DIR}" submodule sync --recursive
    git -C "${WORKSPACE_DIR}" submodule update --init --recursive

    if ! execute_build "${mode}" "${pkgs}"; then
        BUILD_IN_PROGRESS=false
        log_error "Build failed at ${target_commit:0:7}. Workspace is marked 'failed' (may contain partial artifacts)."
        log_error "Do NOT assume the previous version is still usable. Run ./deploy/rollback.sh or fix and re-run ./deploy/update.sh."
        exit 1
    fi

    if ! execute_tests "${mode}" "${pkgs}"; then
        BUILD_IN_PROGRESS=false
        log_error "Validation/test failed at ${target_commit:0:7}. Workspace is marked 'failed'."
        exit 1
    fi

    BUILD_IN_PROGRESS=false
    if [[ -n "${LAST_GOOD_COMMIT}" && "${LAST_GOOD_COMMIT}" != "${target_commit}" ]]; then
        PREVIOUS_GOOD_COMMIT="${LAST_GOOD_COMMIT}"
    fi
    LAST_GOOD_COMMIT="${target_commit}"
    LAST_BUILD_STATUS="ok"
    LAST_FAILED_COMMIT=""
    FAILED_PACKAGES=""
    save_state
    log_info "Deployment succeeded! Active/good commit is now ${target_commit:0:7}."
}

main "$@"
