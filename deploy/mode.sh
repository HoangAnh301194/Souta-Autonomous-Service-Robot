#!/usr/bin/env bash
set -euo pipefail

# M4.5 Product Mode / Developer Mode switcher for Souta Jetson Orin.
# Preserves GNOME, GDM, NVIDIA drivers, JetPack, SSH, and local data.

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_NAME="souta-robot.service"
SERVICE_USER="${SOUTA_SERVICE_USER:-${SUDO_USER:-$(id -un)}}"
ACCOUNTS_FILE="/var/lib/AccountsService/users/${SERVICE_USER}"
GDM_CONF="/etc/gdm3/custom.conf"
BACKUP_DIR="/var/lib/souta-mode-backup"
XSESSION_DEST="/usr/share/xsessions/souta-kiosk.desktop"
SESSION_BIN_DEST="/usr/local/bin/souta-kiosk-session"

usage() {
    printf 'Usage: %s {status|product|developer|rollback}\n' "${0##*/}"
}

current_session() {
    if sudo test -f "$ACCOUNTS_FILE"; then
        sudo awk -F= '/^(XSession|Session)=/{print $2; exit}' "$ACCOUNTS_FILE" 2>/dev/null || true
    fi
}

backup_once() {
    sudo mkdir -p "$BACKUP_DIR"
    if [[ ! -f "$BACKUP_DIR/custom.conf.orig" && -f "$GDM_CONF" ]]; then
        sudo cp -a "$GDM_CONF" "$BACKUP_DIR/custom.conf.orig"
    fi
    if [[ ! -f "$BACKUP_DIR/accounts.orig" ]] && sudo test -f "$ACCOUNTS_FILE"; then
        sudo cp -a "$ACCOUNTS_FILE" "$BACKUP_DIR/accounts.orig"
    fi
}

set_account_session() {
    local target_session="$1"
    sudo mkdir -p "$(dirname "$ACCOUNTS_FILE")"
    if ! sudo test -f "$ACCOUNTS_FILE"; then
        printf '[User]\nSession=%s\nXSession=%s\nSystemAccount=false\n' "$target_session" "$target_session" | sudo tee "$ACCOUNTS_FILE" >/dev/null
        return
    fi
    sudo python3 - "$ACCOUNTS_FILE" "$target_session" <<'PY'
import sys
path, target = sys.argv[1], sys.argv[2]
lines = open(path, "r", encoding="utf-8").read().splitlines()
out = []
saw_session = False
saw_xsession = False
for line in lines:
    if line.startswith("Session="):
        out.append(f"Session={target}")
        saw_session = True
    elif line.startswith("XSession="):
        out.append(f"XSession={target}")
        saw_xsession = True
    else:
        out.append(line)
if not saw_session:
    out.insert(1 if out and out[0].startswith("[User]") else 0, f"Session={target}")
if not saw_xsession:
    out.insert(2 if len(out) >= 2 and out[0].startswith("[User]") else len(out), f"XSession={target}")
open(path, "w", encoding="utf-8").write("\n".join(out) + "\n")
PY
}

ensure_gdm_autologin() {
    sudo python3 - "$GDM_CONF" "$SERVICE_USER" <<'PY'
import sys
path, user = sys.argv[1], sys.argv[2]
lines = open(path, "r", encoding="utf-8").read().splitlines()
out = []
in_daemon = False
saw_enable = False
saw_user = False
for line in lines:
    stripped = line.strip()
    if stripped == "[daemon]":
        in_daemon = True
        out.append(line)
        continue
    if stripped.startswith("[") and stripped.endswith("]"):
        if in_daemon:
            if not saw_enable:
                out.append("AutomaticLoginEnable=true")
                saw_enable = True
            if not saw_user:
                out.append(f"AutomaticLogin={user}")
                saw_user = True
        in_daemon = False
        out.append(line)
        continue
    if in_daemon and stripped.startswith("AutomaticLoginEnable="):
        out.append("AutomaticLoginEnable=true")
        saw_enable = True
    elif in_daemon and stripped.startswith("AutomaticLogin="):
        out.append(f"AutomaticLogin={user}")
        saw_user = True
    else:
        out.append(line)
if in_daemon:
    if not saw_enable:
        out.append("AutomaticLoginEnable=true")
    if not saw_user:
        out.append(f"AutomaticLogin={user}")
open(path, "w", encoding="utf-8").write("\n".join(out) + "\n")
PY
}

cmd="${1:-status}"
case "$cmd" in
    status)
        sess="$(current_session)"
        svc_enabled="$(systemctl is-enabled "$SERVICE_NAME" 2>/dev/null)" || true
        svc_active="$(systemctl is-active "$SERVICE_NAME" 2>/dev/null)" || true
        svc_enabled="${svc_enabled:-disabled}"
        svc_active="${svc_active:-inactive}"
        ssh_enabled="$(systemctl is-enabled ssh 2>/dev/null || systemctl is-enabled sshd 2>/dev/null)" || true
        ssh_enabled="${ssh_enabled:-unknown}"
        mode="developer"
        if [[ "$sess" == "souta-kiosk" && "$svc_enabled" == "enabled" ]]; then
            mode="product"
        fi
        printf '=== Souta Operating Mode ===\n'
        printf 'Mode                 : %s\n' "$mode"
        printf 'Account session      : %s (%s)\n' "${sess:-<default>}" "$SERVICE_USER"
        printf 'Service              : %s (%s / %s)\n' "$SERVICE_NAME" "$svc_active" "$svc_enabled"
        printf 'SSH                  : %s\n' "$ssh_enabled"
        printf 'Backup dir           : %s\n' "$BACKUP_DIR"
        ;;
    product)
        backup_once
        sudo install -m 0755 "$SCRIPT_DIR/systemd/souta-kiosk-session.sh" "$SESSION_BIN_DEST"
        sudo install -m 0644 "$SCRIPT_DIR/systemd/souta-kiosk.desktop" "$XSESSION_DEST"
        set_account_session "souta-kiosk"
        ensure_gdm_autologin
        sudo systemctl enable "$SERVICE_NAME"
        printf '[mode] Switched to PRODUCT mode (souta-kiosk + %s enabled).\n' "$SERVICE_NAME"
        printf '[mode] Reboot to enter dedicated kiosk session. Rollback: ./deploy/mode.sh developer\n'
        ;;
    developer)
        backup_once
        set_account_session "ubuntu-xorg"
        sudo systemctl disable "$SERVICE_NAME" >/dev/null 2>&1 || true
        printf '[mode] Switched to DEVELOPER mode (ubuntu-xorg + %s disabled).\n' "$SERVICE_NAME"
        printf '[mode] Reboot to return to normal Ubuntu Desktop. SSH remains enabled.\n'
        ;;
    rollback)
        if [[ -f "$BACKUP_DIR/custom.conf.orig" ]]; then
            sudo cp -a "$BACKUP_DIR/custom.conf.orig" "$GDM_CONF"
        fi
        if [[ -f "$BACKUP_DIR/accounts.orig" ]]; then
            sudo cp -a "$BACKUP_DIR/accounts.orig" "$ACCOUNTS_FILE"
        fi
        sudo systemctl disable "$SERVICE_NAME" >/dev/null 2>&1 || true
        printf '[mode] Restored original GDM/AccountsService backup and disabled %s.\n' "$SERVICE_NAME"
        ;;
    *)
        usage >&2
        exit 1
        ;;
esac
