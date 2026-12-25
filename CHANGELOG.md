# Changelog

## 1.2.0

- `home-assistant/dashboard.yaml`: a dashboard for the entities of the bridge, in English, built-in cards only.

## 1.1.0

- The monitor no longer shows as unavailable when the PC's clock is more than a minute behind the server. The bridge now watches whether the agent keeps writing instead of comparing the two clocks. With a clock that is ahead, a stopped agent is noticed after a minute too.
- A replaced monitor gives its slot back. Before, the new one was ignored once all the slots were taken. A monitor Windows can't identify for a moment doesn't take a slot from another one.
- A refused MQTT password is logged, and a refused SSH key is reported as an error. Both looked like a PC that is off.
- `87` (sharpness, Vivid Pixel in the OSD) and `8A` (saturation) are now in the README and in `vcp-codes.json`. The bridge already used them.
- The bridge shows its version in Home Assistant.

Only the bridge changed, the Windows agent is the same as in 1.0.0. Update with `git pull`, then `systemctl --user restart ddc-bridge`.

## 1.0.0

- First release with code: Windows agent, MQTT bridge for Home Assistant, table of codes and `vcp-codes.json`.
