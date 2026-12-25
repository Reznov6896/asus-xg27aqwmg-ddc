# Changelog

## 1.2.0

- `home-assistant/dashboard.yaml`: a dashboard for the entities of the bridge, in English, built-in cards only.
- Table: `E4` (GamePlus timer) was wrong. The raw values are 0 to 5, not the number of seconds. The bridge already wrote the right ones.
- Table: raw values added for `14`, `72`, `E1`, `E3`, `E7`, `E8` and `E9`. They were only in the bridge.
- `vcp-codes.json` has a new format, with numbers, bit masks and read/write access in place of sentences. If you load it in a tool, that part needs an update. A test compares it, and the README, with the bridge.
- README: `E4` and `E7` haven't been switched on the monitor, and `C5` was read without an answer. The old page was wrong about that.
- README: two examples to write a code from PowerShell, one of them for a two-byte code (`DC`).
- A monitor without a serial number in its EDID showed up as available but refused every command. The agent gives it a name the commands accept now. For such a monitor, copy the new `ddc-agent.ps1` to the PC. For the others the name doesn't change and the agent already installed can stay as it is.
- The agent refuses to write `C5`, the monitor doesn't answer it. Nothing used it.
- README: the installation is a list of steps now. The details are in `bridge/README.md`, with the two AMD driver crashes seen on the test PC.

The agent and the bridge of this version were run in the tests, not with the monitor yet.

## 1.1.0

- The monitor no longer shows as unavailable when the PC's clock is more than a minute behind the server. The bridge now watches whether the agent keeps writing instead of comparing the two clocks. With a clock that is ahead, a stopped agent is noticed after a minute too.
- A replaced monitor gives its slot back. Before, the new one was ignored once all the slots were taken. A monitor Windows can't identify for a moment doesn't take a slot from another one.
- A refused MQTT password is logged, and a refused SSH key is reported as an error. Both looked like a PC that is off.
- `87` (sharpness, Vivid Pixel in the OSD) and `8A` (saturation) are now in the README and in `vcp-codes.json`. The bridge already used them.
- The bridge shows its version in Home Assistant.

Only the bridge changed, the Windows agent is the same as in 1.0.0. Update with `git pull`, then `systemctl --user restart ddc-bridge`.

## 1.0.0

- First release with code: Windows agent, MQTT bridge for Home Assistant, table of codes and `vcp-codes.json`.
