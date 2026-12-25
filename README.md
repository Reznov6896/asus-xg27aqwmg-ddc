# ASUS ROG Strix OLED XG27AQWMG: DDC/CI codes and Home Assistant bridge

The manufacturer-specific VCP codes of the XG27AQWMG, and a small Windows agent with an MQTT bridge to control the monitor from Home Assistant. Mapped on firmware MCM107, and MCM108 exposes the exact same capability string. No published list was found for this model. Brightness, GameVisual modes, HDR, OLED care, Aura, the proximity sensor and the firmware version can all be read over DDC/CI, and most of them set, from a script or from Home Assistant.

The codes are also in [vcp-codes.json](vcp-codes.json), with every raw value, if you want to load them in your own tool. To install the bridge, see [Installation](#installation).

![Home Assistant dashboard built on these codes, main controls only (French UI)](screenshots/ecran-replie.png)

The codes come from a static analysis of `AsusDisplayControlAPI.dll`, part of ASUS's own [asus-display-control](https://github.com/ASUS-Display/asus-display-control) tool (never run). The codes were then checked live against the OSD, setting by setting. Five are not confirmed: `8A`, `E4` and `E7` weren't checked, `E6` doesn't follow its setting, and two bits of `FD` (0x0008 and 0x2000) may be swapped. One unit only. Be careful with writes: a few codes reset settings or start an OLED care cycle.

Done on Windows through `dxva2` (`GetVCPFeatureAndVCPFeatureReply` / `SetVCPFeature`). DDC/CI only answers from the logged-in user session, a service or an SSH session gets no monitor handle. The codes live in the monitor's firmware, so `ddcutil getvcp` / `setvcp` on Linux should see the same values. Not tried on Linux.

## Standard codes

These behave as expected: `10` brightness, `12` contrast, `16` / `18` / `1A` RGB gain, `59`-`5E` six-axis saturation, `62` volume, `87` sharpness (called Vivid Pixel in the OSD, 0 to 100 in steps of 10), `8A` saturation, `8D` mute, `AE` refresh rate received by the monitor in 1/100 Hz (sometimes drops to 0 with a signal present, cause unknown), `C0` panel hours, `CA` OSD open (2) / closed (1), `CC` OSD language, `D6` power mode (write 1 = on, 5 = off).

These take a list of values:

| Code | Meaning | Values |
| --- | --- | --- |
| `14` | Colour preset | 3 = 4000 K, 4 = 5000 K, 5 = 6500 K, 6 = 7500 K, 7 = 8200 K, 8 = 9300 K, 9 = 10000 K, 11 = user |
| `60` | Input | 15 = DisplayPort, 17 = HDMI 1, 18 = HDMI 2 |
| `72` | Gamma | 0x5000 = 1.8, 0x6400 = 2.0, 0x7800 = 2.2, 0x8C00 = 2.4, 0xA000 = 2.6 |
| `DC` | GameVisual mode and colour space | low byte: 1 = Cinema, 2 = Scenery, 4 = User, 5 = Racing, 6 = RTS/RPG, 7 = FPS, 8 = MOBA, 9 = Night Vision, 10 = sRGB Cal; high byte: 0 = wide gamut, 1 = sRGB, 2 = DCI-P3 |

A few quirks:

- `8A` is the only one of these not matched with a menu of the OSD. Its name comes from the MCCS standard and from ASUS's DLL, which has the same one.
- `D6` reads 5 (off) while the panel is on, so don't use it to read the power state.
- Write the whole word of `DC`, otherwise you reset the colour space.
- Each GameVisual mode keeps its own brightness, colour temperature, gamma and Shadow Boost. In sRGB Cal, `14` reads 216 and `E5` reads 254, both locked.
- `04` (factory reset) and `08` (colour reset) take 1.
- The blue light filter has no code of its own. The monitor just lowers `1A` (93 / 90 / 87 / 65 for levels 1-4) and puts it back when you turn it off.
- `5F` is non-zero when the HDR mode is adjustable (uniform brightness, contrast and Vivid Pixel unlocked).

## ASUS codes

| Code | Meaning | Values |
| --- | --- | --- |
| `E1` | Power saving | 0 = off, 1 = on |
| `E2` | HDR | low byte: 1 = Console HDR, 2 = Gaming HDR, 3 = Cinema HDR, 8 = DisplayHDR 500 True Black; high byte: 0 = SDR, 1 = HDR on |
| `E3` | GamePlus crosshair | 0 = off, 7 = blue dot, 8 = green dot, 9 = blue target, 10 = green target, 11 = blue cross, 12 = green cross, and 13, 14, 15 not named |
| `E4` | GamePlus timer | 0 = off, 1 = 30 s, 2 = 40 s, 3 = 50 s, 4 = 60 s, 5 = 90 s |
| `E5` | Shadow Boost | 0 = off, 1 = level 1, 2 = level 2, 3 = level 3, 4 = dynamic |
| `E6` | Blue light filter in ASUS's table | doesn't follow the OSD setting on the unit tested |
| `E7` | Display alignment | 0 = off, 1 = on |
| `E8` | GamePlus position | write only: 1 to 8 |
| `E9` | OSD | low byte: timeout, 10 to 120 s; high byte: transparency, 0 to 100 in steps of 20 |
| `EA` | FPS counter | 0 = off, 1 = number, 2 = bar |
| `EB` | OSD navigation | write only: 0 close, 1 open, 2-5 arrows, 6 OK, 7 back |
| `EC` | Reset picture mode | write only: 1 current mode, 0xFF all modes |
| `ED` | Proximity sensor | low byte: 0 = off, 1 = 120 cm, 2 = 90 cm, 3 = 60 cm, 255 = custom; high byte: 5 = 5 min, 10 = 10 min, 15 = 15 min (turn-off delay) |
| `F2` | Aura RGB | low byte: 0 = off, 1 = Aura Sync, 2 = rainbow, 3 = colour cycle, 4 = static, 5 = breathing, 6 = strobing; high byte: 0 = none, 1 = red, 2 = green, 3 = blue, 4 = cyan, 5 = magenta, 6 = yellow |
| `F8` | Pixel cleaning reminder | 0 = off, 2 = 2 h, 4 = 4 h, 8 = 8 h |
| `F9` | Screen move | 0 = off, 1 = light, 2 = middle, 3 = strong |
| `FC` | Bit field | 0x0001 = power LED, 0x0002 = power key lock, 0x0004 = key lock, 0x0008 = mute (toggles together with `8D`), 0x0010 = auto input detection, 0x0080 = USB hub in standby (1 = off) |
| `FD` | Bit field (OLED care) | 0x0001 = variable refresh rate (Adaptive-Sync), 0x0002 = ASCR, 0x0004 = sniper (GamePlus), 0x0008 = panel dimming, 0x2000 = external dimming (see below for these two), 0x0010 = start pixel cleaning, 0x0020 = logo detection, 0x0040 = uniform brightness, 0x0100 = uniformity, 0x0800 = taskbar detection, 0x1000 = boundary detection, 0x4000 = global dimming |
| `FF` | Firmware version | the version is the maximum, not the value: reads 32 / 107 on MCM107 and 32 / 108 on MCM108 |

- `E4` and `E7` haven't been switched on the monitor yet. Their values come from the help of ASUS's tool, and the capability string lists the same ones (0 to 5 and 0 to 1).
- Any write to `FC` flips bit 0x0080 on readback. Write the bit back after every `FC` write, as the agent does.
- `FD` 0x0010 drops back to 0 before the cleaning cycle is actually over, so it's no use for knowing when it's done.
- ASUS labels `FD` 0x0008 "panel dimming" and 0x2000 "external dimming". Toggling them in the OSD suggested the opposite, so that pair is unconfirmed.
- `C5` (OLED anti-flicker in ASUS's table) isn't in the capability string. The agent asks for it at each reading and the monitor doesn't answer, so it can't be set either, and the agent refuses to write it.

## Writing a code

From PowerShell, in the Windows session of the monitor, in the `windows-agent` folder. The first two lines only load the agent's functions, nothing is installed or started.

```powershell
Set-ExecutionPolicy -Scope Process Bypass
. .\ddc-agent.ps1
Find-Monitor
$m = $script:monitors.Values | Where-Object { $_.info.model -like '*XG27AQWMG*' } | Select-Object -First 1

# one value: brightness to 55
Write-VcpValue $m.h 0x10 55

# whole word: GameVisual to FPS (low byte 7), with the colour space (high byte) as it is now
$dc = Get-VcpReply $m.h 0xDC
if ($dc) { Write-VcpValue $m.h 0xDC (($dc[0] -band 0xFF00) -bor 7) }

Clear-MonitorHandle
```

Each write prints `True` if Windows sent it. With DCI-P3 on, the second one writes `0x0207`. `7` alone would mean `0x0007` and put the monitor back in wide gamut.

These lines skip the checks of the agent, so only write codes and values of the tables. The agent changes `DC` the same way when it runs. This block itself has only been run against the fake monitor of the tests, not on the real one.

## Not identified

`FA` (0-3), `FB` (0x0404 out of the box, 0x0707 after a factory reset, 0x0102 after the MCM108 update), `EE`, `EF` (177), `F0`, `61` (1-2), and bit 0x0800 of `FC`. None of them changed during a pass through every OSD menu. If you know what they are, please say.

Some settings don't show up in any code at all: sniper magnification and colour, the stopwatch, aspect control, OLED anti-flicker, and the custom proximity distance.

## Firmware update

The update from MCM107 to MCM108 (December 2026) was done with ASUS's own One Key Update tool from the support page, over the USB-B upstream cable. It took about 4 minutes. The monitor has to be on, otherwise its USB hub isn't there and the tool finds nothing. Nothing in this repo flashes anything, use ASUS's tool and don't cut power or unplug the cable while it runs.

The update puts the monitor back to factory settings on its own, so the All Reset step from ASUS's guide was skipped. That includes Adaptive-Sync, which comes back on (`FD` 0x0001), and the power LED, which is now off by default. For the first minutes after the update, `E3`, `E4`, `E5`, `E7`, `EA` and `FA` read 254. They were back to normal a bit later, before Adaptive-Sync was changed.

Save every code before the update and write them back afterwards. From MCM107 to MCM108, brightness, colour preset, RGB gain and volume didn't hold on the first pass and went back to factory a few seconds later. A second pass a minute later stuck.

The order to try is Adaptive-Sync off first, then the rest (not tested yet). Toggling it blanks the panel for a few seconds, and like the GameVisual mode it can pull other settings with it. Then read everything back and compare with what you saved. If you use Adaptive-Sync, turn it back on last, in the monitor's own menu: the agent here only turns it off.

## Other models

ASUS's tool doesn't list supported models, and the DLL has no per-model table: the codes are shared across the range and each monitor exposes a subset in its capability string. So most of this should carry over to other ASUS OLED gaming monitors with the same menus (OLED Care, GamePlus, Aura), like the ROG Strix XG27AQDMG, XG27ACDNG and XG27UCDMG, or the ROG Swift PG27AQDP, PG27UCDM, PG32UCDM, PG34WCDM and PG49WCD.

Only one match confirmed so far: the PG49WCD uses the same `FD` 0x10 bit for pixel cleaning ([asus-pixel-cleaner](https://codeberg.org/beeb/asus-pixel-cleaner)). Everything else is only tested on one XG27AQWMG. On another model, read the capability string first and only write codes it lists. Reports from other models are welcome.

## Home Assistant

Home Assistant controls the monitor over MQTT. A small PowerShell agent ([windows-agent](windows-agent)) runs in the Windows user session and dumps all codes every 15 s to a `state.json`. A Python bridge ([bridge](bridge)) on a Linux machine reads that file over SSH, publishes MQTT discovery entities, and sends commands back as empty files that the agent checks against the capability string before writing. Firmware updates are checked once a day against ASUS's public support API (`GetPDBIOS`) and show up as an update entity.

Any writable code in the table can be added the same way: a row in `T` in the bridge, and the code in `$WRITABLE` in the agent. The OSD navigation (`EB`), for example, works fine as a row of buttons (open, arrows, OK, back, close), but it isn't included.

The screenshots show a dashboard in French. Main controls on top, everything else folded (screenshot at the top). Unfolded:

![The same dashboard unfolded: picture and colour settings, OLED Care, GamePlus, Aura, proximity sensor, sound, OSD and resets](screenshots/ecran-deplie.png)

The bridge in this repo publishes English names. [home-assistant/dashboard.yaml](home-assistant/dashboard.yaml) is an English dashboard for them, with built-in cards only: a page with the main controls, and a second one with every setting. It isn't the page of the screenshots, the layout is a bit different.

## Installation

The codes alone need no installation: load [vcp-codes.json](vcp-codes.json), or see [Writing a code](#writing-a-code).

For Home Assistant you need:

- a Windows PC with the monitor plugged in, DDC/CI on in the OSD, and the OpenSSH server (default cmd shell, key login)
- a Linux machine with Python 3.10 or newer and its `venv` module (`python3-venv` on Debian and Ubuntu)
- an MQTT broker, and the MQTT integration in Home Assistant

Two driver crashes were seen on the test PC, see [before you install](bridge/README.md#before-you-install).

1. Copy the `windows-agent` folder to the PC. In that folder, from PowerShell run as administrator by the user who sits at the monitor:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\install-agent.ps1 -Action install
   ```

2. On the Linux machine, check that `ssh user@pc` logs in without a prompt. The account has to be the agent's user or an administrator.
3. Still on the Linux machine:

   ```sh
   git clone https://github.com/Reznov6896/asus-xg27aqwmg-ddc ~/asus-xg27aqwmg-ddc
   cd ~/asus-xg27aqwmg-ddc
   python3 -m venv ~/.venvs/ddc-bridge
   ~/.venvs/ddc-bridge/bin/pip install -r bridge/requirements.txt
   cp bridge/config.example.env bridge/config.env
   chmod 600 bridge/config.env
   ```

4. Set `DDC_PC_SSH` and the MQTT login in `bridge/config.env`, then run a test. It prints what would be published and sends nothing:

   ```sh
   ~/.venvs/ddc-bridge/bin/python bridge/ddc_bridge.py test --config bridge/config.env
   ```

5. Start the service:

   ```sh
   mkdir -p ~/.config/systemd/user
   cp bridge/ddc-bridge.service ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now ddc-bridge
   loginctl enable-linger "$USER"
   ```

6. In Home Assistant, the monitor shows up as a `Monitor 1` device. For the dashboard, make a new one, open its raw configuration editor and paste [home-assistant/dashboard.yaml](home-assistant/dashboard.yaml).

The SSH key of an administrator account, the settings, what the agent refuses and how to remove it are in [bridge/README.md](bridge/README.md).

What changed between versions is in [CHANGELOG.md](CHANGELOG.md).

The checks workflow runs PSScriptAnalyzer and Pester tests on the agent (fake monitor, no hardware) under PowerShell 7 and Windows PowerShell 5.1, and ruff and pytest on the bridge.

Mapped with Claude Code: it read the DLL and wrote the agent and the bridge. The values were checked by hand on the screen, OSD setting by setting, except the five named at the top.

## License

MIT, see [LICENSE](LICENSE). ASUS's tool is under Apache 2.0. No file of it is in this repo.
