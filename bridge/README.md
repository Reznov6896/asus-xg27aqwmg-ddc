# Windows agent and MQTT bridge for Home Assistant

How it works is in the [main README](../README.md#home-assistant), with the table of codes.

## Before you install

On the test PC (Radeon RX 7800 XT), the AMD driver crashed and the PC restarted twice in one evening, both times while HDR was being switched: the first time a script was reading the codes without a pause, the second time nothing was reading them. That PC already had the same kind of driver crash before any of this was written, so DDC/CI may not be the cause, but the agent leaves 20 ms between two reads and stops for 10 s when the display mode changes.

## Install

You need a Windows PC with the monitor plugged in and DDC/CI on in the OSD, the OpenSSH server on that PC (default cmd shell, key login), and a Linux machine with Python 3.10 or newer, an MQTT broker and Home Assistant's MQTT integration.

1. Windows agent. Copy `windows-agent` to the PC. To check that DDC/CI answers before installing anything, `powershell -ExecutionPolicy Bypass -File .\ddc-agent.ps1 -Mode once` prints one reading as JSON (log lines go to stderr) and writes nothing. Then, from PowerShell run as administrator by the user who sits at the monitor:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\install-agent.ps1 -Action install
   ```

   This creates a `DDC-Agent` task that starts the agent at logon, not elevated, with no window, and limits `C:\ProgramData\ddc-agent\commands` to SYSTEM, Administrators and that user. `-Action status` shows the task, the process and the age of `state.json`. `-Action uninstall` removes the task and the agent's own files, and leaves anything else in that folder alone. `watch-codes.ps1` prints every code that changes while you go through the OSD, which is how the codes were mapped.

2. SSH account. The bridge reads `state.json` and drops commands in `commands\` over SSH, so the account it logs in with has to be the agent's user or an administrator. If it's an administrator, Windows OpenSSH ignores `~\.ssh\authorized_keys` and only reads the key from `C:\ProgramData\ssh\administrators_authorized_keys`. Check that `ssh user@pc` logs in without a prompt before going further.

3. Bridge. Clone this repo into `~/asus-xg27aqwmg-ddc` on the Linux machine (the systemd unit expects that path), then:

   ```sh
   cd ~/asus-xg27aqwmg-ddc
   python3 -m venv ~/.venvs/ddc-bridge
   ~/.venvs/ddc-bridge/bin/pip install -r bridge/requirements.txt
   cp bridge/config.example.env bridge/config.env    # set DDC_PC_SSH and the MQTT login
   chmod 600 bridge/config.env
   ~/.venvs/ddc-bridge/bin/python bridge/ddc_bridge.py test --config bridge/config.env
   ```

   `test` prints what would be published and sends nothing. If it says `STALE` while the agent is running, the PC's clock is off. That doesn't stop the service: it only looks at whether the agent keeps writing. To keep it running, use the systemd user unit in `bridge/ddc-bridge.service` (steps are in the file).

4. Home Assistant. MQTT discovery creates a `Monitor 1` and a `Monitor 2` device (one per monitor, kept by EDID serial) and a `Monitor shown` select for a dashboard that switches between them. Five profiles save and load the picture settings. For the dashboard, make a new one, open its raw configuration editor and paste [home-assistant/dashboard.yaml](../home-assistant/dashboard.yaml).

## Settings

From the environment or the config file: `DDC_PC_SSH`, `DDC_PC_DIR`, `MQTT_HOST`, `MQTT_PORT`, `MQTT_USER`, `MQTT_PASSWORD`, and optionally `DDC_STATE_DIR`, `DDC_BASE_TOPIC`, `DDC_DISCOVERY_PREFIX`, `DDC_SLOTS`, `DDC_PROFILES`, `DDC_FIRMWARE_CHECK` (0 to never ask ASUS), `DDC_ALLOWED_MODELS`.

## What it won't do

Six buttons are disabled when they first show up, with the device's configuration entities: Factory reset (`04`), Color reset (`08`), Reset current picture mode and Reset all picture modes (`EC`), Start pixel cleaning (`FD` 0x0010) and Turn off (`D6`). Enable the ones you want in Home Assistant, and if you put them on a dashboard, add a confirmation to the tap action. The bridge ignores retained commands, so a press can't run again when it reconnects to MQTT, and it only acts on the exact `PRESS` payload.

Whatever the bridge sends, the agent refuses:

- codes outside its writable list, and values the capability string doesn't allow or above the maximum the monitor reports;
- writes to `FC` and `FD` of more than one bit at a time;
- turning Adaptive-Sync (`FD` 0x0001) back on, since that renegotiates the video link. Turning it off is allowed;
- commands older than 60 s.

It puts `FC` 0x0080 back after any `FC` write, and stops reading for 10 s when the display mode changes. Nothing in here touches the firmware.

## Other monitors

The ASUS codes (`E0` to `FF`, `5F`) are only written to a monitor whose EDID says ASUS (`AUS`) and whose model is in the agent's `-AllowedModels` (default `XG27AQWMG`, add one with `install-agent.ps1 -AllowedModels "XG27AQWMG,OTHER"`). Any other monitor only gets standard MCCS codes, and for it the bridge only publishes brightness, contrast, colour preset, RGB gain, saturation, input, volume, OSD language, power and the readings (`DDC_ALLOWED_MODELS` on the bridge side). Before you add a model to either list, read its capability string and compare with the tables of the [main README](../README.md).

## Limits

Only tested on one XG27AQWMG, on Windows 11 with an AMD GPU over DisplayPort, with a local Windows account. The installer hasn't been tried with a domain or Entra (work) account. The agent only runs while that user is logged in, because Windows gives no DDC/CI access to services or SSH sessions.
