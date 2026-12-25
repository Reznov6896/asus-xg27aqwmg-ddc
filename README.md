# ASUS ROG Strix OLED XG27AQWMG DDC/CI VCP codes

Manufacturer-specific VCP codes for the XG27AQWMG. Mapped on firmware MCM107, and MCM108 exposes the exact same capability string. No published list was found for this model. Brightness, GameVisual modes, HDR, OLED care, Aura, the proximity sensor and the firmware version can all be read over DDC/CI, and most of them set, from a script or from Home Assistant.

The codes are also in [vcp-codes.json](vcp-codes.json) if you want to load them in your own tool. The Windows agent and the MQTT bridge that control it from Home Assistant are in [windows-agent](windows-agent) and [bridge](bridge), see [Run it yourself](#run-it-yourself).

![Home Assistant dashboard built on these codes](screenshots/ecran-replie.png)

The codes come from a static analysis of `AsusDisplayControlAPI.dll`, part of ASUS's own [asus-display-control](https://github.com/ASUS-Display/asus-display-control) tool (never run). Each code was then checked live against the OSD, setting by setting. One unit only. Be careful with writes: a few codes reset settings or start an OLED care cycle.

Done on Windows through `dxva2` (`GetVCPFeatureAndVCPFeatureReply` / `SetVCPFeature`). DDC/CI only answers from the logged-in user session, a service or an SSH session gets no monitor handle. The codes live in the monitor's firmware, so `ddcutil getvcp` / `setvcp` on Linux should see the same values. Not tried on Linux.

## Standard codes

These behave as expected: `10` brightness, `12` contrast, `14` colour preset (11 = user), `16` / `18` / `1A` RGB gain, `59`-`5E` six-axis saturation, `60` input (15 DP, 17 HDMI 1, 18 HDMI 2), `62` volume, `72` gamma, `87` sharpness (called Vivid Pixel in the OSD, 0 to 100 in steps of 10), `8A` saturation, `8D` mute, `AE` refresh rate received by the monitor in 1/100 Hz (sometimes drops to 0 with a signal present, cause unknown), `C0` panel hours, `CA` OSD open (2) / closed (1), `CC` OSD language, `D6` power mode.

A few quirks:

- `8A` is the only one of these not matched with a menu of the OSD. Its name comes from the MCCS standard and from ASUS's DLL, which has the same one.
- `D6` reads 5 (off) while the panel is on, so don't use it to read the power state.
- `DC` low byte is the GameVisual mode, ASUS numbering: 1 Cinema, 2 Scenery, 4 User, 5 Racing, 6 RTS/RPG, 7 FPS, 8 MOBA, 9 Night Vision, 10 sRGB Cal (no 3 on this model). High byte is the colour space: 0 wide gamut, 1 sRGB, 2 DCI-P3. Write the whole word, otherwise you reset the colour space.
- Each GameVisual mode keeps its own brightness, colour temperature, gamma and Shadow Boost. In sRGB Cal, `14` reads 216 and `E5` reads 254, both locked.
- `04` (factory reset) and `08` (colour reset) take 1.
- The blue light filter has no code of its own. The monitor just lowers `1A` (93 / 90 / 87 / 65 for levels 1-4) and puts it back when you turn it off.
- `5F` is non-zero when the HDR mode is adjustable (uniform brightness, contrast and Vivid Pixel unlocked).

## ASUS codes

| Code | Meaning | Values |
| --- | --- | --- |
| `E1` | Power saving | |
| `E2` | HDR | high byte 0 = SDR, 1 = HDR on; low byte = mode (1 Console HDR, 2 Gaming HDR, 3 Cinema HDR, 8 DisplayHDR 500 True Black) |
| `E3` | GamePlus crosshair | 0 off, 7-15 |
| `E4` | GamePlus timer | 0 off, 30 / 40 / 50 / 60 / 90 s |
| `E5` | Shadow Boost | 0 off, 1-3, 4 dynamic |
| `E6` | Blue light filter in ASUS's table | doesn't follow the OSD setting on the unit tested |
| `E7` | Display alignment | |
| `E8` | GamePlus position | write only |
| `E9` | OSD | high byte = transparency, low byte = timeout (s) |
| `EA` | FPS counter | 0 off, 1 number, 2 bar |
| `EB` | OSD navigation | write only: 0 close, 1 open, 2-5 arrows, 6 OK, 7 back |
| `EC` | Reset picture mode | write only: 1 current mode, 0xFF all modes |
| `ED` | Proximity sensor | low byte = distance (0 off, 1 = 120 cm, 2 = 90 cm, 3 = 60 cm, 0xFF custom), high byte = turn-off delay in minutes |
| `F2` | Aura RGB | low byte = effect (0 off, 1 Aura Sync, 2 rainbow, 3 colour cycle, 4 static, 5 breathing, 6 strobe), high byte = colour (1 red, 2 green, 3 blue, 4 cyan, 5 magenta, 6 yellow) |
| `F8` | Pixel cleaning reminder | hours, 0 off (2 / 4 / 8) |
| `F9` | Screen move | 0 off, 1 light, 2 middle, 3 strong |
| `FC` | Bit field | 0x0001 power LED, 0x0002 power key lock, 0x0004 key lock, 0x0008 mute (toggles together with `8D`), 0x0010 auto input detection, 0x0080 USB hub in standby (1 = off) |
| `FD` | Bit field (OLED care) | 0x0001 VRR / Adaptive-Sync, 0x0002 ASCR, 0x0004 GamePlus sniper, 0x0008 and 0x2000 the two dimming controls (see below), 0x0010 start pixel cleaning, 0x0020 logo detection, 0x0040 uniform brightness, 0x0100 uniformity, 0x0800 taskbar detection, 0x1000 boundary detection, 0x4000 global dimming |
| `FF` | Firmware version | the version is the maximum, not the value: reads 32 / 107 on MCM107 and 32 / 108 on MCM108 |

Watch out for `FC` 0x0080: any write to `FC` flips that bit on readback. Write the bit back after every `FC` write, as the agent does.
`FD` 0x0010 drops back to 0 before the cleaning cycle is actually over, so it's no use for knowing when it's done.
ASUS labels `FD` 0x0008 "panel dimming" and 0x2000 "external dimming". Toggling them in the OSD suggested the opposite, so that pair is unconfirmed.
`C5` (OLED anti-flicker in ASUS's table) isn't in the capability string, so it hasn't been read.

## Not identified

`FA` (0-3), `FB` (0x0404 out of the box, 0x0707 after a factory reset, 0x0102 after the MCM108 update), `EE`, `EF` (177), `F0`, `61` (1-2), and bit 0x0800 of `FC`. None of them changed during a pass through every OSD menu. If you know what they are, please say.

Some settings don't show up in any code at all: sniper magnification and colour, the stopwatch, aspect control, OLED anti-flicker, and the custom proximity distance.

## Firmware update

The update from MCM107 to MCM108 (December 2026) was done with ASUS's own One Key Update tool from the support page, over the USB-B upstream cable. It took about 4 minutes. The monitor has to be on, otherwise its USB hub isn't there and the tool finds nothing. Nothing in this repo flashes anything, use ASUS's tool and don't cut power or unplug the cable while it runs.

The update puts the monitor back to factory settings on its own, so the All Reset step from ASUS's guide was skipped. That includes Adaptive-Sync, which comes back on (`FD` 0x0001), and the power LED, which is now off by default. For the first minutes after the update, `E3`, `E4`, `E5`, `E7`, `EA` and `FA` read 254. They were back to normal a bit later, before Adaptive-Sync was changed.

Save every code before the update and write them back afterwards. From MCM107 to MCM108, brightness, colour preset, RGB gain and volume didn't hold on the first pass and went back to factory a few seconds later. A second pass a minute later stuck.

The order to try is Adaptive-Sync off first, then the rest (not tested yet). Toggling it blanks the panel for a few seconds, and like the GameVisual mode it can pull other settings with it. Then read everything back and compare with what you saved.

## Other models

ASUS's tool doesn't list supported models, and the DLL has no per-model table: the codes are shared across the range and each monitor exposes a subset in its capability string. So most of this should carry over to other ASUS OLED gaming monitors with the same menus (OLED Care, GamePlus, Aura), like the ROG Strix XG27AQDMG, XG27ACDNG and XG27UCDMG, or the ROG Swift PG27AQDP, PG27UCDM, PG32UCDM, PG34WCDM and PG49WCD.

Only one match confirmed so far: the PG49WCD uses the same `FD` 0x10 bit for pixel cleaning ([asus-pixel-cleaner](https://codeberg.org/beeb/asus-pixel-cleaner)). Everything else is only tested on one XG27AQWMG. On another model, read the capability string first and only write codes it lists. Reports from other models are welcome.

## Home Assistant

Home Assistant controls the monitor over MQTT. A small PowerShell agent ([windows-agent](windows-agent)) runs in the Windows user session and dumps all codes every 15 s to a `state.json`. A Python bridge ([bridge](bridge)) on a Linux machine reads that file over SSH, publishes MQTT discovery entities, and sends commands back as empty files that the agent checks against the capability string before writing. Firmware updates are checked once a day against ASUS's public support API (`GetPDBIOS`) and show up as an update entity.

Any writable code in the table can be added the same way: a row in `T` in the bridge, and the code in `$WRITABLE` in the agent. The OSD navigation (`EB`), for example, works fine as a row of buttons (open, arrows, OK, back, close), but it isn't included.

The screenshots show a dashboard in French. Main controls on top, everything else folded (screenshot at the top). Unfolded:

![Unfolded](screenshots/ecran-deplie.png)

The bridge in this repo publishes English names. [home-assistant/dashboard.yaml](home-assistant/dashboard.yaml) is an English dashboard for them, with built-in cards only: a page with the main controls, and a second one with every setting. It isn't the page of the screenshots, the layout is a bit different.

### Run it yourself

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
   ~/.venvs/ddc-bridge/bin/python bridge/ddc_bridge.py test --config bridge/config.env
   ```

   `test` prints what would be published and sends nothing. If it says `STALE` while the agent is running, the PC's clock is off. That doesn't stop the service: it only looks at whether the agent keeps writing. To keep it running, use the systemd user unit in `bridge/ddc-bridge.service` (steps are in the file).

4. Home Assistant. MQTT discovery creates a `Monitor 1` and a `Monitor 2` device (one per monitor, kept by EDID serial) and a `Monitor shown` select for a dashboard that switches between them. Five profiles save and load the picture settings. For the dashboard, make a new one, open its raw configuration editor and paste [home-assistant/dashboard.yaml](home-assistant/dashboard.yaml).

Settings, from the environment or the config file: `DDC_PC_SSH`, `DDC_PC_DIR`, `MQTT_HOST`, `MQTT_PORT`, `MQTT_USER`, `MQTT_PASSWORD`, and optionally `DDC_STATE_DIR`, `DDC_BASE_TOPIC`, `DDC_DISCOVERY_PREFIX`, `DDC_SLOTS`, `DDC_PROFILES`, `DDC_FIRMWARE_CHECK` (0 to never ask ASUS), `DDC_ALLOWED_MODELS`.

Six buttons are disabled when they first show up, with the device's configuration entities: Factory reset (`04`), Color reset (`08`), Reset current picture mode and Reset all picture modes (`EC`), Start pixel cleaning (`FD` 0x0010) and Turn off (`D6`). Enable the ones you want in Home Assistant, and if you put them on a dashboard, add a confirmation to the tap action. The bridge ignores retained commands, so a press can't run again when it reconnects to MQTT, and it only acts on the exact `PRESS` payload.

Whatever the bridge sends, the agent refuses codes outside its writable list, values the capability string doesn't allow (or above the maximum the monitor reports), whole-value or multi-bit writes to the `FC` and `FD` bit fields, and turning Adaptive-Sync (`FD` 0x0001) back on, since that renegotiates the video link. Turning it off is allowed. After any `FC` write it puts bit 0x0080 back. It stops reading for 10 s when the display mode changes and drops commands older than 60 s. Nothing in here touches the firmware.

Other monitors: the ASUS codes (`E0` to `FF`, `5F`, `C5`) are only written to a monitor whose EDID says ASUS (`AUS`) and whose model is in the agent's `-AllowedModels` (default `XG27AQWMG`, add one with `install-agent.ps1 -AllowedModels "XG27AQWMG,OTHER"`). Any other monitor only gets standard MCCS codes, and for it the bridge only publishes brightness, contrast, colour preset, RGB gain, saturation, input, volume, OSD language, power and the readings (`DDC_ALLOWED_MODELS` on the bridge side). Before you add a model to either list, read its capability string and compare with the tables above.

Limits: only tested on one XG27AQWMG, on Windows 11 with an AMD GPU over DisplayPort. The agent only runs while that user is logged in, because Windows gives no DDC/CI access to services or SSH sessions.

What changed between versions is in [CHANGELOG.md](CHANGELOG.md).

The checks workflow runs PSScriptAnalyzer and Pester tests on the agent (fake monitor, no hardware) under PowerShell 7 and Windows PowerShell 5.1, and ruff and pytest on the bridge.

Mapped with Claude Code: it read the DLL and wrote the agent and the bridge. The values were checked by hand on the screen, OSD setting by setting, all but `8A`.
