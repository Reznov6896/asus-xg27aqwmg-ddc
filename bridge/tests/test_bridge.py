"""Tests of the bridge that need no monitor, no PC and no MQTT broker."""
import json
import os
import re
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import ddc_bridge as b

AGENT = os.path.join(os.path.dirname(os.path.dirname(HERE)), "windows-agent", "ddc-agent.ps1")
SERIAL = "TEST0001"


def agent_source():
    with open(AGENT, encoding="ascii") as f:
        return f.read()


def agent_writable():
    m = re.search(r"\$WRITABLE = @\((.*?)\)", agent_source(), re.DOTALL)
    return {int(x, 16) for x in re.findall(r"0x([0-9A-Fa-f]{2})", m.group(1))}


def agent_order_re():
    m = re.search(r"\$f\.BaseName, '(.*?)'\)", agent_source())
    return re.compile(m.group(1))


@pytest.fixture
def bridge(tmp_path):
    cfg = b.load_config(environ={"DDC_PC_SSH": "user@192.0.2.10", "DDC_STATE_DIR": str(tmp_path)})
    br = b.Bridge(cfg)
    br.sent = []
    br.send = lambda names: br.sent.extend(names)
    br.sleep = lambda s: None
    return br


def with_monitor(br, codes, reachable=True, maker="AUS", model="ROG XG27AQWMG"):
    br.load_state({"timestamp": int(time.time()), "monitors": [
        {"serial": SERIAL, "reachable": reachable, "maker": maker, "model": model, "read_at": int(time.time()), "codes": codes}]})
    return br


def published(br, x="1"):
    return {uid: (comp, cfg) for comp, uid, cfg in br.configs(x) if cfg is not None}


def suffixes(br):
    return [n.split("_", 2)[2] for n in br.sent]


# ---------- configuration ----------
def test_config_needs_pc(tmp_path):
    with pytest.raises(ValueError):
        b.load_config(environ={"DDC_STATE_DIR": str(tmp_path)})


def test_config_environment_wins_over_file(tmp_path):
    f = tmp_path / "c.env"
    f.write_text("DDC_PC_SSH=a@192.0.2.1\nMQTT_PORT=1884\nNOT_A_SETTING=x\n", encoding="utf-8")
    cfg = b.load_config(str(f), environ={"MQTT_PORT": "1999"})
    assert cfg["DDC_PC_SSH"] == "a@192.0.2.1"
    assert cfg["MQTT_PORT"] == "1999"
    assert "NOT_A_SETTING" not in cfg


def test_config_rejects_bad_number(tmp_path):
    with pytest.raises(ValueError):
        b.load_config(environ={"DDC_PC_SSH": "a@b", "DDC_SLOTS": "two"})


# ---------- firmware version = maximum of FF ----------
@pytest.mark.parametrize("ff, expected", [([32, 107], "MCM107"), ([32, 108], "MCM108"), ([32, 65535], "FF 32"), ([32], "FF 32")])
def test_firmware_is_the_maximum_of_ff(ff, expected):
    assert b.installed_firmware({"FF": ff}) == expected


def test_firmware_missing():
    assert b.installed_firmware({}) is None


def test_firmware_latest_defaults_to_installed(bridge):
    with_monitor(bridge, {"FF": [32, 108]})
    s = bridge.slot_state("1")
    assert (s["firmware_installed"], s["firmware_latest"], s["firmware"]) == ("MCM108", "MCM108", "MCM108")
    bridge.firmware["XG27AQWMG"] = {"version": "MCM109"}
    assert bridge.slot_state("1")["firmware_latest"] == "MCM109"


# ---------- decoding the codes ----------
def test_decode_bytes_and_bits(bridge):
    with_monitor(bridge, {
        "DC": [0x0107, 0xFFFF],      # low byte 7 = FPS, high byte 1 = sRGB
        "FC": [0x0081, 0xFFFF],      # power LED on, USB hub standby bit set (= hub off in standby)
        "FD": [0x2001, 0xFFFF],      # VRR on, external dimming on
        "E2": [0x0102, 0xFFFF],      # HDR on, Gaming HDR
        "AE": [14400, 0xFFFF],
        "F2": [0x0304, 0xFFFF],      # static, blue
        "ED": [0x0A02, 0xFFFF],      # 90 cm, 10 min
    })
    s = bridge.slot_state("1")
    assert s["game_visual"] == "FPS"
    assert s["color_space"] == "sRGB"
    assert s["power_led"] == "ON"
    assert s["usb_hub_standby"] == "OFF"
    assert s["vrr"] == "ON"
    assert s["external_dimming"] == "ON"
    assert s["panel_dimming"] == "OFF"
    assert s["hdr"] == "ON"
    assert s["hdr_mode"] == "Gaming HDR"
    assert s["refresh_received"] == 144.0
    assert (s["aura_mode"], s["aura_color"]) == ("Static", "Blue")
    assert (s["proximity"], s["proximity_delay"]) == ("90 cm", "10 min")


def test_decode_sdr_and_no_signal(bridge):
    with_monitor(bridge, {"E2": [0x0002, 0xFFFF], "AE": [0, 0xFFFF]})
    s = bridge.slot_state("1")
    assert s["hdr_mode"] == "SDR"
    assert s["hdr"] == "ON"            # non-zero word, as on the monitor
    assert s["refresh_received"] is None


def test_decode_locked_and_unknown_values(bridge):
    with_monitor(bridge, {"14": [216, 11], "E5": [254, 4], "60": [99, 18], "72": [1, 0xFFFF]})
    s = bridge.slot_state("1")
    assert s["color_temp"] == b.UNAVAILABLE
    assert s["shadow_boost"] == b.UNAVAILABLE
    assert s["input"] == "value 99"
    assert s["gamma"] is None


def test_unknown_codes_are_reported(bridge):
    with_monitor(bridge, {"FA": [2, 3], "FC": [0x0800, 0xFFFF]})
    s = bridge.slot_state("1")
    assert s["unknown_codes_attr"] == {"code_FA": 2, "code_FC_bit_0800": 1}


def test_empty_slot_has_all_keys(bridge):
    with_monitor(bridge, {})
    s = bridge.slot_state("2")
    assert s["serial"] is None and s["reachable"] == "OFF"


def test_stale_state_makes_monitor_unavailable(bridge):
    bridge.load_state({"timestamp": int(time.time()) - 3600, "monitors": [{"serial": SERIAL, "reachable": True, "codes": {}}]})
    assert bridge.available["1"] is False


def clock(monkeypatch, start=1_000_000.0):
    """Both clocks of this machine, moved by hand."""
    now = [start]
    monkeypatch.setattr(b.time, "time", lambda: now[0])
    monkeypatch.setattr(b.time, "monotonic", lambda: now[0])
    return now


def reading(br, stamp):
    br.load_state({"timestamp": int(stamp), "monitors": [{"serial": SERIAL, "reachable": True, "codes": {}}]})
    return br.available["1"]


@pytest.mark.parametrize("drift", [-7200, -90, 0, 90, 7200])
def test_clock_of_the_pc_can_be_off(bridge, monkeypatch, drift):
    now = clock(monkeypatch)
    reading(bridge, now[0] + drift)
    for _ in range(10):                      # the agent writes every 15 s
        now[0] += 15
        assert reading(bridge, now[0] + drift) is True
    stopped = now[0] + drift
    now[0] += b.FRESH - 1
    assert reading(bridge, stopped) is True
    now[0] += 1
    assert reading(bridge, stopped) is False
    now[0] += 3600
    assert reading(bridge, now[0] + drift) is True


@pytest.mark.parametrize("drift", [-3600, 3600])
def test_old_state_at_startup_is_not_fresh(bridge, monkeypatch, drift):
    now = clock(monkeypatch)
    old = now[0] + drift
    for _ in range(5):
        assert reading(bridge, old) is False
        now[0] += 10


# ---------- commands from Home Assistant ----------
@pytest.mark.parametrize("key, payload, expected", [
    ("brightness", "55", "10_55"),
    ("brightness", "54.6", "10_55"),
    ("game_visual", "FPS", "DC_L7"),
    ("color_space", "DCI-P3", "DC_H2"),
    ("aura_color", "Blue", "F2_H3"),
    ("osd_timeout", "30", "E9_L30"),
    ("power_led", "ON", "FC_b1_1"),
    ("mute", "OFF", "FC_b8_0"),
    ("usb_hub_standby", "ON", "FC_b80_0"),    # inverted bit
    ("usb_hub_standby", "OFF", "FC_b80_1"),
    ("external_dimming", "OFF", "FD_b2000_0"),
    ("pixel_cleaning", "PRESS", "FD_b10_1"),
    ("input_hdmi1", "PRESS", "60_17"),
    ("gameplus_position", "Position 3", "E8_3"),
])
def test_command_translation(bridge, key, payload, expected):
    with_monitor(bridge, {})
    bridge.execute(f"asus_ddc/1/{key}/set", payload)
    assert suffixes(bridge) == [expected]


def test_unavailable_option_writes_nothing(bridge):
    with_monitor(bridge, {})
    bridge.execute("asus_ddc/1/color_temp/set", b.UNAVAILABLE)
    assert bridge.sent == []


@pytest.mark.parametrize("topic", ["asus_ddc/1/vrr/set", "asus_ddc/1/hdr_mode/set", "asus_ddc/1/firmware/set",
                                   "asus_ddc/1/not_a_setting/set", "asus_ddc/9/brightness/set", "other/1/brightness/set"])
def test_refused_commands(bridge, topic):
    with_monitor(bridge, {})
    with pytest.raises(ValueError):
        bridge.execute(topic, "ON")
    assert bridge.sent == []


def test_no_command_to_an_unreachable_monitor(bridge):
    with_monitor(bridge, {}, reachable=False)
    with pytest.raises(RuntimeError):
        bridge.execute("asus_ddc/1/brightness/set", "50")
    assert bridge.sent == []


def test_malformed_order_is_refused(bridge):
    with pytest.raises(ValueError):
        bridge.new_order("bad serial", "10_5")
    with pytest.raises(ValueError):
        bridge.new_order(SERIAL, "10_123456")


# ---------- the bridge never asks the agent for more than it allows ----------
def written_codes():
    return {row[3] for row in b.T if row[1] in ("number", "select", "switch", "button")}


def test_every_written_code_is_writable_in_the_agent():
    assert written_codes() <= agent_writable()


def test_vrr_is_read_only_in_the_bridge():
    for key, comp, _name, code, _kind, par, _icon, _unit in b.T:
        if code == 0xFD and comp == "switch":
            assert not par & 0x0001, key
        if code == 0xFD and comp == "button":
            assert not par.startswith("b1_"), key
    assert 0x0001 not in b.PROFILE_BITS[0xFD]


def test_orders_match_the_agent_pattern(bridge):
    rx = agent_order_re()
    for suffix in ("10_55", "FC_b80_0", "FD_b2000_1", "F2_H3", "E9_L30", "EC_255"):
        assert rx.match(bridge.new_order(SERIAL, suffix))


# ---------- profiles ----------
def test_profile_round_trip(bridge):
    codes = {"DC": [0x0004, 0xFFFF], "10": [40, 100], "60": [15, 18], "D6": [5, 5], "FC": [0x0081, 0xFFFF],
             "FD": [0x0009, 0xFFFF], "E2": [0x0102, 0xFFFF]}
    with_monitor(bridge, codes)
    bridge.execute("asus_ddc/1/profile_save/set", "PRESS")
    assert bridge.profiles["1"]["codes"]["10"] == 40
    bridge.execute("asus_ddc/1/profile_load/set", "PRESS")
    s = suffixes(bridge)
    assert s[0] == "DC_4"                                      # picture mode first
    assert "10_40" in s
    assert "FC_b80_1" in s and "FC_b1_1" in s and "FD_b8_1" in s
    assert not any(x.startswith(("60_", "D6_", "04_", "08_", "EC_", "E2_")) for x in s)
    assert not any(x.startswith("FD_b1_") for x in s)          # never VRR


def test_empty_profile_is_refused(bridge):
    with_monitor(bridge, {})
    with pytest.raises(RuntimeError):
        bridge.execute("asus_ddc/1/profile_load/set", "PRESS")


# ---------- discovery ----------
def test_discovery_payloads(bridge):
    with_monitor(bridge, {"FF": [32, 108]})
    cfgs = bridge.configs("1")
    uids = [row[1] for row in cfgs]
    assert len(uids) == len(set(uids))
    by_uid = {uid: (comp, cfg) for comp, uid, cfg in cfgs}
    comp, cfg = by_uid["asus_ddc-1-brightness"]
    assert comp == "number" and cfg["command_topic"] == "asus_ddc/1/brightness/set"
    assert cfg["device"]["sw_version"] == "MCM108"
    comp, cfg = by_uid["asus_ddc-1-gameplus_position"]
    assert "state_topic" not in cfg and cfg["optimistic"] is True
    comp, cfg = by_uid["asus_ddc-1-firmware_update"]
    assert cfg["release_url"].endswith("/xg27aqwmg/helpdesk_bios/")
    assert by_uid["asus_ddc-1-color_temp"][1]["options"][-1] == b.UNAVAILABLE


def test_slot_assignment_is_kept(bridge):
    with_monitor(bridge, {})
    assert bridge.slot_of[SERIAL] == "1"
    again = b.Bridge(bridge.cfg)
    assert again.slot_of[SERIAL] == "1"


def listing(br, *serials):
    now = int(time.time())
    br.load_state({"timestamp": now, "monitors": [
        {"serial": s, "reachable": True, "maker": "AUS", "model": "ROG XG27AQWMG", "read_at": now, "codes": {}} for s in serials]})


def test_replaced_monitor_gives_its_slot_back(bridge):
    listing(bridge, "AAA", "BBB")
    bridge.slot_of["_shown"] = "Monitor 2"
    listing(bridge, "AAA", "CCC")
    assert bridge.slot_of == {"AAA": "1", "CCC": "2", "_shown": "Monitor 2"}
    assert bridge.monitors["2"]["serial"] == "CCC"
    assert b.Bridge(bridge.cfg).slot_of["CCC"] == "2"


def test_slot_is_kept_while_nothing_needs_it(bridge):
    listing(bridge, "AAA", "BBB")
    listing(bridge, "BBB")
    listing(bridge)
    listing(bridge, "BBB", "AAA")
    assert bridge.slot_of == {"AAA": "1", "BBB": "2"}


def no_serial_names():
    """The names the agent gives to a monitor without a serial number, read from its source."""
    names = {p + "DISPLAY1" for p in re.findall(r"'(NO-?SERIAL-?)' \+", agent_source())}
    assert names
    return names


def test_monitor_without_serial_takes_commands(bridge):
    for name in no_serial_names():
        listing(bridge, name)
        bridge.monitors["1"]["codes"] = {"10": [50, 100]}
        bridge.execute("asus_ddc/1/brightness/set", "55")
        assert agent_order_re().match(bridge.sent[-1])


def test_monitor_without_serial_keeps_its_slot_after_the_update(bridge):
    listing(bridge, "NO-SERIAL-DISPLAY1")               # agent before 1.2.0
    listing(bridge, "NOSERIALDISPLAY1")
    assert bridge.slot_of == {"NOSERIALDISPLAY1": "1"}
    assert b.Bridge(bridge.cfg).slot_of == {"NOSERIALDISPLAY1": "1"}


def test_monitor_without_identity_takes_no_slot(bridge):
    # Windows didn't give the EDID of BBB this time: same monitor, provisional name
    name = no_serial_names().pop()
    listing(bridge, "AAA", "BBB")
    listing(bridge, "AAA", name)
    listing(bridge, "AAA", name, "BBB")                 # the agent lists both until it restarts
    assert bridge.slot_of == {"AAA": "1", "BBB": "2"}
    assert bridge.monitors["2"]["serial"] == "BBB"


def test_extra_monitor_takes_no_slot_in_use(bridge):
    listing(bridge, "AAA", "BBB", "CCC")
    assert bridge.slot_of == {"AAA": "1", "BBB": "2"}


@pytest.mark.parametrize("code, v, expected", [(0xB6, 6, "OLED"), (0xC8, 5, "MStar"), (0xDF, 0x0202, "2.2 (raw 0x0202)"),
                                               (0x52, 0, "none"), (0x02, 2, "yes")])
def test_standard_codes(code, v, expected):
    assert b.read_standard(code, v) == expected


# ---------- the published table says the same thing as the bridge ----------
ROOT = os.path.dirname(os.path.dirname(HERE))
ONLY_IN_THE_TABLE = {0xEB}                           # OSD navigation: works, but the bridge has no entity for it


def bridge_table():
    """code -> {"values" | "low_byte" | "high_byte" | "bits": {raw: label}, "range" | "low_byte range"...: [min, max, step]}"""
    out = {}
    for _key, comp, name, code, kind, par, _icon, _unit in b.T:
        e = out.setdefault(code, {})
        where = {"L": "low_byte", "H": "high_byte", "hdr": "low_byte"}.get(kind, "values")
        if kind in ("b", "bi"):
            e.setdefault("bits", {})[par] = name + (" (1 = off)" if kind == "bi" else "")
        elif kind == "fixed" and par.startswith("b"):
            e.setdefault("bits", {})[int(par[1:].split("_")[0], 16)] = name
        elif kind == "fixed" and code != 0x60:       # the three input buttons repeat the list of inputs
            e.setdefault("values", {})[int(par)] = name
        elif isinstance(par, dict):
            e[where] = dict(par)
        elif comp == "switch":
            e[where] = {0: "Off", 1: "On"}
        elif comp == "number":
            e[where + " range"] = list(par)
    return out


def json_table():
    with open(os.path.join(ROOT, "vcp-codes.json"), encoding="utf-8") as f:
        data = json.load(f)
    return {int(code, 16): e for code, e in {**data["standard_codes"], **data["asus_codes"]}.items()}


def test_json_has_every_value_of_the_bridge():
    table = json_table()
    for code, expected in bridge_table().items():
        e = table[code]
        for where, wanted in expected.items():
            if where == "bits":                      # the table also names bits the bridge leaves alone
                got = {int(k, 16): v for k, v in e["bits"].items()}
                assert wanted.items() <= got.items(), hx_name(code)
            elif where.endswith(" range"):
                part = where.split()[0]
                assert (e if part == "values" else e[part])["range"] == wanted, hx_name(code)
            else:
                part = e if where == "values" else e[where]
                assert {int(k): v for k, v in part["values"].items()} == wanted, hx_name(code)


def test_json_access_matches_the_agent():
    can_write = {code for code, e in json_table().items() if "write" in e["access"]}
    assert written_codes() <= can_write
    assert can_write - ONLY_IN_THE_TABLE <= agent_writable()
    # the other way round: the agent writes nothing the page says can't be set
    page = repo_file("README.md")
    assert "`C5`" in page and "the agent refuses to write it" in page
    assert 0xC5 not in agent_writable()


def hx_name(code):
    return f"code {code:02X}"


def readme_pairs(text):
    """{raw: label} of a list such as `0 = off, 0x5000 = 1.8 (note)`"""
    text = re.sub(r"\([^)]*\)", "", text)
    pairs = re.findall(r"(0x[0-9A-F]+|\d+) = ([^,;|]+)", text)
    return {int(raw, 0): label.strip().lower().replace("colour", "color") for raw, label in pairs}


def test_readme_has_every_value_of_the_bridge():
    with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
        rows = {int(c, 16): cell for c, cell in re.findall(r"^\| `([0-9A-F]{2})` \| [^|]* \| (.*) \|$", f.read(), re.MULTILINE)}
    checked = 0
    for code, expected in bridge_table().items():
        for where, wanted in expected.items():
            if code not in rows or where.endswith(" range") or code in (0xE8, 0xEC):
                continue
            cell = rows[code]
            if where in ("low_byte", "high_byte"):
                cell = re.search(where.replace("_", " ") + r": ([^;]*)", cell)[1]
            got = readme_pairs(cell)
            for raw, label in wanted.items():
                if label == f"Crosshair {raw}":      # no name for it
                    assert str(raw) in cell
                else:
                    assert got.get(raw) == re.sub(r" \(.*", "", label).lower(), f"{hx_name(code)} value {raw}"
                checked += 1
    assert checked > 80
    assert {0x14, 0x60, 0x72, 0xDC} | {c for c in bridge_table() if c >= 0xE0} <= set(rows)


# ---------- retained commands, strict payloads ----------
def test_retained_command_is_ignored(bridge):
    bridge.handle_message("asus_ddc/1/factory_reset/set", "PRESS", True)
    assert bridge.cmd.empty()
    bridge.handle_message("asus_ddc/1/factory_reset/set", "PRESS", False)
    assert bridge.cmd.get_nowait() == ("asus_ddc/1/factory_reset/set", "PRESS")


def test_ha_restart_triggers_a_reading(bridge):
    bridge.handle_message("homeassistant/status", "online", True)
    assert bridge.cmd.get_nowait() == ("__read__", "")


@pytest.mark.parametrize("key", ["factory_reset", "pixel_cleaning", "input_hdmi1", "profile_load", "profile_save"])
@pytest.mark.parametrize("payload", ["", "ON", "press", "PRESS "])
def test_button_needs_exactly_press(bridge, key, payload):
    with_monitor(bridge, {"DC": [4, 0xFFFF]})
    with pytest.raises(ValueError):
        bridge.execute(f"asus_ddc/1/{key}/set", payload)
    assert bridge.sent == []


@pytest.mark.parametrize("key, payload", [("power_led", "1"), ("power_led", "on"), ("mute", ""),
                                          ("brightness", "101"), ("brightness", "-1"), ("brightness", "nan"),
                                          ("brightness", "inf"), ("brightness", "abc"), ("osd_timeout", "5")])
def test_bad_values_are_refused(bridge, key, payload):
    with_monitor(bridge, {})
    with pytest.raises(ValueError):
        bridge.execute(f"asus_ddc/1/{key}/set", payload)
    assert bridge.sent == []


# ---------- dangerous buttons ----------
def test_dangerous_buttons_are_disabled_by_default(bridge):
    with_monitor(bridge, {})
    cfgs = published(bridge)
    for key in ("factory_reset", "color_reset", "reset_mode", "reset_all_modes", "pixel_cleaning", "power_off"):
        cfg = cfgs[f"asus_ddc-1-{key}"][1]
        assert cfg["enabled_by_default"] is False, key
        assert cfg["entity_category"] == "config", key
    for key in ("power_on", "input_dp", "profile_load"):
        assert "enabled_by_default" not in cfgs[f"asus_ddc-1-{key}"][1], key


# ---------- other monitors: standard codes only ----------
ASUS_KEYS = ("game_visual", "color_space", "gamma", "shadow_boost", "aura_mode", "pixel_cleaning", "usb_hub_standby",
             "reset_mode", "firmware", "firmware_update", "hdr_mode", "hdr_adjustable")


@pytest.mark.parametrize("maker, model", [("DEL", "DELL U2720Q"), ("AUS", "VG27AQ"), ("", "ROG XG27AQWMG"), (None, "XG27AQWMG")])
def test_other_monitor_gets_standard_entities_only(bridge, maker, model):
    with_monitor(bridge, {"FF": [32, 108]}, maker=maker, model=model)
    cfgs = published(bridge)
    for key in ("brightness", "contrast", "color_temp", "volume", "input", "osd_language", "factory_reset", "panel_hours"):
        assert f"asus_ddc-1-{key}" in cfgs, key
    for key in ASUS_KEYS:
        assert f"asus_ddc-1-{key}" not in cfgs, key
    removed = {uid for comp, uid, cfg in bridge.configs("1") if cfg is None}
    assert "asus_ddc-1-aura_mode" in removed
    assert "sw_version" not in cfgs["asus_ddc-1-brightness"][1]["device"]


def test_other_monitor_refuses_asus_commands(bridge):
    with_monitor(bridge, {}, maker="DEL", model="DELL U2720Q")
    for key, payload in (("aura_mode", "Static"), ("usb_hub_standby", "ON"), ("pixel_cleaning", "PRESS"), ("game_visual", "FPS")):
        with pytest.raises(ValueError):
            bridge.execute(f"asus_ddc/1/{key}/set", payload)
    bridge.execute("asus_ddc/1/brightness/set", "40")
    assert suffixes(bridge) == ["10_40"]


def test_other_monitor_profile_has_standard_codes_only(bridge):
    codes = {"DC": [0x0004, 0xFFFF], "10": [40, 100], "E5": [1, 4], "FC": [0x0081, 0xFFFF], "FD": [0x0009, 0xFFFF]}
    with_monitor(bridge, codes, maker="DEL", model="DELL U2720Q")
    bridge.execute("asus_ddc/1/profile_save/set", "PRESS")
    assert set(bridge.profiles["1"]["codes"]) == {"10"}
    bridge.profiles["1"]["codes"] = {"DC": 4, "10": 40, "E5": 1, "FC": 0x81, "FD": 9}   # e.g. saved from an ASUS
    bridge.execute("asus_ddc/1/profile_load/set", "PRESS")
    assert suffixes(bridge) == ["10_40"]


def test_allowed_models_setting(tmp_path):
    cfg = b.load_config(environ={"DDC_PC_SSH": "u@192.0.2.10", "DDC_STATE_DIR": str(tmp_path),
                                 "DDC_ALLOWED_MODELS": "xg27aqwmg,PG27UCDM"})
    br = b.Bridge(cfg)
    assert br.is_allowed({"maker": "AUS", "model": "ROG PG27UCDM"})
    assert not br.is_allowed({"maker": "AUS", "model": "VG27AQ"})


def test_slot_kind_survives_the_pc_being_off(bridge):
    with_monitor(bridge, {})
    bridge.load_state({"timestamp": 0, "monitors": []})
    assert "asus_ddc-1-aura_mode" in published(bridge)
    assert b.Bridge(bridge.cfg).kind("1") == "asus"


# ---------- documentation ----------
def repo_file(name):
    with open(os.path.join(os.path.dirname(os.path.dirname(HERE)), name), encoding="utf-8") as f:
        return f.read()


def test_every_code_of_the_bridge_is_documented():
    codes = json.loads(repo_file("vcp-codes.json"))
    listed = set(codes["standard_codes"]) | set(codes["asus_codes"])
    assert {b.hx(row[3]) for row in b.T} <= listed
    readme = repo_file("README.md")
    # six-axis saturation is written as a range
    assert not [c for c in listed if f"`{c}`" not in readme and c not in ("5A", "5B", "5C", "5D")]


def test_version_is_the_one_of_the_changelog():
    assert re.search(r"^## (\S+)", repo_file("CHANGELOG.md"), re.MULTILINE)[1] == b.VERSION


# ---------- failures that must not look normal ----------
@pytest.mark.parametrize("err, status", [
    ("user@192.0.2.10: Permission denied (publickey).", "error"),
    ("@" * 200 + "\nHost key verification failed.", "error"),
    ("ssh: connect to host 192.0.2.10 port 22: Connection timed out", "ok"),
])
def test_ssh_refused_is_an_error_pc_off_is_not(bridge, err, status):
    bridge.ssh = lambda command, timeout=25: (255, "", err)
    with pytest.raises(RuntimeError) as e:
        bridge.read_pc()
    assert bridge.pc_failure(e.value)[0] == status


def test_mqtt_refused_is_logged_and_nothing_is_published(bridge, monkeypatch, capsys):
    mqtt = pytest.importorskip("paho.mqtt.client")
    codes = pytest.importorskip("paho.mqtt.reasoncodes")
    packets = pytest.importorskip("paho.mqtt.packettypes")
    monkeypatch.setattr(mqtt.Client, "connect", lambda *a, **k: 0)
    monkeypatch.setattr(mqtt.Client, "loop_start", lambda *a, **k: 0)
    calls = []
    monkeypatch.setattr(mqtt.Client, "publish", lambda self, *a, **k: calls.append(a))
    monkeypatch.setattr(mqtt.Client, "subscribe", lambda self, *a, **k: calls.append(a))
    bridge.mqtt_start()
    code = lambda name: codes.ReasonCode(packets.PacketTypes.CONNACK, name)
    bridge.mq.on_connect(bridge.mq, None, None, code("Not authorized"), None)
    assert calls == []
    assert "refused" in bridge.last_error and "refused" in capsys.readouterr().err
    bridge.mq.on_connect(bridge.mq, None, None, code("Success"), None)
    assert calls


# ---------- dashboard ----------
def dashboard_entities():
    """entity -> the lines of its card, for every card of home-assistant/dashboard.yaml."""
    path = os.path.join(os.path.dirname(os.path.dirname(HERE)), "home-assistant", "dashboard.yaml")
    with open(path, encoding="utf-8") as f:
        cards = re.split(r"^ {10}- ", f.read(), flags=re.MULTILINE)
    return {m[1]: card for card in cards if (m := re.search(r"^ +entity: (\S+)$", card, re.MULTILINE))}


def test_dashboard_only_uses_entities_the_bridge_publishes(bridge):
    codes = {f"{row[3]:02X}": [0, 100] for row in b.T}
    ids = {cfg["default_entity_id"] for _, cfg in published(with_monitor(bridge, codes)).values()}
    cards = dashboard_entities()
    assert len(cards) > 50
    assert set(cards) <= ids, set(cards) - ids


def test_dashboard_asks_before_a_button_that_is_disabled_by_default():
    cards = dashboard_entities()
    for key in b.DANGEROUS:
        assert cards[f"button.monitor_1_{key}"].count("confirmation:") == 2, key  # the tile and its icon
