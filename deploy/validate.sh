#!/usr/bin/env bash
set -uo pipefail

# ==============================================================================
# Souta Autonomous Service Robot — Post-Install Validation Script
# ==============================================================================
# Read-only validation for Phase 1 dependency management.
# Checks ROS 2, rosdep, ROS packages, Python runtime imports, PyTorch/CUDA,
# OpenCV/GStreamer, TensorRT, ONNX Runtime, Ultralytics, RTMPose, Vosk, audio
# tools, and reports manual/external provisions (9router, env files, models).

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
JETSON_ENV="${SCRIPT_DIR}/dependencies/jetson_versions.env"

SKIP_SIM=false
JETSON_MODE=false
STRICT_GPU=false

PASS_COUNT=0
WARN_COUNT=0
FAIL_COUNT=0
SKIP_COUNT=0

usage() {
    cat <<EOF
Usage: ./deploy/validate.sh [OPTIONS]

Options:
  --skip-sim     Use simulation skip keys when running rosdep check.
  --jetson       Enable Jetson-specific GPU/JetPack checks.
  --strict-gpu   Treat missing CUDA/TensorRT/GPU providers as FAIL on Jetson.
  -h, --help     Show this help message.
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --skip-sim) SKIP_SIM=true ;;
        --jetson) JETSON_MODE=true ;;
        --strict-gpu) STRICT_GPU=true ;;
        -h|--help) usage; exit 0 ;;
        *) printf '[ERROR] Unknown option: %s\n' "$1" >&2; usage; exit 1 ;;
    esac
    shift
done

record_pass() { PASS_COUNT=$((PASS_COUNT + 1)); printf '[PASS] %s\n' "$*"; }
record_warn() { WARN_COUNT=$((WARN_COUNT + 1)); printf '[WARN] %s\n' "$*"; }
record_fail() { FAIL_COUNT=$((FAIL_COUNT + 1)); printf '[FAIL] %s\n' "$*"; }
record_skip() { SKIP_COUNT=$((SKIP_COUNT + 1)); printf '[SKIP] %s\n' "$*"; }

if [[ -f "${JETSON_ENV}" ]]; then
    # shellcheck source=/dev/null
    source "${JETSON_ENV}"
else
    record_fail "Missing ${JETSON_ENV}"
    exit 1
fi

if [[ "$(uname -m)" == "aarch64" && -f /etc/nv_tegra_release ]]; then
    JETSON_MODE=true
fi

printf '=== Souta Phase 1 Validation ===\n'
printf 'Workspace: %s\n' "${WORKSPACE_DIR}"
printf 'Host: %s (%s) | Jetson mode: %s | Skip sim: %s\n\n' "$(uname -n)" "$(uname -m)" "${JETSON_MODE}" "${SKIP_SIM}"

# 1. OS / Python / Jetson platform
py_ver="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
if [[ "${py_ver}" == "${REQUIRED_PYTHON_MAJOR_MINOR}" ]]; then
    record_pass "Python ${py_ver}"
else
    record_warn "Python ${py_ver} (expected ${REQUIRED_PYTHON_MAJOR_MINOR})"
fi

if [[ "${JETSON_MODE}" == true ]]; then
    l4t_ver="$(grep -oE 'R[0-9]+' /etc/nv_tegra_release 2>/dev/null | head -n 1 || true)"
    if [[ -n "${EXPECTED_JETPACK_L4T_MAJOR}" ]]; then
        [[ "${l4t_ver}" == "${EXPECTED_JETPACK_L4T_MAJOR}"* ]] && record_pass "JetPack L4T ${l4t_ver}" || record_fail "JetPack L4T ${l4t_ver:-none} != ${EXPECTED_JETPACK_L4T_MAJOR}"
    else
        record_warn "JetPack L4T ${l4t_ver:-unknown} (EXPECTED_JETPACK_L4T_MAJOR pin is PENDING)"
    fi
fi

# 2. ROS 2 environment & package resolution
ros_setup="/opt/ros/${REQUIRED_ROS_DISTRO}/setup.bash"
ws_setup="${WORKSPACE_DIR}/install/setup.bash"
if [[ -f "${ros_setup}" ]]; then
    record_pass "ROS 2 setup found: ${ros_setup}"
    # shellcheck source=/dev/null
    set +u
    source "${ros_setup}"
    if [[ -f "${ws_setup}" ]]; then
        source "${ws_setup}"
        record_pass "Workspace overlay found: ${ws_setup}"
    else
        record_warn "Workspace overlay missing: ${ws_setup} (run colcon build first)"
    fi
    set -u

    # Check rosdep
    if command -v rosdep >/dev/null 2>&1; then
        skip_args=()
        for k in ${ROSDEP_SKIP_KEYS:-}; do
            skip_args+=(--skip-keys "${k}")
        done
        if [[ "${SKIP_SIM}" == true ]]; then
            for k in ${ROSDEP_SIM_SKIP_KEYS:-}; do
                skip_args+=(--skip-keys "${k}")
            done
        fi
        if rosdep_out="$(rosdep check --from-paths "${WORKSPACE_DIR}/src" --ignore-src "${skip_args[@]}" 2>&1)"; then
            record_pass "rosdep check passed"
        else
            record_warn "rosdep check reported missing/unverified deps: $(printf '%s' "${rosdep_out}" | tr '\n' ' ' | cut -c1-240)"
        fi
    else
        record_warn "rosdep not installed"
    fi

    # Resolve key ROS 2 packages
    for pkg in robot_ui robot_bringup robot_mission_control robot_navigation_manager robot_config_manager robot_interfaces robot_wakeword hand_wave_detection yolo_ros hoverboard_driver sllidar_ros2; do
        if ros2 pkg prefix "${pkg}" >/dev/null 2>&1; then
            record_pass "ROS package resolved: ${pkg}"
        else
            record_warn "ROS package not resolved (build workspace?): ${pkg}"
        fi
    done
else
    record_fail "ROS 2 setup not found at ${ros_setup}"
    record_skip "rosdep check and ROS 2 package resolution (ROS 2 unavailable)"
fi

# 3. Core Python runtime imports
py_report="$(python3 - "${JETSON_MODE}" "${STRICT_GPU}" <<'PY'
import sys

jetson_mode = sys.argv[1] == "true"
strict_gpu = sys.argv[2] == "true"

def check_mod(name):
    try:
        mod = __import__(name)
        ver = getattr(mod, "__version__", "ok")
        return mod, ver, None
    except Exception as e:
        return None, None, f"{type(e).__name__}: {e}"

# Core imports
for name in ["yaml", "serial", "requests", "psutil", "PyQt5"]:
    mod, ver, err = check_mod(name)
    if mod:
        print(f"PASS|python import {name} ({ver})")
    else:
        print(f"FAIL|python import {name} missing ({err})")

# numpy (<2 check)
np_mod, np_ver, np_err = check_mod("numpy")
if np_mod:
    major = int(str(np_ver).split(".")[0]) if str(np_ver)[0].isdigit() else -1
    if major >= 2:
        print(f"WARN|numpy {np_ver} >= 2 (ROS 2 Humble usually expects numpy<2)")
    else:
        print(f"PASS|numpy {np_ver} (<2)")
else:
    print(f"FAIL|numpy missing ({np_err})")

# OpenCV + GStreamer check
cv2_mod, cv2_ver, cv2_err = check_mod("cv2")
if cv2_mod:
    info = cv2_mod.getBuildInformation()
    has_gst = any("GStreamer:" in line and "YES" in line for line in info.splitlines())
    if jetson_mode and not has_gst:
        print(f"WARN|cv2 {cv2_ver} imported, GStreamer=NO (check Jetson camera pipeline)")
    else:
        print(f"PASS|cv2 {cv2_ver} (GStreamer={'YES' if has_gst else 'NO'})")
else:
    print(f"FAIL|cv2 missing ({cv2_err})")

# PyTorch + CUDA
torch_mod, torch_ver, torch_err = check_mod("torch")
if torch_mod:
    cuda_ok = bool(torch_mod.cuda.is_available())
    cuda_ver = getattr(torch_mod.version, "cuda", None)
    if jetson_mode and not cuda_ok:
        level = "FAIL" if strict_gpu else "WARN"
        print(f"{level}|torch {torch_ver} CUDA not available (cuda={cuda_ver})")
    else:
        print(f"PASS|torch {torch_ver} (cuda_available={cuda_ok}, cuda={cuda_ver})")
else:
    level = "FAIL" if (jetson_mode and strict_gpu) else "WARN"
    print(f"{level}|torch missing ({torch_err}) — provision separately on Jetson")

# TensorRT
trt_mod, trt_ver, trt_err = check_mod("tensorrt")
if trt_mod:
    print(f"PASS|tensorrt {trt_ver}")
elif jetson_mode:
    level = "FAIL" if strict_gpu else "WARN"
    print(f"{level}|tensorrt missing ({trt_err}) — provision via JetPack")
else:
    print("SKIP|tensorrt not required on non-Jetson PC")

# ONNX Runtime
ort_mod, ort_ver, ort_err = check_mod("onnxruntime")
if ort_mod:
    providers = ort_mod.get_available_providers()
    has_gpu = any(p in providers for p in ("CUDAExecutionProvider", "TensorrtExecutionProvider"))
    if jetson_mode and not has_gpu:
        print(f"WARN|onnxruntime {ort_ver} has no GPU provider: {providers}")
    else:
        print(f"PASS|onnxruntime {ort_ver} providers={providers}")
else:
    level = "FAIL" if (jetson_mode and strict_gpu) else "WARN"
    print(f"{level}|onnxruntime missing ({ort_err}) — required for RTMPose backend")

# Ultralytics, rtmlib, vosk
for name in ["ultralytics", "rtmlib", "vosk"]:
    mod, ver, err = check_mod(name)
    if mod:
        print(f"PASS|python import {name} ({ver})")
    else:
        print(f"WARN|python import {name} missing ({err})")
PY
)"

while IFS='|' read -r level msg; do
    [[ -z "${level}" ]] && continue
    case "${level}" in
        PASS) record_pass "${msg}" ;;
        WARN) record_warn "${msg}" ;;
        FAIL) record_fail "${msg}" ;;
        SKIP) record_skip "${msg}" ;;
    esac
done <<< "${py_report}"

# Tally Python checker lines properly? Re-count inside shell via temp? Simpler: check audio & manual items here.
# 4. Audio / Voice CLI tools
for bin in mpv ffplay parecord; do
    if command -v "${bin}" >/dev/null 2>&1; then
        record_pass "CLI tool available: ${bin}"
    else
        record_warn "CLI tool missing: ${bin} (install via apt.txt)"
    fi
done

# 5. External / manual provisions (never auto-installed)
for cfg in "${WORKSPACE_DIR}/config/llm.local.env" "${WORKSPACE_DIR}/config/voice.local.env"; do
    if [[ -f "${cfg}" ]]; then
        record_pass "Config file present: ${cfg}"
    else
        record_warn "Config file not present (manual provision): ${cfg}"
    fi
done

if command -v 9router >/dev/null 2>&1; then
    record_pass "9router CLI found"
elif command -v docker >/dev/null 2>&1 && docker ps -a --format '{{.Names}}' 2>/dev/null | grep -qi 9router; then
    record_pass "9router Docker container found"
else
    record_warn "9router not detected (manual provision if using Kiosk AI chat)"
fi

if [[ -d "${HOME}/vosk-models" ]]; then
    record_pass "Vosk models directory found: ${HOME}/vosk-models"
else
    record_warn "Vosk models directory missing: ${HOME}/vosk-models (run src/robot_ui/wakeupword/download_models.py)"
fi

for model_file in "${WORKSPACE_DIR}/yolo11n.engine" "${WORKSPACE_DIR}/yolo11n.pt" "${WORKSPACE_DIR}/src/HandWaveDetection_Pose/models/rtmpose-s.onnx"; do
    if [[ -f "${model_file}" ]]; then
        record_pass "Model file found: ${model_file}"
    else
        record_warn "Model file not found (manual provision): ${model_file}"
    fi
done

printf '\n=== Summary ===\n'
printf 'PASS: %d | WARN: %d | FAIL: %d | SKIP: %d\n' "${PASS_COUNT}" "${WARN_COUNT}" "${FAIL_COUNT}" "${SKIP_COUNT}"

if [[ "${FAIL_COUNT}" -gt 0 ]]; then
    exit 1
fi
exit 0
