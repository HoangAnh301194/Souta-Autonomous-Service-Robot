#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Souta Autonomous Service Robot — Workspace Setup Script
# ==============================================================================
# Idempotent setup script that checks OS/Jetson compatibility (without upgrading
# JetPack/CUDA/TensorRT/PyTorch), syncs declared git submodules safely, installs
# missing apt/ROS/pip dependencies, runs rosdep, builds the ROS 2 workspace, and
# runs post-install validation. Never launches the robot automatically.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
DEPS_DIR="${SCRIPT_DIR}/dependencies"

APT_LIST="${DEPS_DIR}/apt.txt"
ROS_LIST="${DEPS_DIR}/ros_packages.txt"
PIP_LIST_PC="${DEPS_DIR}/requirements.txt"
PIP_LIST_JETSON="${DEPS_DIR}/requirements-jetson.txt"
JETSON_ENV="${DEPS_DIR}/jetson_versions.env"
VALIDATE_SCRIPT="${SCRIPT_DIR}/validate.sh"

DRY_RUN=false
SKIP_SIM=false
SKIP_OPENCV_PIP=false
JETSON_SAFE_PIP=false
SKIP_PIP=false
NO_BUILD=false
NO_VALIDATE=false
VALIDATE_ONLY=false
STRICT_JETSON=false
IS_JETSON=false
ROS_AVAILABLE=false

# Track temporary files for guaranteed cleanup via trap
declare -a TMP_FILES=()
cleanup_tmp_files() {
    local f
    for f in "${TMP_FILES[@]:-}"; do
        if [[ -n "${f}" && -f "${f}" ]]; then
            rm -f "${f}"
        fi
    done
}
trap cleanup_tmp_files EXIT

usage() {
    cat <<EOF
Usage: ./deploy/setup.sh [OPTIONS]

Options:
  --dry-run          Print actions without installing, writing, or building anything.
  --skip-sim         Skip simulation packages across apt, rosdep, and colcon build.
  --skip-opencv-pip  Do not install opencv-python via pip (enables safe constraint guard).
  --jetson-safe-pip  Force Jetson-safe pip mode (requirements-jetson.txt + --no-deps).
  --skip-pip         Keep the provisioned Python environment unchanged.
  --no-build         Install dependencies only; skip colcon build.
  --no-validate      Skip post-install validation script.
  --validate-only    Run deploy/validate.sh only without modifying the system.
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
            --jetson-safe-pip)
                JETSON_SAFE_PIP=true
                ;;
            --skip-pip)
                SKIP_PIP=true
                ;;
            --no-build)
                NO_BUILD=true
                ;;
            --no-validate)
                NO_VALIDATE=true
                ;;
            --validate-only)
                VALIDATE_ONLY=true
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
        log_info "${label}: ${actual:-not detected} (PENDING baseline pin in jetson_versions.env)"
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
        ROS_AVAILABLE=true
        log_info "ROS 2 distro found: ${REQUIRED_ROS_DISTRO} (${ros_setup})"
    else
        ROS_AVAILABLE=false
        log_warn "ROS 2 setup not found at ${ros_setup}."
        if [[ "${DRY_RUN}" == false && "${NO_BUILD}" == false && "${VALIDATE_ONLY}" == false ]]; then
            log_error "Install ROS 2 ${REQUIRED_ROS_DISTRO} first (https://docs.ros.org/en/humble/Installation.html) or re-run with --no-build / --dry-run."
            exit 1
        fi
    fi

    if [[ "${arch}" == "aarch64" && -f /etc/nv_tegra_release ]]; then
        IS_JETSON=true
        JETSON_SAFE_PIP=true
        SKIP_OPENCV_PIP=true
        log_info "Jetson platform detected (/etc/nv_tegra_release present). Enabling Jetson-safe pip mode."

        local l4t_major
        l4t_major="$(grep -oE 'R[0-9]+' /etc/nv_tegra_release | head -n 1 || true)"
        check_version_pin "JetPack L4T" "${l4t_major}" "${EXPECTED_JETPACK_L4T_MAJOR}"

        local cuda_ver=""
        local nvcc_bin
        nvcc_bin="$(command -v nvcc || true)"
        nvcc_bin="${nvcc_bin:-/usr/local/cuda/bin/nvcc}"
        if [[ -x "${nvcc_bin}" ]]; then
            cuda_ver="$("${nvcc_bin}" --version | grep -oE 'release [0-9]+\.[0-9]+' | awk '{print $2}' || true)"
        fi
        check_version_pin "CUDA" "${cuda_ver}" "${EXPECTED_CUDA_MAJOR}"

        local trt_ver=""
        if command -v dpkg-query >/dev/null 2>&1; then
            trt_ver="$(dpkg-query -W -f='${Version}' tensorrt 2>/dev/null || dpkg-query -W -f='${Version}' libnvinfer-bin 2>/dev/null || true)"
        fi
        check_version_pin "TensorRT" "${trt_ver}" "${EXPECTED_TENSORRT_MAJOR}"
    else
        log_info "Non-Jetson host detected; skipping JetPack/CUDA/TensorRT compatibility checks."
        if [[ "${JETSON_SAFE_PIP}" == true ]]; then
            log_info "Jetson-safe pip mode explicitly enabled (--jetson-safe-pip)."
        fi
    fi
}

sync_submodules() {
    log_info "Checking git submodules..."
    if [[ ! -f "${WORKSPACE_DIR}/.gitmodules" ]]; then
        log_info "No .gitmodules found; skipping submodule sync."
        return 0
    fi

    local sub_paths
    sub_paths="$(git -C "${WORKSPACE_DIR}" config --file .gitmodules --get-regexp '^submodule\..*\.path$' 2>/dev/null | awk '{print $2}' || true)"
    if [[ -z "${sub_paths}" ]]; then
        log_info "No submodules declared in .gitmodules."
        return 0
    fi

    # Detect orphaned gitlinks (e.g., src/laser_filters without a .gitmodules mapping)
    local sub_status_err
    if ! sub_status_err="$(git -C "${WORKSPACE_DIR}" submodule status 2>&1 >/dev/null)"; then
        log_warn "Submodule status reported inconsistency (will sync only declared entries in .gitmodules): ${sub_status_err}"
    fi

    local path
    while IFS= read -r path; do
        [[ -z "${path}" ]] && continue
        if [[ "${SKIP_SIM}" == true && "${path}" == "src/ros_gz" ]]; then
            log_info "Skipping simulation submodule (--skip-sim): ${path}"
            continue
        fi
        # Skip .gitmodules entries not tracked as gitlinks in the index
        if ! git -C "${WORKSPACE_DIR}" ls-files --stage -- "${path}" | grep -q '^160000 '; then
            log_warn "Skipping submodule '${path}': declared in .gitmodules but not tracked as a gitlink in git index."
            continue
        fi
        run_cmd git -C "${WORKSPACE_DIR}" submodule sync -- "${path}"
        run_cmd git -C "${WORKSPACE_DIR}" submodule update --init --recursive -- "${path}"
    done <<< "${sub_paths}"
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

build_rosdep_skip_args() {
    local -n out_arr="$1"
    out_arr=()
    local key
    for key in ${ROSDEP_SKIP_KEYS:-}; do
        out_arr+=(--skip-keys "${key}")
    done
    if [[ "${SKIP_SIM}" == true ]]; then
        for key in ${ROSDEP_SIM_SKIP_KEYS:-}; do
            out_arr+=(--skip-keys "${key}")
        done
    fi
}

run_rosdep() {
    if [[ "${ROS_AVAILABLE}" == false && "${DRY_RUN}" == false ]]; then
        log_warn "Skipping rosdep because /opt/ros/${REQUIRED_ROS_DISTRO}/setup.bash is missing."
        return 0
    fi

    log_info "Running rosdep..."
    if ! command -v rosdep >/dev/null 2>&1; then
        log_warn "rosdep command not found; skipping rosdep step."
        return 0
    fi

    if [[ ! -f /etc/ros/rosdep/sources.list.d/20-default.list ]]; then
        run_cmd sudo rosdep init
    else
        log_info "rosdep already initialized."
    fi

    run_cmd rosdep update

    local -a skip_args=()
    build_rosdep_skip_args skip_args

    if [[ "${SKIP_SIM}" == true ]]; then
        log_info "rosdep --skip-sim enabled; skipping keys: ${ROSDEP_SIM_SKIP_KEYS:-}"
    fi

    if [[ "${DRY_RUN}" == true ]]; then
        printf '[DRY-RUN] rosdep install --from-paths %s/src --ignore-src -r -y %s\n' "${WORKSPACE_DIR}" "${skip_args[*]}"
    else
        rosdep install --from-paths "${WORKSPACE_DIR}/src" --ignore-src -r -y "${skip_args[@]}"
    fi
}

snapshot_protected_python_pkgs() {
    python3 - <<'PY'
import importlib.metadata as md
protected = [
    "numpy",
    "opencv-python",
    "opencv-contrib-python",
    "opencv-python-headless",
    "torch",
    "torchvision",
    "torchaudio",
    "tensorrt",
    "onnxruntime",
    "onnxruntime-gpu",
]
for pkg in protected:
    try:
        print(f"{pkg}=={md.version(pkg)}")
    except md.PackageNotFoundError:
        pass
PY
}

is_pip_req_satisfied() {
    local req="$1"
    python3 - "${req}" <<'PY'
import importlib.metadata as md
import re
import sys

spec = sys.argv[1].strip()
m = re.match(r'^([A-Za-z0-9_.\-]+)(.*)$', spec)
if not m:
    sys.exit(1)
name, constraint = m.group(1), m.group(2).strip()
try:
    installed = md.version(name)
except md.PackageNotFoundError:
    sys.exit(1)

if not constraint:
    sys.exit(0)
if constraint.startswith("=="):
    sys.exit(0 if installed == constraint[2:].strip() else 1)
# For inequalities (<2, >=4.4.0), use packaging if available; otherwise assume check via pip
try:
    from packaging.specifiers import SpecifierSet
    from packaging.version import Version
    sys.exit(0 if Version(installed) in SpecifierSet(constraint) else 1)
except Exception:
    sys.exit(0)
PY
}

install_pip_dependencies() {
    log_info "Checking Python dependencies (no automatic pip upgrade)..."

    local before_snapshot
    before_snapshot="$(snapshot_protected_python_pkgs)"
    if [[ -n "${before_snapshot}" ]]; then
        log_info "Protected Python packages detected:"
        while IFS= read -r line; do
            log_info "  - ${line}"
        done <<< "${before_snapshot}"
    fi

    if [[ "${JETSON_SAFE_PIP}" == true ]]; then
        log_info "Using Jetson-safe pip mode: ${PIP_LIST_JETSON} (--no-deps + protected constraints)."
        if [[ ! -f "${PIP_LIST_JETSON}" ]]; then
            log_error "Missing ${PIP_LIST_JETSON}"
            exit 1
        fi

        local -a missing_reqs=()
        while IFS= read -r req; do
            if is_pip_req_satisfied "${req}"; then
                log_info "Python requirement already satisfied: ${req}"
            else
                missing_reqs+=("${req}")
            fi
        done < <(strip_package_list "${PIP_LIST_JETSON}" false)

        if [[ ${#missing_reqs[@]} -eq 0 ]]; then
            log_info "All Jetson-safe Python requirements are already satisfied."
            return 0
        fi

        if [[ "${DRY_RUN}" == true ]]; then
            printf '[DRY-RUN] python3 -m pip install --no-deps -c <protected-constraints> %s\n' "${missing_reqs[*]}"
            printf '[DRY-RUN] (would pin protected packages in a temporary -c constraints file cleaned up on EXIT)\n'
            return 0
        fi

        local constraints_file
        constraints_file="$(mktemp)"
        TMP_FILES+=("${constraints_file}")
        printf '%s\n' "${before_snapshot}" > "${constraints_file}"

        python3 -m pip install --no-deps -c "${constraints_file}" "${missing_reqs[@]}"
    else
        local req_source="${PIP_LIST_PC}"
        local -a pc_reqs=()
        while IFS= read -r req; do
            if [[ "${SKIP_OPENCV_PIP}" == true && "${req}" == opencv-python* ]]; then
                log_info "Skipping OpenCV pip requirement (--skip-opencv-pip): ${req}"
                continue
            fi
            if is_pip_req_satisfied "${req}"; then
                log_info "Python requirement already satisfied: ${req}"
            else
                pc_reqs+=("${req}")
            fi
        done < <(strip_package_list "${req_source}" false)

        if [[ ${#pc_reqs[@]} -eq 0 ]]; then
            log_info "All PC Python requirements are already satisfied."
            return 0
        fi

        if [[ "${DRY_RUN}" == true ]]; then
            if [[ "${SKIP_OPENCV_PIP}" == true ]]; then
                printf '[DRY-RUN] python3 -m pip install --no-deps %s\n' "${pc_reqs[*]}"
                printf '[DRY-RUN] (safe mode: --skip-opencv-pip uses --no-deps + protected constraints to block transitive OpenCV)\n'
            else
                printf '[DRY-RUN] python3 -m pip install -c <protected-constraints> %s\n' "${pc_reqs[*]}"
            fi
            return 0
        fi

        local constraints_file
        constraints_file="$(mktemp)"
        TMP_FILES+=("${constraints_file}")
        printf '%s\n' "${before_snapshot}" > "${constraints_file}"

        if [[ "${SKIP_OPENCV_PIP}" == true ]]; then
            python3 -m pip install --no-deps -c "${constraints_file}" "${pc_reqs[@]}"
        else
            python3 -m pip install -c "${constraints_file}" "${pc_reqs[@]}"
        fi
    fi

    # Verify protected packages were not silently changed
    local after_snapshot
    after_snapshot="$(snapshot_protected_python_pkgs)"
    if [[ "${before_snapshot}" != "${after_snapshot}" ]]; then
        log_warn "Protected Python package set changed during pip install!"
        log_warn "Before: $(printf '%s ' ${before_snapshot})"
        log_warn "After : $(printf '%s ' ${after_snapshot})"
    else
        log_info "Protected Python packages unchanged."
    fi
}

build_workspace() {
    if [[ "${NO_BUILD}" == true ]]; then
        log_info "Skipping colcon build (--no-build enabled)."
        return 0
    fi

    local ros_setup="/opt/ros/${REQUIRED_ROS_DISTRO}/setup.bash"
    local -a colcon_args=(--symlink-install)
    if [[ "${SKIP_SIM}" == true && -n "${COLCON_SIM_SKIP_PACKAGES:-}" ]]; then
        local -a sim_skip_arr=()
        read -r -a sim_skip_arr <<< "${COLCON_SIM_SKIP_PACKAGES}"
        colcon_args+=(--packages-skip "${sim_skip_arr[@]}")
        log_info "colcon --skip-sim enabled; skipping packages: ${COLCON_SIM_SKIP_PACKAGES}"
    fi

    log_info "Building ROS 2 workspace at ${WORKSPACE_DIR}..."
    if [[ "${DRY_RUN}" == true ]]; then
        printf '[DRY-RUN] source %s && cd %s && colcon build %s\n' "${ros_setup}" "${WORKSPACE_DIR}" "${colcon_args[*]}"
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

    (cd "${WORKSPACE_DIR}" && colcon build "${colcon_args[@]}")
}

run_validation() {
    if [[ "${NO_VALIDATE}" == true ]]; then
        log_info "Skipping post-install validation (--no-validate enabled)."
        return 0
    fi

    if [[ ! -f "${VALIDATE_SCRIPT}" ]]; then
        log_warn "Validation script not found at ${VALIDATE_SCRIPT}."
        return 0
    fi

    local -a val_args=()
    if [[ "${SKIP_SIM}" == true ]]; then
        val_args+=(--skip-sim)
    fi
    if [[ "${IS_JETSON}" == true ]]; then
        val_args+=(--jetson)
    fi

    if [[ "${DRY_RUN}" == true ]]; then
        printf '[DRY-RUN] bash %s %s\n' "${VALIDATE_SCRIPT}" "${val_args[*]}"
        return 0
    fi

    log_info "Running post-install validation..."
    bash "${VALIDATE_SCRIPT}" "${val_args[@]}"
}

print_next_steps() {
    log_info "Setup finished (robot was NOT launched automatically)."
    cat <<EOF

Next steps:
  1. Source the workspace:
     source /opt/ros/${REQUIRED_ROS_DISTRO}/setup.bash
     source ${WORKSPACE_DIR}/install/setup.bash
  2. Re-run validation anytime:
     ./deploy/validate.sh$( [[ "${SKIP_SIM}" == true ]] && printf ' --skip-sim' )
  3. Provision manual/external components (if not already present):
     - config/llm.local.env & config/voice.local.env (never commit API keys)
     - 9router CLI or Docker container
     - AI models (yolo11n.engine / .pt, rtmpose-s.onnx) & ~/vosk-models
  4. Launch Kiosk UI manually when ready:
     ros2 launch robot_ui kiosk.launch.py windowed:=true hide_cursor:=false
EOF
}

main() {
    parse_args "$@"
    if [[ "${VALIDATE_ONLY}" == true ]]; then
        check_environment
        run_validation
        exit 0
    fi
    check_environment
    sync_submodules
    install_missing_apt_packages "${APT_LIST}" "apt" false
    install_missing_apt_packages "${ROS_LIST}" "ROS 2" "${SKIP_SIM}"
    run_rosdep
    if [[ "${SKIP_PIP}" == true ]]; then
        log_info "Keeping the provisioned Python environment (--skip-pip)."
    else
        install_pip_dependencies
    fi
    build_workspace
    run_validation
    print_next_steps
}

main "$@"
