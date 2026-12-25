#!/usr/bin/env python3
"""MQTT bridge between the Windows DDC/CI agent (windows-agent/ddc-agent.ps1) and Home Assistant.

Every 10 s it reads the agent's state.json over SSH, translates the VCP codes of the ASUS ROG Strix XG27AQWMG
into Home Assistant entities (MQTT discovery), and passes commands from Home Assistant back to the agent as
empty files in its commands folder. The agent checks every command again against the monitor's capability
string before writing anything.

    ddc_bridge.py service [--config FILE]   run forever
    ddc_bridge.py test    [--config FILE]   one reading, prints what would be published, writes nothing

Settings come from environment variables, or from a KEY=VALUE file (see config.example.env).
"""
import argparse
import datetime
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.request

VERSION = "1.2.0"
DEFAULTS = {
    "DDC_PC_SSH": "",                          # user@host of the Windows PC (OpenSSH server, default cmd shell)
    "DDC_PC_DIR": "C:\\ProgramData\\ddc-agent",  # the agent's -DataDir
    "DDC_STATE_DIR": "~/.local/state/ddc-bridge",
    "MQTT_HOST": "127.0.0.1",
    "MQTT_PORT": "1883",
    "MQTT_USER": "",
    "MQTT_PASSWORD": "",
    "DDC_BASE_TOPIC": "asus_ddc",
    "DDC_DISCOVERY_PREFIX": "homeassistant",
    "DDC_SLOTS": "2",                          # how many monitors (Home Assistant devices "Monitor 1", "Monitor 2"...)
    "DDC_PROFILES": "5",
    "DDC_FIRMWARE_CHECK": "1",                 # 1 = ask ASUS's support API once a day for the latest firmware
    "DDC_ALLOWED_MODELS": "XG27AQWMG",         # ASUS models that get the ASUS table (comma separated); others: standard codes
}
PERIOD = 10              # s between two reads of state.json
FRESH = 60               # state.json not rewritten for this long: agent stopped, session closed or PC off
ASUS_PERIOD = 86400
ASUS_API = "https://www.asus.com/support/webapi/ProductV2/GetPDBIOS?website=global&model={}&pdid=&cpu="
ASUS_PAGE = "https://www.asus.com/supportonly/{}/helpdesk_bios/"
# same shape as the agent's regex: <seq>_<serial>_<code>_<value | bMASK_0/1 | H/L byte>
ORDER_RE = re.compile(r"^\d{1,16}_[A-Za-z0-9]{1,40}_[0-9A-F]{2}_(\d{1,5}|b[0-9A-F]{1,4}_[01]|[HL]\d{1,3})$")

# ---------- the table: one entry per setting or reading ----------
# kind: v = whole value, L / H = low / high byte, b = one bit (mask), bi = one bit, inverted,
#       fixed = button that writes a given value, write = write-only code (no state)
GAMEVISUAL = {1: "Cinema", 2: "Scenery", 4: "User", 5: "Racing", 6: "RTS/RPG", 7: "FPS", 8: "MOBA", 9: "Night Vision",
              10: "sRGB Cal"}
COLOR_SPACE = {0: "Wide gamut", 1: "sRGB", 2: "DCI-P3"}
HDR_MODES = {1: "Console HDR", 2: "Gaming HDR", 3: "Cinema HDR", 8: "DisplayHDR 500 True Black"}
COLOR_TEMP = {3: "4000 K", 4: "5000 K", 5: "6500 K", 6: "7500 K", 7: "8200 K", 8: "9300 K", 9: "10000 K", 11: "User"}
GAMMA = {0x5000: "1.8", 0x6400: "2.0", 0x7800: "2.2", 0x8C00: "2.4", 0xA000: "2.6"}
SHADOW_BOOST = {0: "Off", 1: "Level 1", 2: "Level 2", 3: "Level 3", 4: "Dynamic"}
REMINDER = {0: "Off", 2: "2 h", 4: "4 h", 8: "8 h"}
SCREEN_MOVE = {0: "Off", 1: "Light", 2: "Middle", 3: "Strong"}
CROSSHAIR = {0: "Off", 7: "Blue dot", 8: "Green dot", 9: "Blue target", 10: "Green target", 11: "Blue cross",
             12: "Green cross", 13: "Crosshair 13", 14: "Crosshair 14", 15: "Crosshair 15"}
TIMER = {0: "Off", 1: "30 s", 2: "40 s", 3: "50 s", 4: "60 s", 5: "90 s"}
FPS_COUNTER = {0: "Off", 1: "Number", 2: "Bar"}
POSITION = {i: f"Position {i}" for i in range(1, 9)}
AURA_MODE = {0: "Off", 1: "Aura Sync", 2: "Rainbow", 3: "Color cycle", 4: "Static", 5: "Breathing", 6: "Strobing"}
AURA_COLOR = {0: "None", 1: "Red", 2: "Green", 3: "Blue", 4: "Cyan", 5: "Magenta", 6: "Yellow"}
PROXIMITY = {0: "Off", 1: "120 cm", 2: "90 cm", 3: "60 cm", 255: "Custom"}
PROXIMITY_DELAY = {5: "5 min", 10: "10 min", 15: "15 min"}
INPUT = {15: "DisplayPort", 17: "HDMI 1", 18: "HDMI 2"}
LANGUAGE = {1: "Chinese (traditional)", 2: "English", 3: "French", 4: "German", 5: "Italian", 6: "Japanese", 7: "Korean",
            8: "Portuguese", 9: "Russian", 10: "Spanish", 12: "Turkish", 13: "Chinese (simplified)", 17: "Croatian",
            18: "Czech", 20: "Dutch", 26: "Hungarian", 30: "Polish", 31: "Romanian", 35: "Thai", 36: "Ukrainian",
            37: "Vietnamese", 38: "Persian", 39: "Indonesian"}
UNAVAILABLE = "Unavailable"
# only these can be LOCKED by the monitor (in sRGB Cal, colour temperature reads 216 and Shadow Boost 254)
LOCKABLE = {"color_temp", "shadow_boost", "game_visual"}
# codes whose meaning was mapped on the XG27AQWMG only: published for an allowed ASUS model, never for another monitor
ASUS_ONLY_LOW = {0x5F, 0x72, 0xC5, 0xDC}
# buttons that reset settings, start an OLED care cycle or turn the panel off: disabled until the user enables them
DANGEROUS = {"factory_reset", "color_reset", "reset_mode", "reset_all_modes", "pixel_cleaning", "power_off"}


def asus_only(code):
    return code >= 0xE0 or code in ASUS_ONLY_LOW


T = [
    # key, component, name, code, kind, parameter (options | (min, max, step) | mask | value), icon, unit
    ("brightness", "number", "Brightness", 0x10, "v", (0, 100, 1), "mdi:brightness-6", "%"),
    ("contrast", "number", "Contrast", 0x12, "v", (0, 100, 1), "mdi:contrast-box", "%"),
    ("game_visual", "select", "GameVisual mode", 0xDC, "L", GAMEVISUAL, "mdi:palette", None),
    ("color_space", "select", "Color space", 0xDC, "H", COLOR_SPACE, "mdi:palette-swatch-variant", None),
    ("color_temp", "select", "Color temperature", 0x14, "v", COLOR_TEMP, "mdi:thermometer", None),
    ("gamma", "select", "Gamma", 0x72, "v", GAMMA, "mdi:chart-bell-curve", None),
    ("vivid_pixel", "number", "Vivid Pixel", 0x87, "v", (0, 100, 10), "mdi:image-filter-center-focus", None),
    ("saturation", "number", "Saturation", 0x8A, "v", (0, 100, 1), "mdi:invert-colors", None),
    ("shadow_boost", "select", "Shadow Boost", 0xE5, "v", SHADOW_BOOST, "mdi:weather-night", None),
    ("red", "number", "Red", 0x16, "v", (0, 100, 1), "mdi:alpha-r-circle", None),
    ("green", "number", "Green", 0x18, "v", (0, 100, 1), "mdi:alpha-g-circle", None),
    ("blue", "number", "Blue", 0x1A, "v", (0, 100, 1), "mdi:alpha-b-circle", None),
    ("sat_red", "number", "Red saturation", 0x59, "v", (0, 100, 1), "mdi:circle", None),
    ("sat_yellow", "number", "Yellow saturation", 0x5A, "v", (0, 100, 1), "mdi:circle", None),
    ("sat_green", "number", "Green saturation", 0x5B, "v", (0, 100, 1), "mdi:circle", None),
    ("sat_cyan", "number", "Cyan saturation", 0x5C, "v", (0, 100, 1), "mdi:circle", None),
    ("sat_blue", "number", "Blue saturation", 0x5D, "v", (0, 100, 1), "mdi:circle", None),
    ("sat_magenta", "number", "Magenta saturation", 0x5E, "v", (0, 100, 1), "mdi:circle", None),
    # OLED care
    ("cleaning_reminder", "select", "Pixel cleaning reminder", 0xF8, "v", REMINDER, "mdi:bell-ring-outline", None),
    ("screen_move", "select", "Screen move", 0xF9, "v", SCREEN_MOVE, "mdi:arrow-all", None),
    ("panel_dimming", "switch", "Panel dimming", 0xFD, "b", 0x0008, "mdi:brightness-auto", None),
    ("external_dimming", "switch", "External dimming", 0xFD, "b", 0x2000, "mdi:border-outside", None),
    ("logo_detection", "switch", "Logo detection", 0xFD, "b", 0x0020, "mdi:watermark", None),
    ("uniform_brightness", "switch", "Uniform brightness", 0xFD, "b", 0x0040, "mdi:brightness-percent", None),
    ("pixel_cleaning", "button", "Start pixel cleaning", 0xFD, "fixed", "b10_1", "mdi:auto-fix", None),
    # GamePlus
    ("crosshair", "select", "Crosshair", 0xE3, "v", CROSSHAIR, "mdi:crosshairs", None),
    ("timer", "select", "Timer", 0xE4, "v", TIMER, "mdi:timer-outline", None),
    ("fps_counter", "select", "FPS counter", 0xEA, "v", FPS_COUNTER, "mdi:speedometer", None),
    ("alignment", "switch", "Display alignment", 0xE7, "v", (0, 1), "mdi:grid", None),
    ("sniper", "switch", "Sniper", 0xFD, "b", 0x0004, "mdi:crosshairs-gps", None),
    ("gameplus_position", "select", "GamePlus position", 0xE8, "write", POSITION, "mdi:cursor-move", None),
    # Aura and proximity sensor
    ("aura_mode", "select", "Aura effect", 0xF2, "L", AURA_MODE, "mdi:led-strip-variant", None),
    ("aura_color", "select", "Aura color", 0xF2, "H", AURA_COLOR, "mdi:palette-outline", None),
    ("proximity", "select", "Proximity sensor", 0xED, "L", PROXIMITY, "mdi:account-eye", None),
    ("proximity_delay", "select", "Proximity sensor turn-off delay", 0xED, "H", PROXIMITY_DELAY, "mdi:timer-sand", None),
    # System
    ("input", "sensor", "Input", 0x60, "v", INPUT, "mdi:video-input-hdmi", None),
    ("input_dp", "button", "Input DisplayPort", 0x60, "fixed", "15", "mdi:video-input-component", None),
    ("input_hdmi1", "button", "Input HDMI 1", 0x60, "fixed", "17", "mdi:video-input-hdmi", None),
    ("input_hdmi2", "button", "Input HDMI 2", 0x60, "fixed", "18", "mdi:video-input-hdmi", None),
    ("auto_input", "switch", "Auto input detection", 0xFC, "b", 0x0010, "mdi:video-switch", None),
    ("usb_hub_standby", "switch", "USB hub in standby", 0xFC, "bi", 0x0080, "mdi:usb-port", None),
    ("volume", "number", "Headphone volume", 0x62, "v", (0, 100, 1), "mdi:headphones", "%"),
    ("mute", "switch", "Mute", 0xFC, "b", 0x0008, "mdi:volume-off", None),
    ("power_saving", "switch", "Power saving", 0xE1, "v", (0, 1), "mdi:leaf", None),
    ("power_led", "switch", "Power LED", 0xFC, "b", 0x0001, "mdi:led-on", None),
    ("power_key_lock", "switch", "Power key lock", 0xFC, "b", 0x0002, "mdi:power-plug-off", None),
    ("key_lock", "switch", "Key lock", 0xFC, "b", 0x0004, "mdi:lock", None),
    ("osd_language", "select", "OSD language", 0xCC, "v", LANGUAGE, "mdi:translate", None),
    ("osd_transparency", "number", "OSD transparency", 0xE9, "H", (0, 100, 20), "mdi:opacity", None),
    ("osd_timeout", "number", "OSD timeout", 0xE9, "L", (10, 120, 10), "mdi:timer-cog-outline", "s"),
    ("power_off", "button", "Turn off", 0xD6, "fixed", "5", "mdi:monitor-off", None),
    ("power_on", "button", "Turn on", 0xD6, "fixed", "1", "mdi:monitor", None),
    ("factory_reset", "button", "Factory reset", 0x04, "fixed", "1", "mdi:restore-alert", None),
    ("color_reset", "button", "Color reset", 0x08, "fixed", "1", "mdi:palette-swatch-outline", None),
    ("reset_mode", "button", "Reset current picture mode", 0xEC, "fixed", "1", "mdi:restore", None),
    ("reset_all_modes", "button", "Reset all picture modes", 0xEC, "fixed", "255", "mdi:restore", None),
    # Readings (read only)
    ("vrr", "binary_sensor", "Variable refresh rate", 0xFD, "b", 0x0001, "mdi:sync", None),
    ("hdr", "binary_sensor", "HDR", 0xE2, "nonzero", None, "mdi:hdr", None),
    ("hdr_mode", "sensor", "HDR mode", 0xE2, "hdr", HDR_MODES, "mdi:hdr", None),
    ("hdr_adjustable", "binary_sensor", "HDR adjustable", 0x5F, "nonzero", None, "mdi:tune", None),
    ("refresh_received", "sensor", "Refresh rate received", 0xAE, "hundredth", None, "mdi:sine-wave", "Hz"),
    ("osd_open", "binary_sensor", "OSD open", 0xCA, "equal", 2, "mdi:menu", None),
    ("panel_hours", "sensor", "Panel hours", 0xC0, "v", None, "mdi:timer-outline", "h"),
    ("firmware", "sensor", "Firmware", 0xFF, "v", None, "mdi:chip", None),
]
# what a profile saves and writes back (never the input, power, resets, VRR or pixel cleaning)
PROFILE_VALUES = [0x10, 0x12, 0x14, 0x16, 0x18, 0x1A, 0x59, 0x5A, 0x5B, 0x5C, 0x5D, 0x5E, 0x72, 0x87, 0x8A, 0x62, 0xCC,
                  0xE1, 0xE3, 0xE4, 0xE5, 0xE7, 0xE9, 0xEA, 0xED, 0xF2, 0xF8, 0xF9]
PROFILE_BITS = {0xFC: [0x0001, 0x0002, 0x0004, 0x0008, 0x0010, 0x0080], 0xFD: [0x0008, 0x0020, 0x0040, 0x2000]}
# values nobody has named yet (shown as is, read only)
UNKNOWN = [0xFA, 0xFB, 0xEE, 0xEF, 0xF0, 0x61]
UNKNOWN_BITS = {0xFC: [0x0800]}
# standard MCCS codes, common to all monitors (read only)
STANDARD = {0xB6: "Panel type", 0xC8: "Display controller", 0xC9: "Firmware level (MCCS)", 0xDF: "MCCS version",
            0xC6: "Application enable key", 0x52: "Last changed control", 0x02: "New control value"}
PANELS = {1: "CRT (shadow mask)", 2: "CRT (aperture grille)", 3: "LCD", 4: "LCoS", 5: "plasma", 6: "OLED", 7: "EL",
          8: "dynamic MEM", 9: "static MEM"}
CONTROLLERS = {1: "Conexant", 2: "Genesis", 3: "Macronix", 4: "IDT", 5: "MStar", 6: "Myson", 7: "Philips",
               8: "PixelWorks", 9: "Realtek", 10: "Sage", 11: "Silicon Image", 12: "SmartASIC", 13: "STMicroelectronics",
               14: "Topro", 15: "Trumpion", 16: "Welltrend", 17: "Samsung", 18: "Novatek", 19: "STK",
               20: "Silicon Optix", 21: "Texas Instruments", 22: "Analogix", 23: "Quantum Data", 24: "NXP",
               25: "Chrontel", 26: "Parade", 27: "THine", 28: "Trident", 29: "Micronas"}


def read_standard(code, v):
    """Value of a standard code, translated where the standard allows it (raw value otherwise)."""
    if code == 0xB6:
        return PANELS.get(v & 0xFF, f"unknown ({v})")
    if code == 0xC8:
        return CONTROLLERS.get(v & 0xFF, f"unknown ({v & 0xFF})")
    if code in (0xC9, 0xDF):
        return f"{(v >> 8) & 0xFF}.{v & 0xFF} (raw 0x{v:04X})"
    if code == 0x52:
        return "none" if v == 0 else f"code {v & 0xFF:02X}"
    if code == 0x02:
        return {1: "no", 2: "yes"}.get(v, str(v))
    return v


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + msg, file=sys.stderr, flush=True)


def read_env_file(path):
    d = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            d[k.strip()] = v.strip().strip('"').strip("'")
    return d


def load_config(path=None, environ=None):
    """Defaults, then the KEY=VALUE file, then the environment (the environment wins)."""
    environ = os.environ if environ is None else environ
    cfg = dict(DEFAULTS)
    if path:
        cfg.update({k: v for k, v in read_env_file(path).items() if k in DEFAULTS})
    cfg.update({k: environ[k] for k in DEFAULTS if k in environ})
    if not cfg["DDC_PC_SSH"]:
        raise ValueError("DDC_PC_SSH is not set (user@host of the Windows PC)")
    cfg["DDC_ALLOWED_MODELS"] = cfg["DDC_ALLOWED_MODELS"].upper()
    for k in ("MQTT_PORT", "DDC_SLOTS", "DDC_PROFILES"):
        if not cfg[k].isdigit() or int(cfg[k]) < 1:
            raise ValueError(f"{k} must be a positive number")
    cfg["DDC_STATE_DIR"] = os.path.expanduser(cfg["DDC_STATE_DIR"])
    return cfg


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def hx(code):
    return f"{code:02X}"


def short_model(m):
    """'ROG XG27AQWMG' -> 'XG27AQWMG' (the name ASUS uses in its support URLs)."""
    t = re.findall(r"[A-Z]{2}\d{2}[A-Z0-9]{2,}", (m or "").upper())
    return t[0] if t else None


def code_value(codes, code):
    v = codes.get(hx(code))
    return None if v is None else int(v[0])


def code_max(codes, code):
    v = codes.get(hx(code))
    return None if v is None or len(v) < 2 else int(v[1])


def installed_firmware(codes):
    """The firmware version is the MAXIMUM of FF, not its value: 32/107 on MCM107, 32/108 on MCM108."""
    mx = code_max(codes, 0xFF)
    if mx is not None and 100 <= mx <= 999:
        return f"MCM{mx:03d}"
    ff = code_value(codes, 0xFF)
    return None if ff is None else f"FF {ff}"


def asus_latest(model):
    """Latest firmware ASUS publishes for this model, or None."""
    r = urllib.request.Request(ASUS_API.format(model), headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(r, timeout=20) as rep:
        d = json.loads(rep.read())
    for o in ((d.get("Result") or {}).get("Obj") or []):
        for f in (o.get("Files") or []):
            v = (f.get("Version") or "").strip()
            if re.fullmatch(r"MCM\d{3}", v):
                return v
    return None


class Bridge:
    def __init__(self, cfg, dry_run=False):
        self.cfg = cfg
        self.dry_run = dry_run
        self.base = cfg["DDC_BASE_TOPIC"]
        self.disco = cfg["DDC_DISCOVERY_PREFIX"]
        self.pc = cfg["DDC_PC_SSH"]
        self.pc_dir = cfg["DDC_PC_DIR"]
        self.slots = tuple(str(i) for i in range(1, int(cfg["DDC_SLOTS"]) + 1))
        self.n_profiles = int(cfg["DDC_PROFILES"])
        d = cfg["DDC_STATE_DIR"]
        os.makedirs(d, exist_ok=True)
        self.f_slots = os.path.join(d, "slots.json")
        self.f_profiles = os.path.join(d, "profiles.json")
        self.f_firmware = os.path.join(d, "firmware.json")
        self.f_heartbeat = os.path.join(d, "heartbeat.json")
        self.f_kinds = os.path.join(d, "kinds.json")
        self.allowed_models = [m.strip() for m in cfg["DDC_ALLOWED_MODELS"].split(",") if m.strip()]
        # slot -> "asus" | "standard", kept while the PC is off so the ASUS entities don't disappear with it
        self.kinds = read_json(self.f_kinds, {})
        self.ssh_base = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "LogLevel=ERROR",
                         "-o", "ControlMaster=auto", "-o", "ControlPath=" + os.path.join(d, "ssh-control"),
                         "-o", "ControlPersist=300"]
        self.slot_of = read_json(self.f_slots, {})       # serial -> "1" | "2"; "_shown" -> "Monitor 1"
        self.profiles = read_json(self.f_profiles, {})
        for i in range(1, self.n_profiles + 1):
            p = self.profiles.setdefault(str(i), {})
            p.setdefault("name", "")
            p.setdefault("codes", None)
        self.chosen_profile = {x: "1" for x in self.slots}
        self.pc_state = None
        self.stamp = None                                # last timestamp read in state.json (clock of the PC)
        self.stamp_seen = None                           # when it changed, on the clock of this machine
        self.monitors = {}                               # slot -> monitor object from the agent
        self.available = {x: False for x in self.slots}
        self.cmd = queue.Queue()
        self.published = {}
        self.seq = 0
        self.last_error = None
        self.mq = None
        self.sleep = time.sleep
        self.firmware = read_json(self.f_firmware, {})   # short model -> {"version": "MCM108", "read": 1766000000}

    # ---------- firmware (ASUS) ----------
    def firmware_watch(self):
        """Separate thread: one ASUS lookup per day and per model seen; never blocks the main loop."""
        while True:
            allowed = [e for e in list(self.monitors.values()) if self.is_allowed(e)]
            for mod in sorted({short_model(e.get("model")) for e in allowed} - {None}):
                try:
                    v = asus_latest(mod)
                    if v:
                        self.firmware[mod] = {"version": v, "read": int(time.time())}
                        if not self.dry_run:
                            write_json(self.f_firmware, self.firmware)
                    else:
                        log(f"ASUS: no version found for {mod}")
                except Exception as ex:  # noqa: BLE001 - network or format error, try again tomorrow
                    log(f"ASUS unreachable for {mod}: {str(ex)[:120]}")
            time.sleep(ASUS_PERIOD if self.monitors else 60)

    def firmware_versions(self, e, codes):
        """(installed, latest); without an ASUS answer, latest = installed (no false alert)."""
        inst = installed_firmware(codes)
        if inst is None:
            return None, None
        latest = (self.firmware.get(short_model(e.get("model"))) or {}).get("version")
        return inst, latest or inst

    # ---------- the PC ----------
    def ssh(self, command, timeout=25):
        r = subprocess.run(self.ssh_base + [self.pc, command], capture_output=True, timeout=timeout, check=False)
        return r.returncode, r.stdout.decode("utf-8", errors="replace"), r.stderr.decode("utf-8", errors="replace")

    def read_pc(self):
        code, out, err = self.ssh(f'type "{self.pc_dir}\\state.json"')
        if code != 0:
            raise RuntimeError(f"PC unreachable or state.json missing (exit {code}) {err.strip()[-120:]}")
        return self.load_state(json.loads(out[out.find("{"):]))

    def is_fresh(self, stamp):
        """True while the agent keeps writing. The PC's clock can be minutes off, so its timestamp is only compared
        with this machine's clock on the very first reading; after that, what counts is that it changes."""
        now = time.monotonic()
        if stamp != self.stamp:
            first, self.stamp = self.stamp is None, stamp
            self.stamp_seen = now if not first or abs(time.time() - stamp) < FRESH else None
        return self.stamp_seen is not None and now - self.stamp_seen < FRESH

    def load_state(self, state):
        """Takes the agent's state.json, gives each monitor a slot (by serial), returns True if it is fresh."""
        self.pc_state = state
        fresh = self.is_fresh(int(state.get("timestamp", 0)))
        seen = {}
        for e in state.get("monitors", []):
            s = e.get("serial")
            if not s:
                continue
            old = s.replace("NOSERIAL", "NO-SERIAL-", 1)   # the name agents before 1.2.0 gave, keep its slot
            if s not in self.slot_of and old in self.slot_of:
                self.slot_of[s] = self.slot_of.pop(old)
                if not self.dry_run:
                    write_json(self.f_slots, self.slot_of)
            if s not in self.slot_of:
                free = [x for x in self.slots if x not in self.slot_of.values()]
                # NOSERIAL...: the agent couldn't read the EDID, it may be a monitor that already has a slot
                if not free and not s.startswith(("NO-SERIAL-", "NOSERIAL")):
                    # a monitor the agent no longer lists (replaced, unplugged) gives its slot back
                    listed = {m.get("serial") for m in state["monitors"]}
                    gone = [k for k, x in self.slot_of.items() if x in self.slots and k not in listed]
                    if gone:
                        free = [self.slot_of.pop(gone[0])]
                        log(f"monitor {gone[0]} is gone, slot {free[0]} is free again")
                if not free:
                    log(f"monitor {s} ignored: all {len(self.slots)} slots are taken")
                    continue
                self.slot_of[s] = free[0]
                if not self.dry_run:
                    write_json(self.f_slots, self.slot_of)
                log(f"monitor {s} put in slot {free[0]}")
            seen[self.slot_of[s]] = e
            kind = "asus" if self.is_allowed(e) else "standard"
            if self.kinds.get(self.slot_of[s]) != kind:
                self.kinds[self.slot_of[s]] = kind
                if not self.dry_run:
                    write_json(self.f_kinds, self.kinds)
        self.monitors = seen
        for x in self.slots:
            e = seen.get(x)
            self.available[x] = bool(fresh and e and e.get("reachable"))
        return fresh

    def is_allowed(self, e):
        """ASUS table only for a monitor that says it is ASUS (EDID maker AUS) and whose model is allowed."""
        model = (e.get("model") or "").upper()
        return e.get("maker") == "AUS" and any(m in model for m in self.allowed_models)

    def kind(self, x):
        return self.kinds.get(x, "standard")

    def session_open(self):
        # explorer.exe running = a Windows session is open (the scheduled task should have started the agent)
        try:
            code, out, _err = self.ssh('tasklist /FI "IMAGENAME eq explorer.exe" /NH', timeout=20)
            return code == 0 and "explorer.exe" in out.lower()
        except (OSError, subprocess.SubprocessError):
            return False

    def new_order(self, serial, suffix):
        self.seq += 1
        name = f"{int(time.time() * 1000) * 100 + self.seq % 100}_{serial}_{suffix}"
        if not ORDER_RE.match(name):
            raise ValueError("malformed command: " + name)
        return name

    def send(self, names):
        if not names:
            return
        if self.dry_run:
            print("commands (not sent): " + ", ".join(names))
            return
        cmd = " & ".join(f'type nul > "{self.pc_dir}\\commands\\{n}.cmd"' for n in names)
        code, _out, err = self.ssh(cmd, timeout=40)
        if code != 0:
            raise RuntimeError(f"commands refused (exit {code}) {err.strip()[:120]}")
        sent = ", ".join(n.split("_", 2)[2] for n in names)
        log(f"commands sent: {sent}")

    # ---------- published state ----------
    def slot_state(self, x):
        e = self.monitors.get(x)
        s = {}
        codes = (e or {}).get("codes") or {}
        for key, comp, name, code, kind, par, icon, unit in T:
            if comp == "button" or kind == "write":
                continue
            v = code_value(codes, code)
            if v is None:
                s[key] = None
                continue
            if kind == "L":
                v &= 0xFF
            elif kind == "H":
                v >>= 8
            if kind == "b":
                s[key] = "ON" if v & par else "OFF"
            elif kind == "bi":
                s[key] = "OFF" if v & par else "ON"
            elif kind == "hdr":
                s[key] = "SDR" if (v >> 8) == 0 else par.get(v & 0xFF, f"mode {v & 0xFF}")
            elif kind == "hundredth":
                s[key] = round(v / 100.0, 2) if v else None   # 0 = no signal
            elif kind == "nonzero":
                s[key] = "ON" if v else "OFF"
            elif kind == "equal":
                s[key] = "ON" if v == par else "OFF"
            elif comp == "switch":
                s[key] = "ON" if v else "OFF"
            elif comp in ("select", "sensor") and isinstance(par, dict):
                if comp == "select":
                    s[key] = par.get(v, UNAVAILABLE if key in LOCKABLE else None)
                else:
                    s[key] = par.get(v, f"value {v}")
            else:
                s[key] = v
        info = ("serial", "model", "manufactured", "connection", "resolution", "frequency", "read_ms",
                "firmware_installed", "firmware_latest", "firmware_page", "last_reading")
        if e:
            s["serial"] = e.get("serial")
            s["model"] = e.get("model")
            s["manufactured"] = e.get("manufactured")
            s["connection"] = e.get("connection")
            s["resolution"] = f"{e.get('width')} x {e.get('height')}" if e.get("width") else None
            s["frequency"] = e.get("frequency")
            s["read_ms"] = e.get("duration_ms")
            s["firmware_installed"], s["firmware_latest"] = self.firmware_versions(e, codes)
            if s["firmware_installed"]:
                s["firmware"] = s["firmware_installed"]
            mc = short_model(e.get("model"))
            s["firmware_page"] = ASUS_PAGE.format(mc.lower()) if mc else None
            t = int(e.get("read_at") or 0)
            s["last_reading"] = datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat() if t else None
        else:
            # empty slot: same keys set to None (otherwise HA logs every missing field every 10 s)
            for k in info:
                s[k] = None
        s["reachable"] = "ON" if self.available[x] else "OFF"
        unknown = {}
        for c in UNKNOWN:
            v = code_value(codes, c)
            if v is not None:
                unknown["code_" + hx(c)] = v
        for c, masks in UNKNOWN_BITS.items():
            v = code_value(codes, c)
            if v is not None:
                for m in masks:
                    unknown[f"code_{hx(c)}_bit_{m:04X}"] = 1 if v & m else 0
        s["unknown_codes"] = len(unknown)
        s["unknown_codes_attr"] = unknown
        std = {}
        for c, name in STANDARD.items():
            v = code_value(codes, c)
            if v is not None:
                std[f"{name} ({hx(c)})"] = read_standard(c, v)
        s["standard_codes"] = len(std)
        s["standard_codes_attr"] = std
        s["profile"] = self.profile_label(self.chosen_profile[x])
        s["profiles_attr"] = {k: {"name": p.get("name") or "(empty)", "saved": p.get("date"),
                                  "filled": bool(p.get("codes"))} for k, p in self.profiles.items()}
        return s

    def profile_label(self, k):
        p = self.profiles.get(k, {})
        label = p.get("name") or ("empty" if not p.get("codes") else "no name")
        return f"{k} - {label}"

    # ---------- discovery ----------
    def device(self, x):
        e = self.monitors.get(x) or {}
        maker = "ASUS" if e.get("maker") == "AUS" or (not e and self.kind(x) == "asus") else (e.get("maker") or "unknown")
        d = {"identifiers": [f"{self.base}-slot-{x}"], "name": "Monitor " + x, "manufacturer": maker,
             "model": e.get("model") or "waiting for a monitor"}
        if e.get("serial"):
            d["serial_number"] = e["serial"]
        fw = installed_firmware(e.get("codes") or {}) if self.kind(x) == "asus" else None
        if fw:
            d["sw_version"] = fw
        return d

    def entity(self, x, comp, key, name, extra=None, needs_monitor=True):
        uid = f"{self.base}-{x}-{key}"
        cfg = {"name": name, "unique_id": uid, "default_entity_id": f"{comp}.monitor_{x}_{key}",
               "device": self.device(x), "availability_mode": "all",
               "availability": [{"topic": self.base + "/status"}]
               + ([{"topic": f"{self.base}/{x}/available"}] if needs_monitor else [])}
        if comp != "button":
            cfg["state_topic"] = f"{self.base}/{x}/state"
            cfg["value_template"] = f"{{{{ value_json.{key} }}}}"
        if comp in ("number", "select", "switch", "button"):
            cfg["command_topic"] = f"{self.base}/{x}/{key}/set"
        if extra:
            cfg.update(extra)
        return comp, uid, cfg

    def configs(self, x):
        """Discovery configs; an entity this monitor must not have comes back with cfg None (= removed from HA)."""
        res = []
        asus = self.kind(x) == "asus"
        state_topic = f"{self.base}/{x}/state"
        for key, comp, name, code, kind, par, icon, unit in T:
            if asus_only(code) and not asus:
                res.append((comp, f"{self.base}-{x}-{key}", None))
                continue
            ex = {"icon": icon}
            if unit and comp in ("number", "sensor"):
                ex["unit_of_measurement"] = unit
            if comp == "number":
                ex.update({"min": par[0], "max": par[1], "step": par[2], "mode": "slider"})
            elif comp == "select":
                ex["options"] = list(par.values()) + ([UNAVAILABLE] if key in LOCKABLE else [])
                if kind == "write":
                    ex["optimistic"] = True
            elif comp == "button":
                ex["payload_press"] = "PRESS"
            if key in DANGEROUS:
                ex.update({"enabled_by_default": False, "entity_category": "config"})
            if key == "panel_hours":
                ex.update({"state_class": "total_increasing", "device_class": "duration"})
            comp_, uid, cfg = self.entity(x, comp, key, name, ex)
            if kind == "write":
                cfg.pop("state_topic", None)
                cfg.pop("value_template", None)
            res.append((comp_, uid, cfg))
        infos = [("serial", "Serial number", "mdi:barcode"), ("model", "Model", "mdi:monitor"),
                 ("manufactured", "Manufactured (year-week)", "mdi:calendar"), ("connection", "Connection", "mdi:cable-data"),
                 ("resolution", "PC resolution", "mdi:monitor-screenshot"), ("read_ms", "Reading time", "mdi:timer")]
        for key, name, icon in infos:
            ex = {"icon": icon, "entity_category": "diagnostic"}
            if key == "read_ms":
                ex["unit_of_measurement"] = "ms"
            res.append(self.entity(x, "sensor", key, name, ex))
        res.append(self.entity(x, "sensor", "frequency", "PC refresh rate", {"icon": "mdi:sine-wave", "unit_of_measurement": "Hz"}))
        res.append(self.entity(x, "sensor", "last_reading", "Last reading",
                               {"icon": "mdi:clock-check-outline", "device_class": "timestamp", "entity_category": "diagnostic"}))
        res.append(self.entity(x, "sensor", "unknown_codes", "Unknown codes",
                               {"icon": "mdi:help-circle-outline", "entity_category": "diagnostic",
                                "json_attributes_topic": state_topic,
                                "json_attributes_template": "{{ value_json.unknown_codes_attr | default({}) | tojson }}"}))
        upd = {"device_class": "firmware", "entity_category": "diagnostic",
               "value_template": "{{ value_json.firmware_installed }}",
               "latest_version_topic": state_topic,
               "latest_version_template": "{{ value_json.firmware_latest }}",
               "title": "Monitor firmware (ASUS)"}
        mc = short_model((self.monitors.get(x) or {}).get("model"))
        if mc:
            upd["release_url"] = ASUS_PAGE.format(mc.lower())
        if asus:
            res.append(self.entity(x, "update", "firmware_update", "Firmware", upd))
        else:
            res.append(("update", f"{self.base}-{x}-firmware_update", None))
        res.append(self.entity(x, "sensor", "standard_codes", "Standard codes",
                               {"icon": "mdi:book-open-variant", "entity_category": "diagnostic",
                                "json_attributes_topic": state_topic,
                                "json_attributes_template": "{{ value_json.standard_codes_attr | default({}) | tojson }}"}))
        res.append(self.entity(x, "binary_sensor", "reachable", "Monitor reachable",
                               {"icon": "mdi:lan-connect", "device_class": "connectivity"}, needs_monitor=False))
        res.append(self.entity(x, "select", "profile", "Profile",
                               {"icon": "mdi:account-cog",
                                "options": [self.profile_label(str(i)) for i in range(1, self.n_profiles + 1)],
                                "json_attributes_topic": state_topic,
                                "json_attributes_template": "{{ value_json.profiles_attr | default({}) | tojson }}"}))
        res.append(self.entity(x, "button", "profile_load", "Load profile", {"icon": "mdi:upload", "payload_press": "PRESS"}))
        res.append(self.entity(x, "button", "profile_save", "Save to profile", {"icon": "mdi:content-save", "payload_press": "PRESS"}))
        return res

    def global_config(self):
        dev = {"identifiers": [self.base + "-bridge"], "name": "DDC bridge", "manufacturer": "asus-xg27aqwmg-ddc",
               "model": "MQTT bridge", "sw_version": VERSION}
        cfg = {"name": "Monitor shown", "unique_id": self.base + "-shown", "default_entity_id": "select.ddc_monitor_shown",
               "device": dev, "availability_topic": self.base + "/status", "state_topic": self.base + "/shown",
               "command_topic": self.base + "/shown/set", "options": [f"Monitor {x}" for x in self.slots],
               "icon": "mdi:monitor-multiple"}
        return [("select", self.base + "-shown", cfg)]

    # ---------- commands from HA ----------
    def execute(self, topic, val):
        if topic == self.base + "/shown/set":
            if val in [f"Monitor {x}" for x in self.slots]:
                self.slot_of["_shown"] = val
                write_json(self.f_slots, self.slot_of)
                self.mq.publish(self.base + "/shown", val, retain=True)
            return
        m = re.match(rf"^{re.escape(self.base)}/(\d+)/([a-z0-9_]+)/set$", topic)
        if not m or m.group(1) not in self.slots:
            raise ValueError("unknown topic")
        x, key = m.group(1), m.group(2)
        row = next((t for t in T if t[0] == key), None)
        if (key in ("profile_load", "profile_save") or (row and row[1] == "button")) and val != "PRESS":
            raise ValueError(f"button {key} needs PRESS, got {val[:20]!r}")
        if row and asus_only(row[3]) and self.kind(x) != "asus":
            raise ValueError(f"{key} is only for an allowed ASUS model")
        if key == "profile":
            for i in range(1, self.n_profiles + 1):
                if val == self.profile_label(str(i)):
                    self.chosen_profile[x] = str(i)
            return
        e = self.monitors.get(x)
        if not e or not self.available[x]:
            raise RuntimeError(f"monitor {x} unavailable")
        serial = e["serial"]
        if key == "profile_load":
            self.load_profile(x, serial)
            return
        if key == "profile_save":
            self.save_profile(x)
            return
        if not row:
            raise ValueError("unknown setting: " + key)
        key, comp, _name, code, kind, par, _icon, _unit = row
        if comp in ("sensor", "binary_sensor"):
            raise ValueError("read only: " + key)
        if comp == "button":
            self.send([self.new_order(serial, f"{hx(code)}_{par}")])
            return
        if comp == "select":
            inv = {v: k for k, v in par.items()}
            if val not in inv:
                return                      # "Unavailable": nothing to write
            n = inv[val]
        elif comp == "switch":
            if val not in ("ON", "OFF"):
                raise ValueError(f"{key} takes ON or OFF, got {val[:20]!r}")
            n = 1 if val == "ON" else 0
        else:
            try:
                f = float(val)
            except ValueError:
                raise ValueError(f"{key} takes a number, got {val[:20]!r}") from None
            if not par[0] <= f <= par[1]:      # also refuses nan and inf
                raise ValueError(f"{key} must be between {par[0]} and {par[1]}, got {val[:20]!r}")
            n = round(f)
        if kind == "b":
            suf = f"b{par:X}_{n}"
        elif kind == "bi":
            suf = f"b{par:X}_{1 - n}"
        elif kind in ("H", "L"):
            suf = f"{kind}{n}"
        else:
            suf = str(n)
        self.send([self.new_order(serial, f"{hx(code)}_{suf}")])

    def load_profile(self, x, serial):
        k = self.chosen_profile[x]
        p = self.profiles.get(k) or {}
        codes = p.get("codes")
        if not codes:
            raise RuntimeError(f"profile {k} is empty")
        asus = self.kind(x) == "asus"
        dc = codes.get(hx(0xDC)) if asus else None
        if dc is not None:
            self.send([self.new_order(serial, f"DC_{int(dc)}")])
            self.sleep(3)                   # the picture mode goes first, it brings its own settings with it
        names = []
        for c in PROFILE_VALUES:
            v = codes.get(hx(c))
            if v is not None and (asus or not asus_only(c)):
                names.append(self.new_order(serial, f"{hx(c)}_{int(v)}"))
        for c, masks in PROFILE_BITS.items():
            v = codes.get(hx(c))
            if v is None or not asus:
                continue
            for m in masks:
                names.append(self.new_order(serial, f"{hx(c)}_b{m:X}_{1 if int(v) & m else 0}"))
        self.send(names)
        log(f"profile {k} ({p.get('name')}) loaded on slot {x}: {len(names) + 1} commands")

    def save_profile(self, x):
        k = self.chosen_profile[x]
        e = self.monitors.get(x) or {}
        codes = e.get("codes") or {}
        asus = self.kind(x) == "asus"
        keep = {}
        for c in [0xDC] + PROFILE_VALUES + list(PROFILE_BITS):
            v = code_value(codes, c)
            if v is not None and (asus or not asus_only(c)):
                keep[hx(c)] = v
        if not keep or (asus and hx(0xDC) not in keep):
            raise RuntimeError("incomplete reading, profile not saved")
        p = self.profiles[k]
        p["codes"] = keep
        p["serial"] = e.get("serial")
        p["date"] = time.strftime("%Y-%m-%d %H:%M:%S")
        if not p.get("name"):
            p["name"] = f"Profile {k}"
        if not self.dry_run:
            write_json(self.f_profiles, self.profiles)
        log(f"profile {k} ({p['name']}) saved from slot {x}: {len(keep)} values")

    # ---------- MQTT ----------
    def mqtt_start(self):
        import paho.mqtt.client as mqtt
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=self.base + "-bridge")
        if self.cfg["MQTT_USER"]:
            c.username_pw_set(self.cfg["MQTT_USER"], self.cfg["MQTT_PASSWORD"])
        c.will_set(self.base + "/status", "offline", retain=True)

        def on_connect(cl, ud, flags, rc, props=None):
            if rc.is_failure:                            # wrong password, for example; paho tries again on its own
                self.last_error = f"{time.strftime('%Y-%m-%d %H:%M:%S')}: MQTT refused ({rc})"
                log(f"MQTT broker refused the connection: {rc}. Check MQTT_USER and MQTT_PASSWORD")
                return
            cl.subscribe(self.base + "/+/+/set")
            cl.subscribe(self.base + "/shown/set")
            cl.subscribe(self.disco + "/status")
            cl.publish(self.base + "/status", "online", retain=True)
            cl.publish(self.base + "/shown", self.slot_of.get("_shown", "Monitor 1"), retain=True)
            self.published.clear()
            self.cmd.put(("__read__", ""))

        def on_message(cl, ud, msg):
            self.handle_message(msg.topic, msg.payload.decode(errors="replace"), msg.retain)

        c.on_connect = on_connect
        c.on_message = on_message
        c.connect(self.cfg["MQTT_HOST"], int(self.cfg["MQTT_PORT"]), 60)
        c.loop_start()
        self.mq = c

    def handle_message(self, topic, payload, retain):
        if topic == self.disco + "/status":
            if payload == "online":
                self.published.clear()
                self.cmd.put(("__read__", ""))
            return
        if retain and topic.endswith("/set"):
            # a retained command would run again at every reconnect (a retained factory reset, for example)
            log(f"retained command ignored: {topic}")
            return
        self.cmd.put((topic, payload))

    def _config(self, t, cfg):
        payload = "" if cfg is None else json.dumps(cfg, ensure_ascii=False, sort_keys=True)
        if self.published.get(t) != payload:
            self.mq.publish(t, payload, retain=True)
            self.published[t] = payload

    def publish_all(self):
        for comp, uid, cfg in self.global_config():
            self._config(f"{self.disco}/{comp}/{uid}/config", cfg)
        for x in self.slots:
            for comp, uid, cfg in self.configs(x):
                self._config(f"{self.disco}/{comp}/{uid}/config", cfg)
            self.mq.publish(f"{self.base}/{x}/state", json.dumps(self.slot_state(x), ensure_ascii=False), retain=True)
            self.mq.publish(f"{self.base}/{x}/available", "online" if self.available[x] else "offline", retain=True)

    def heartbeat(self, status, msg):
        write_json(self.f_heartbeat, {"time": int(time.time()), "status": status, "message": msg,
                                      "monitors": sum(1 for x in self.slots if self.available[x]),
                                      "last_error": self.last_error})

    @staticmethod
    def pc_failure(e):
        """A PC that is off is normal. One that answers and refuses the SSH key is not."""
        if re.search(r"Permission denied|Host key verification failed", str(e)):
            return "error", f"SSH refused by the PC: {str(e)[-160:]}"
        return "ok", f"PC off or unreachable: {str(e)[:160]}"

    # ---------- loops ----------
    def test_once(self):
        fresh = self.read_pc()
        age = int(time.time()) - int(self.pc_state.get("timestamp", 0))
        print(f"state.json: {'fresh' if fresh else 'STALE'} (written {age} s ago by the PC's clock)")
        if not fresh:
            print("the agent is stopped, or the PC's clock is off (service mode copes with that)")
        print(f"slots: {json.dumps(self.slot_of, ensure_ascii=False)}")
        for x in self.slots:
            print(f"== slot {x}: {'available' if self.available[x] else 'unavailable'}")
            print(json.dumps(self.slot_state(x), ensure_ascii=False, indent=1))
            print(f"entities that would be published: {sum(1 for c in self.configs(x) if c[2] is not None)}")
        print("test: nothing published, nothing written")

    def service(self):
        self.mqtt_start()
        log("service started")
        if self.cfg["DDC_FIRMWARE_CHECK"] == "1":
            threading.Thread(target=self.firmware_watch, daemon=True).start()
        due = 0
        while True:
            try:
                top, val = self.cmd.get(timeout=max(0.3, due - time.time()))
            except queue.Empty:
                top = None
            if top and top != "__read__":
                try:
                    self.execute(top, val)
                    log(f"command {top} = {val[:40]}: done")
                except Exception as e:  # noqa: BLE001 - a bad command must not stop the service
                    self.last_error = f"{time.strftime('%Y-%m-%d %H:%M:%S')}: {top} ({e})"
                    log(f"command {top} = {val[:40]}: REFUSED ({e})")
                due = time.time() + 2          # quick reread so HA sees the effect
                continue
            if top == "__read__" or time.time() >= due:
                try:
                    fresh = self.read_pc()
                    self.publish_all()
                    n = sum(1 for x in self.slots if self.available[x])
                    if fresh:
                        self.heartbeat("ok", f"{n} monitor(s), read at {time.strftime('%H:%M:%S')}")
                    elif self.session_open():
                        self.heartbeat("error", "agent stopped while the session is open (state.json is stale)")
                    else:
                        self.heartbeat("ok", "Windows session closed: no agent, expected")
                except Exception as e:  # noqa: BLE001 - PC off, SSH or JSON error: retry at the next period
                    for x in self.slots:
                        self.available[x] = False
                    try:
                        for x in self.slots:
                            self.mq.publish(f"{self.base}/{x}/available", "offline", retain=True)
                    except Exception as ex:  # noqa: BLE001 - MQTT down, paho reconnects on its own
                        log(f"MQTT publish failed: {ex}")
                    self.heartbeat(*self.pc_failure(e))
                due = time.time() + PERIOD


def main(argv=None):
    ap = argparse.ArgumentParser(description="MQTT bridge between the Windows DDC/CI agent and Home Assistant")
    ap.add_argument("mode", choices=("service", "test"))
    ap.add_argument("--config", default=os.environ.get("DDC_CONFIG"), help="KEY=VALUE file (see config.example.env)")
    a = ap.parse_args(argv)
    try:
        cfg = load_config(a.config)
    except (OSError, ValueError) as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 1
    b = Bridge(cfg, dry_run=(a.mode == "test"))
    if a.mode == "test":
        b.test_once()
        return 0
    b.service()
    return 0


if __name__ == "__main__":
    sys.exit(main())
