#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
workspace="${DEPLOY_WORKSPACE_DIR:-$(cd -- "$script_dir/../.." && pwd)}"
cd -- "$workspace"

fail() {
    printf 'Souta startup refused: %s\n' "$*" >&2
    exit 1
}

mkdir -p .deploy
# Keep this lock across exec. The launcher also checks its hardware lock,
# which covers a manual deploy/start.sh session.
exec 8>>.deploy/start.lock
flock -n 8 || fail "another guarded startup session is running"

exec 9>>.deploy/deploy.lock
flock -n 9 || fail "deployment lock is held (.deploy/deploy.lock)"

LAST_BUILD_STATUS=
if [[ -f .deploy/state.env ]]; then
    # shellcheck source=/dev/null
    source .deploy/state.env
fi
case "$LAST_BUILD_STATUS" in
    ''|ok) ;;
    *) fail "LAST_BUILD_STATUS=$LAST_BUILD_STATUS" ;;
esac

ros_setup="${SOUTA_ROS_SETUP:-/opt/ros/humble/setup.bash}"
[[ -f "$ros_setup" && -r "$ros_setup" ]] || fail "ROS underlay missing or unreadable: $ros_setup"
[[ -f install/setup.bash && -r install/setup.bash ]] || fail "workspace overlay missing or unreadable: install/setup.bash"

load_desktop_env() {
    local runtime_dir="/run/user/$UID"
    if [[ -z "${XDG_RUNTIME_DIR:-}" && -d "$runtime_dir" ]]; then
        export XDG_RUNTIME_DIR="$runtime_dir"
    fi
    if [[ -z "${DBUS_SESSION_BUS_ADDRESS:-}" && -S "${XDG_RUNTIME_DIR:-$runtime_dir}/bus" ]]; then
        export DBUS_SESSION_BUS_ADDRESS="unix:path=${XDG_RUNTIME_DIR:-$runtime_dir}/bus"
    fi
    if [[ -n "${DBUS_SESSION_BUS_ADDRESS:-}" ]]; then
        local session_env assignment name
        if session_env="$(systemctl --user show-environment 2>/dev/null)"; then
            while IFS= read -r assignment; do
                case "$assignment" in
                    DISPLAY=*|XAUTHORITY=*|XDG_RUNTIME_DIR=*|DBUS_SESSION_BUS_ADDRESS=*)
                        name="${assignment%%=*}"
                        if [[ -z "${!name:-}" ]]; then
                            # show-environment emits shell-escaped assignments.
                            # shellcheck source=/dev/null
                            source /dev/stdin <<< "export $assignment"
                        fi
                        ;;
                esac
            done <<< "$session_env"
        fi
    fi
}

# The system service runs as the desktop user. During boot, GDM autologin may
# publish DISPLAY and XAUTHORITY a few seconds after graphical.target starts.
wait_secs="${SOUTA_DISPLAY_WAIT_SEC:-25}"
load_desktop_env
if [[ -z "${DISPLAY:-}" && "$wait_secs" -gt 0 ]]; then
    deadline=$((SECONDS + wait_secs))
    while [[ -z "${DISPLAY:-}" ]] && ((SECONDS < deadline)); do
        sleep 1
        load_desktop_env
    done
fi
if [[ -z "${DISPLAY:-}" && -S /tmp/.X11-unix/X0 ]]; then
    export DISPLAY=:0
    if [[ -z "${XAUTHORITY:-}" && -r "/run/user/$UID/gdm/Xauthority" ]]; then
        export XAUTHORITY="/run/user/$UID/gdm/Xauthority"
    fi
fi
if [[ -z "${DISPLAY:-}" ]]; then
    printf 'Souta startup: DISPLAY is unset after waiting %ss. Starting without kiosk.\n' "$wait_secs" >&2
fi

exec 9>&-
exec ./deploy/start.sh --enable-imu "$@"
