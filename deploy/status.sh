#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Souta Autonomous Service Robot — Deployment Status (Phase 2)
# ==============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="${DEPLOY_WORKSPACE_DIR:-$(cd "${SCRIPT_DIR}/.." && pwd)}"
STATE_DIR="${WORKSPACE_DIR}/.deploy"
STATE_FILE="${STATE_DIR}/state.env"
LOCK_FILE="${STATE_DIR}/deploy.lock"

LAST_GOOD_COMMIT=""
PREVIOUS_GOOD_COMMIT=""
LAST_BUILD_STATUS=""
LAST_FAILED_COMMIT=""
FAILED_PACKAGES=""

if [[ -f "${STATE_FILE}" ]]; then
    # shellcheck source=/dev/null
    source "${STATE_FILE}"
fi

branch="$(git -C "${WORKSPACE_DIR}" branch --show-current)"
branch="${branch:-<detached>}"
head_commit="$(git -C "${WORKSPACE_DIR}" rev-parse --short HEAD 2>/dev/null || echo "<unknown>")"
remote_commit="$(git -C "${WORKSPACE_DIR}" rev-parse --short "origin/${branch}" 2>/dev/null || echo "<unavailable>")"
dirty="$(git -C "${WORKSPACE_DIR}" status --porcelain --ignore-submodules=none | wc -l)"

printf '=== Souta Deployment Status ===\n'
printf 'Workspace            : %s\n' "${WORKSPACE_DIR}"
printf 'Branch               : %s\n' "${branch}"
printf 'Source HEAD          : %s (dirty entries: %s)\n' "${head_commit}" "${dirty}"
printf 'Remote origin/%-7s: %s\n' "${branch}" "${remote_commit}"
printf 'Last good commit     : %s\n' "${LAST_GOOD_COMMIT:-<none>}"
printf 'Previous good commit : %s\n' "${PREVIOUS_GOOD_COMMIT:-<none>}"
printf 'Last build status    : %s\n' "${LAST_BUILD_STATUS:-<none>}"
if [[ -n "${LAST_FAILED_COMMIT}" ]]; then
    printf 'Last failed commit   : %s\n' "${LAST_FAILED_COMMIT}"
fi
if [[ -n "${FAILED_PACKAGES}" ]]; then
    printf 'Failed packages      : %s\n' "${FAILED_PACKAGES}"
fi

if [[ -f "${LOCK_FILE}" ]] && ! flock -n "${LOCK_FILE}" true 2>/dev/null; then
    printf 'Deployment lock      : HELD (update/rollback in progress)\n'
else
    printf 'Deployment lock      : free\n'
fi

if ! submodules="$(git -C "${WORKSPACE_DIR}" submodule status --recursive 2>/dev/null)"; then
    printf 'Submodules           : INCONSISTENT (run git submodule status)\n'
elif grep -qE '^[-+U]' <<< "${submodules}"; then
    printf 'Submodules           : NOT AT PIN (run git submodule status)\n'
else
    printf 'Submodules           : OK\n'
fi

if command -v systemctl >/dev/null 2>&1; then
    svc="souta-robot.service"
    if systemctl list-unit-files --type=service --no-legend "${svc}" 2>/dev/null | grep -q "^${svc}"; then
        svc_active="$(systemctl is-active "${svc}" 2>/dev/null)" || true
        svc_enabled="$(systemctl is-enabled "${svc}" 2>/dev/null)" || true
        svc_active="${svc_active:-inactive}"
        svc_enabled="${svc_enabled:-disabled}"
        svc_exec="$(systemctl show -p ExecStart --value "${svc}" 2>/dev/null || true)"
        svc_match="MISMATCH"
        if [[ "${svc_exec}" == *"${WORKSPACE_DIR}"* ]]; then
            svc_match="MATCH"
        fi
        printf 'Systemd service      : %s (%s / %s, workspace=%s)\n' "${svc}" "${svc_active}" "${svc_enabled}" "${svc_match}"
    fi
fi
