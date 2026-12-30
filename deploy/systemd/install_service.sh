#!/usr/bin/env bash
set -euo pipefail

usage() {
    printf 'Usage: %s [--user USER] [--output-dir DIR | --enable]\n' "${0##*/}"
}

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
service_user="${SUDO_USER:-$(id -un)}"
output_dir=
enable=false
while (($#)); do
    case "$1" in
        --user)
            service_user="${2:?--user requires an account}"
            shift
            ;;
        --output-dir)
            output_dir="${2:?--output-dir requires a directory}"
            shift
            ;;
        --enable) enable=true ;;
        --help|-h) usage; exit 0 ;;
        *) usage >&2; fail "Unknown argument: $1" ;;
    esac
    shift
done

if [[ ! "$service_user" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$ ]] ||
    ! id -- "$service_user" >/dev/null 2>&1; then
    fail "Unknown or unsupported service account: $service_user"
fi

system_install=false
if [[ -z "$output_dir" ]]; then
    ((EUID == 0)) || fail "Run with sudo for system-wide installation."
    output_dir=/etc/systemd/system
    system_install=true
elif "$enable"; then
    fail "--enable requires a system-wide installation."
fi

guard="$script_dir/start-guarded.sh"
[[ -x "$guard" ]] || fail "Guard is missing or not executable: $guard"
[[ ! "$guard" =~ [[:cntrl:]] ]] || fail "The guard path contains a control character."
# Escape systemd's quoted command path and specifiers. The ExecStart colon
# prefix disables environment-variable substitution.
guard="${guard//\\/\\\\}"
guard="${guard//\"/\\\"}"
guard="${guard//%/%%}"

mkdir -p -- "$output_dir"
rendered="$(mktemp)"
trap 'rm -f -- "$rendered"' EXIT
while IFS= read -r line; do
    case "$line" in
        User=@USER@) line="User=$service_user" ;;
        ExecStart=*) line="${line//@GUARD@/"$guard"}" ;;
    esac
    printf '%s\n' "$line"
done < "$script_dir/souta-robot.service" > "$rendered"
install -m 0644 -- "$rendered" "$output_dir/souta-robot.service"

if "$system_install"; then
    systemctl daemon-reload
    if "$enable"; then
        systemctl enable souta-robot.service
    fi
fi
printf 'Installed %s/souta-robot.service\n' "$output_dir"
