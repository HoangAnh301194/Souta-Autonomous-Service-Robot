#!/usr/bin/env bash
set -eo pipefail
workspace="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$workspace"
if [[ "${1:-}" != "--help" && "${1:-}" != "-h" ]]; then
    ros_setup="${SOUTA_ROS_SETUP:-/opt/ros/humble/setup.bash}"
    if [[ ! -r "$ros_setup" || ! -r "$workspace/install/setup.bash" ]]; then
        printf 'Source underlay or Souta overlay missing. Build the workspace first.\n' >&2
        exit 1
    fi
    source "$ros_setup"
    source "$workspace/install/setup.bash"
    export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-94}"
fi
exec python3 "$workspace/deploy/robot_startup.py" "$@"
