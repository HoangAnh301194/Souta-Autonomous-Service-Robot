# M4.3 Systemd service

On Ubuntu Desktop, log in through GDM as the account that owns the built
workspace. Run the installer from that checkout with `sudo`. The service
runs as the invoking account by default. Use `--user ACCOUNT` to select the
desktop account explicitly. The guard uses GNOME's user systemd environment
for the kiosk display and X authorization.

```bash
sudo ./deploy/systemd/install_service.sh
systemctl is-enabled souta-robot.service  # Expect disabled (exit status 1)
```

Use `./deploy/systemd/install_service.sh --output-dir DIR` to render a unit
for inspection without installing it. Before starting, confirm the workspace
has been built and the deployment lock is free with `bash deploy/status.sh`.

```bash
sudo systemctl start souta-robot.service
systemctl status souta-robot.service
sudo journalctl -u souta-robot.service -b -f
sudo systemctl restart souta-robot.service
sudo systemctl stop souta-robot.service
```

The journal shows guard and startup diagnostics. For individual ROS stage
logs, use the session directory printed by the launcher. Stop the service
before updating or rolling back the workspace.

## Orin motor-locked acceptance

1. Keep the motors locked and the Hoverboard base controller offline. Keep
   autostart disabled throughout acceptance. Close any manual Souta session.
2. With the desktop logged in, start the service. Check the journal for
   motor-locked startup and IMU readiness, confirm the kiosk is visible, and
   confirm the base controller and mission services stay offline.
3. Start the active unit again and confirm it retains the same
   `MainPID` (`systemctl show -p MainPID souta-robot.service`). Restart it
   and confirm the previous session exits before the new session starts.
4. Stop the service. Confirm it is inactive, the kiosk closes, and its ROS
   nodes exit within the 25-second stop timeout. Check that the unit is still
   disabled.

Reboot only with explicit user confirmation. Keep autostart disabled until
Orin acceptance passes. After acceptance, `sudo ./deploy/systemd/install_service.sh --enable`
is the explicit opt-in for startup at the graphical boot target. The target
can be reached before desktop login. The kiosk needs the service user's
graphical session when the service starts.
