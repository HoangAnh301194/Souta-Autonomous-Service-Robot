#!/usr/bin/env bash
set -euo pipefail

# One-command safe deployment wrapper combining M2 (update.sh) and M3/M4 (systemd).
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="${DEPLOY_WORKSPACE_DIR:-$(cd -- "${SCRIPT_DIR}/.." && pwd)}"
SERVICE_NAME="${SOUTA_SERVICE_NAME:-souta-robot.service}"
FORCE_START=false
HEALTH_TIMEOUT=60
UPDATE_ARGS=()

while (($#)); do
    case "$1" in
        --start)
            FORCE_START=true
            ;;
        --health-timeout)
            HEALTH_TIMEOUT="${2:?--health-timeout requires seconds}"
            shift
            ;;
        --help|-h)
            printf 'Usage: %s [--start] [--health-timeout SEC] [update.sh args...]\n' "${0##*/}"
            exit 0
            ;;
        *)
            UPDATE_ARGS+=("$1")
            ;;
    esac
    shift
done

service_exists=false
was_active=false
if command -v systemctl >/dev/null 2>&1; then
    if systemctl list-unit-files --type=service --no-legend "$SERVICE_NAME" 2>/dev/null | grep -q "^${SERVICE_NAME}"; then
        service_exists=true
        if systemctl is-active --quiet "$SERVICE_NAME"; then
            was_active=true
            printf '[deploy] Stopping %s before update...\n' "$SERVICE_NAME"
            sudo systemctl stop "$SERVICE_NAME"
        fi
    fi
fi

# Verify systemd unit targets this workspace before updating.
if "$service_exists"; then
    unit_exec="$(systemctl show -p ExecStart --value "$SERVICE_NAME" 2>/dev/null || true)"
    if [[ -n "$unit_exec" && "$unit_exec" != *"$WORKSPACE_DIR"* ]]; then
        printf '[deploy] ERROR: %s does not point to %s\n' "$SERVICE_NAME" "$WORKSPACE_DIR" >&2
        printf '[deploy] ExecStart=%s\n' "$unit_exec" >&2
        exit 1
    fi
fi

printf '[deploy] Running M2 update pipeline in %s...\n' "$WORKSPACE_DIR"
bash "$SCRIPT_DIR/update.sh" "${UPDATE_ARGS[@]}"

if "$service_exists" && { "$was_active" || "$FORCE_START"; }; then
    printf '[deploy] Starting %s after successful update...\n' "$SERVICE_NAME"
    sudo systemctl start "$SERVICE_NAME"
    deadline=$((SECONDS + HEALTH_TIMEOUT))
    while ((SECONDS < deadline)); do
        if ! systemctl is-active --quiet "$SERVICE_NAME"; then
            printf '[deploy] ERROR: %s exited during startup health check.\n' "$SERVICE_NAME" >&2
            exit 1
        fi
        latest="$(find "/tmp/souta-startup-$(id -u)" -maxdepth 1 -type d -name 'session-*' -printf '%T@ %p\n' 2>/dev/null | sort -nr | head -n 1 | cut -d' ' -f2- || true)"
        if [[ -n "$latest" && -f "$latest/health.json" ]]; then
            if python3 - "$latest/health.json" <<'PY'
import json, sys
data = json.load(open(sys.argv[1]))
mods = data.get("modules", {})
required = {"lidar", "cameras", "backend"}
ready = required <= set(mods) and all(mods[m].get("state") in ("HEALTHY", "DEGRADED") for m in required)
raise SystemExit(0 if ready else 1)
PY
            then
                printf '[deploy] PASS: %s is active and core modules passed health check.\n' "$SERVICE_NAME"
                exit 0
            fi
        fi
        sleep 2
    done
    printf '[deploy] WARN: %s active, but core health check did not complete within %ss.\n' "$SERVICE_NAME" "$HEALTH_TIMEOUT" >&2
    exit 1
fi

printf '[deploy] Update completed successfully (service not started).\n'
