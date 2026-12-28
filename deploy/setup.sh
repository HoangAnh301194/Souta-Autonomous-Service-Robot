#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Souta Autonomous Service Robot — Workspace Setup Script
# ==============================================================================
# Idempotent setup script that checks OS/Jetson compatibility (without upgrading
# JetPack/CUDA/TensorRT), syncs git submodules, installs missing apt/ROS/pip
# dependencies, runs rosdep, and builds the ROS 2 workspace.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
DEPS_DIR="${SCRIPT_DIR}/dependencies"

APT_LIST="${DEPS_DIR}/apt.txt"
ROS_LIST="${DEPS_DIR}/ros_packages.txt"
PIP_LIST="${DEPS_DIR}/requirements.txt"
JETSON_ENV="${DEPS_DIR}/jetson_versions.env"

DRY_RUN=false
SKIP_SIM=false
SKIP_OPENCV_PIP=false
NO_BUILD=false
STRICT_JETSON=false

usage() {
    cat <<EOF
Usage: ./deploy/setup.sh [OPTIONS]

Options:
  --dry-run          Print actions without installing or building anything.
  --skip-sim         Skip simulation packages (rviz2, gazebo_ros, etc.).
  --skip-opencv-pip  Do not install opencv-python via pip (recommended on Jetson).
  --no-build         Install dependencies only; skip colcon build.
  --strict-jetson    Exit with error if Jetson/CUDA/TensorRT version differs from pin.
  -h, --help         Show this help message.
EOF
}

log_info() {
    printf '[INFO] %s\n' "$*"
}

log_warn() {
    printf '[WARN] %s\n' "$*" >&2
}

log_error() {
    printf '[ERROR] %s\n' "$*" >&2
}

run_cmd() {
    if [[ "${DRY_RUN}" == true ]]; then
        printf '[DRY-RUN] %s\n' "$*"
    else
        "$@"
    fi
}

parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --dry-run)
                DRY_RUN=true
                ;;
            --skip-sim)
                SKIP_SIM=true
                ;;
            --skip-opencv-pip)
                SKIP_OPENCV_PIP=true
                ;;
            --no-build)
                NO_BUILD=true
                ;;
            --strict-jetson)
                STRICT_JETSON=true
                ;;
            -h|--help)
                usage
                exit 0
                ;;
            *)
                log_error "Unknown option: $1"
                usage
                exit 1
                ;;
        esac
        shift
    done
}

strip_package_list() {
    local file="$1"
    local skip_sim_section="${2:-false}"
    local in_sim_section=false

    while IFS= read -r raw_line || [[ -n "${raw_line}" ]]; do
        local line="${raw_line%%#*}"
        line="$(printf '%s' "${line}" | xargs)"

        if [[ "${raw_line}" == *"[SIM]"* ]]; then
            in_sim_section=true
            continue
        fi
        if [[ -z "${line}" ]]; then
            continue
        fi
        if [[ "${skip_sim_section}" == true && "${in_sim_section}" == true ]]; then
            continue
        fi
        printf '%s\n' "${line}"
    done < "${file}"
}

check_version_pin() {
    local label="$1"
    local actual="$2"
    local expected="$3"

    if [[ -z "${expected}" ]]; then
        log_info "${label}: ${actual:-not detected} (no strict pin configured)"
        return 0
    fi

    if [[ "${actual}" == "${expected}"* ]]; then
        log_info "${label}: ${actual} (matches expected ${expected})"
        return 0
    fi

    if [[ "${STRICT_JETSON}" == true ]]; then
        log_error "${label} mismatch: found '${actual:-none}', expected prefix '${expected}'."
        exit 1
    else
        log_warn "${label} mismatch: found '${actual:-none}', expected prefix '${expected}'. Continuing without upgrading."
    fi
}

check_environment() {
    log_info "Checking environment compatibility..."

    if [[ ! -f "${JETSON_ENV}" ]]; then
        log_error "Missing ${JETSON_ENV}"
        exit 1
    fi
    # shellcheck source=/dev/null
    source "${JETSON_ENV}"

    local arch
    arch="$(uname -m)"
    log_info "Architecture: ${arch}"

    if command -v lsb_release >/dev/null 2>&1; then
        local ubuntu_ver
        ubuntu_ver="$(lsb_release -rs)"
        if [[ "${ubuntu_ver}" != "${REQUIRED_UBUNTU_VERSION}" ]]; then
            log_warn "Ubuntu ${ubuntu_ver} detected; target is ${REQUIRED_UBUNTU_VERSION}."
        else
            log_info "Ubuntu: ${ubuntu_ver}"
        fi
    else
        log_warn "lsb_release not found; skipping Ubuntu version check."
    fi

    local py_ver
    py_ver="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
    if [[ "${py_ver}" != "${REQUIRED_PYTHON_MAJOR_MINOR}" ]]; then
        log_warn "Python ${py_ver} detected; target is ${REQUIRED_PYTHON_MAJOR_MINOR}."
    else
        log_info "Python: ${py_ver}"
    fi

    local ros_setup="/opt/ros/${REQUIRED_ROS_DISTRO}/setup.bash"
    if [[ -f "${ros_setup}" ]]; then
        log_info "ROS 2 distro found: ${REQUIRED_ROS_DISTRO}"
    else
        log_warn "ROS 2 setup not found at ${ros_setup}. Please install ROS 2 ${REQUIRED_ROS_DISTRO} before building."
    fi

    if [[ "${arch}" == "aarch64" && -f /etc/nv_tegra_release ]]; then
        log_info "Jetson platform detected (/etc/nv_tegra_release present)."

        local l4t_major
        l4t_major="$(grep -oE 'R[0-9]+' /etc/nv_tegra_release | head -n 1 || true)"
        check_version_pin "JetPack L4T" "${l4t_major}" "${EXPECTED_JETPACK_L4T_MAJOR}"

        local cuda_ver=""
        if command -v nvcc >/dev/null 2>&1; then
            cuda_ver="$(nvcc --version | grep -oE 'release [0-9]+\.[0-9]+' | awk '{print $2}' || true)"
        fi
        check_version_pin "CUDA" "${cuda_ver}" "${EXPECTED_CUDA_MAJOR}"

        local trt_ver=""
        if command -v dpkg-query >/dev/null 2>&1; then
            trt_ver="$(dpkg-query -W -f='${Version}' tensorrt 2>/dev/null || dpkg-query -W -f='${Version}' libnvinfer-bin 2>/dev/null || true)"
        fi
        check_version_pin "TensorRT" "${trt_ver}" "${EXPECTED_TENSORRT_MAJOR}"
    else
        log_info "Non-Jetson host detected; skipping JetPack/CUDA/TensorRT compatibility checks."
    fi
}

sync_submodules() {
    log_info "Syncing git submodules..."
    run_cmd git -C "${WORKSPACE_DIR}" submodule sync --recursive
    run_cmd git -C "${WORKSPACE_DIR}" submodule update --init --recursive
}

install_missing_apt_packages() {
    local list_file="$1"
    local label="$2"
    local skip_sim="${3:-false}"
    local -a missing_pkgs=()

    log_info "Checking ${label} packages from ${list_file}..."
    while IFS= read -r pkg; do
        if ! dpkg-query -W -f='${Status}' "${pkg}" 2>/dev/null | grep -q "install ok installed"; then
            missing_pkgs+=("${pkg}")
        fi
    done < <(strip_package_list "${list_file}" "${skip_sim}")

    if [[ ${#missing_pkgs[@]} -eq 0 ]]; then
        log_info "All ${label} packages are already installed."
        return 0
    fi

    log_info "Missing ${#missing_pkgs[@]} ${label} package(s): ${missing_pkgs[*]}"
    if [[ "${DRY_RUN}" == true ]]; then
        printf '[DRY-RUN] sudo apt-get update && sudo apt-get install -y %s\n' "${missing_pkgs[*]}"
    else
        sudo apt-get update
        sudo apt-get install -y "${missing_pkgs[@]}"
    fi
}

run_rosdep() {
    log_info "Running rosdep..."
    if [[ ! -f /etc/ros/rosdep/sources.list.d/20-default.list ]]; then
        run_cmd sudo rosdep init
    else
        log_info "rosdep already initialized."
    fi

    run_cmd rosdep update

    local -a skip_args=()
    if [[ -n "${ROSDEP_SKIP_KEYS:-}" ]]; then
        skip_args=(--skip-keys "${ROSDEP_SKIP_KEYS}")
    fi

    if [[ "${DRY_RUN}" == true ]]; then
        printf '[DRY-RUN] rosdep install --from-paths %s/src --ignore-src -r -y %s\n' "${WORKSPACE_DIR}" "${skip_args[*]}"
    else
        rosdep install --from-paths "${WORKSPACE_DIR}/src" --ignore-src -r -y "${skip_args[@]}"
    fi
}

install_pip_dependencies() {
    log_info "Installing Python dependencies from ${PIP_LIST}..."

    if [[ "${SKIP_OPENCV_PIP}" == true ]]; then
        local tmp_req
        tmp_req="$(mktemp)"
        grep -vE '^[[:space:]]*opencv-python' "${PIP_LIST}" > "${tmp_req}"
        log_info "Skipping opencv-python from pip (--skip-opencv-pip enabled)."
        run_cmd python3 -m pip install --upgrade pip
        run_cmd python3 -m pip install -r "${tmp_req}"
        rm -f "${tmp_req}"
    else
        run_cmd python3 -m pip install --upgrade pip
        run_cmd python3 -m pip install -r "${PIP_LIST}"
    fi
}

build_workspace() {
    if [[ "${NO_BUILD}" == true ]]; then
        log_info "Skipping colcon build (--no-build enabled)."
        return 0
    fi

    local ros_setup="/opt/ros/${REQUIRED_ROS_DISTRO}/setup.bash"
    log_info "Building ROS 2 workspace at ${WORKSPACE_DIR}..."
    if [[ "${DRY_RUN}" == true ]]; then
        printf '[DRY-RUN] source %s && cd %s && colcon build --symlink-install\n' "${ros_setup}" "${WORKSPACE_DIR}"
        return 0
    fi

    if [[ ! -f "${ros_setup}" ]]; then
        log_error "Cannot build: ${ros_setup} not found."
        exit 1
    fi

    # shellcheck source=/dev/null
    set +u
    source "${ros_setup}"
    set -u

    (cd "${WORKSPACE_DIR}" && colcon build --symlink-install)
}

print_next_steps() {
    log_info "Setup finished."
    cat <<EOF

Next steps:
  1. Source the workspace:
     source /opt/ros/${REQUIRED_ROS_DISTRO}/setup.bash
     source ${WORKSPACE_DIR}/install/setup.bash
  2. Configure LLM / 9router (if using Kiosk AI chat):
     Copy/create ${WORKSPACE_DIR}/config/llm.local.env (never commit API keys).
  3. Launch Kiosk UI (development mode):
     ros2 launch robot_ui kiosk.launch.py windowed:=true hide_cursor:=false
EOF
}

main() {
    parse_args "$@"
    check_environment
    sync_submodules
    install_missing_apt_packages "${APT_LIST}" "apt" false
    install_missing_apt_packages "${ROS_LIST}" "ROS 2" "${SKIP_SIM}"
    run_rosdep
    install_pip_dependencies
    build_workspace
    print_next_steps
}

main "$@"
