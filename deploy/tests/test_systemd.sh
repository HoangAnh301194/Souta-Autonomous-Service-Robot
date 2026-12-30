#!/usr/bin/env bash
set -euo pipefail

deploy_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
for script in "$deploy_dir"/systemd/*.sh "${BASH_SOURCE[0]}"; do
    bash -n "$script"
done
printf 'PASS Bash syntax\n'

tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
# shellcheck disable=SC2016
workspace="$tmp/"'workspace %n $value & "quote" \ path'
output_dir="$tmp/rendered units"
mkdir -p "$workspace"/{deploy/systemd,install,.deploy} "$tmp/bin"
cp -p -- "$deploy_dir"/systemd/* "$workspace/deploy/systemd/"
unset DEPLOY_WORKSPACE_DIR DISPLAY XAUTHORITY
export SOUTA_ROS_SETUP="$tmp/underlay/setup.bash"
export XDG_RUNTIME_DIR="$tmp/runtime"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
export PATH="$tmp/bin:$PATH"
export START_LOG="$tmp/start.log" SYSTEMCTL_LOG="$tmp/systemctl.log"
mkdir -p "${SOUTA_ROS_SETUP%/*}"
touch "$SOUTA_ROS_SETUP" "$workspace/install/setup.bash"

cat > "$workspace/deploy/start.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$PWD" "$@" "$DISPLAY" "$XAUTHORITY" "$XDG_RUNTIME_DIR" \
    "$DBUS_SESSION_BUS_ADDRESS" > "$START_LOG"
# The start lock survives exec and the deployment lock is free again.
if flock -n .deploy/start.lock true; then
    exit 1
fi
flock -n .deploy/deploy.lock true
EOF
cat > "$tmp/bin/systemctl" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >> "$SYSTEMCTL_LOG"
[[ "$*" == '--user show-environment' ]]
printf 'DISPLAY=:1\n'
printf "XAUTHORITY=\$'/run/user/1000/GDM authority'\n"
EOF
chmod +x "$workspace/deploy/start.sh" "$tmp/bin/systemctl"
guard="$workspace/deploy/systemd/start-guarded.sh"

expect_block() {
    local message="$1" result
    if result="$("$guard" 2>&1)" || [[ "$result" != *"$message"* ]] || [[ -e "$START_LOG" ]]; then
        printf 'FAIL expected refusal containing %s, got %s\n' "$message" "$result" >&2
        exit 1
    fi
    printf 'PASS guard blocks on %s\n' "$message"
}

(
    flock -x 7
    expect_block 'deployment lock is held'
) 7>>"$workspace/.deploy/deploy.lock"
(
    flock -x 7
    expect_block 'another guarded startup session'
) 7>>"$workspace/.deploy/start.lock"

for status in failed in_progress interrupted; do
    printf 'LAST_BUILD_STATUS=%s\n' "$status" > "$workspace/.deploy/state.env"
    expect_block "LAST_BUILD_STATUS=$status"
done
printf 'LAST_BUILD_STATUS=ok\n' > "$workspace/.deploy/state.env"
rm -- "$workspace/install/setup.bash"
expect_block 'workspace overlay missing'
touch "$workspace/install/setup.bash"
rm -- "$SOUTA_ROS_SETUP"
expect_block 'ROS underlay missing'
touch "$SOUTA_ROS_SETUP"

"$guard"
printf '%s\n' "$workspace" --enable-imu ':1' '/run/user/1000/GDM authority' \
    "$XDG_RUNTIME_DIR" "$DBUS_SESSION_BUS_ADDRESS" | diff - "$START_LOG"
printf 'PASS start.sh pass-through, lock lifetime and desktop environment\n'

: > "$SYSTEMCTL_LOG"
service_user="$(id -un)"
"$workspace/deploy/systemd/install_service.sh" --user "$service_user" --output-dir "$output_dir"
unit="$output_dir/souta-robot.service"
# shellcheck disable=SC2016
escaped_guard="$tmp/"'workspace %%n $value & \"quote\" \\ path/deploy/systemd/start-guarded.sh'
grep -Fxq "User=$service_user" "$unit"
grep -Fxq "ExecStart=:/bin/bash \"$escaped_guard\"" "$unit"
[[ ! -s "$SYSTEMCTL_LOG" ]]
printf 'PASS dry install renders user and escaped workspace without systemctl\n'

if command -v systemd-analyze >/dev/null; then
    if ! systemd-analyze verify "$unit" > "$tmp/verify.log" 2>&1; then
        cat "$tmp/verify.log" >&2
        exit 1
    fi
    printf 'PASS systemd-analyze verify\n'
else
    printf 'SKIP systemd-analyze verify (unavailable)\n'
fi
