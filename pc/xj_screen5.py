"""XJ Screen 5": the 800x480 dash (a Hosyond 7" DSI touchscreen). Three dash designs on the top
buttons: STANDARD (big round tach and coolant dials; page name "gauges"), BARS (the same readings as bar meters) and CLASSIC
(four round gauges in a row). RACE (shift-light strip, huge rpm) and TRAIL (coolant with a 10-minute
graph) are built but have no button (--page race / --page trail). Plus TUNE (16 values and the stored codes) and SETTINGS (alarm
temperatures, shift point, redline, low battery, low oil pressure, trans warning, brightness, night mode, start page; fan settings only
with FAN_CONTROL).

    python3 xj_screen5.py                     finds the Nano, shows the dash in a window
    python3 xj_screen5.py --fullscreen        fill the screen (the buggy's display)
    python3 xj_screen5.py --port DEMO         the simulated Jeep (idling, warming up)
    python3 xj_screen5.py --sweep             no hardware: sweeps every gauge, logs nothing
    python3 xj_screen5.py --page bars         start on another page (gauges, bars, race, trail, classic, tune, settings)

Same readings, alarm and log as xj_screen.py (the 1024x600 dash). Buttons along the top: STANDARD,
BARS, CLASSIC (the dash designs), CODES (opens TUNE; shows how many codes are stored), SETTINGS. AUX_RELAYS
can add buttons that switch relay channels for lights etc. (none now); FAN_CONTROL adds FANS. DONE on the settings page goes back.
Warnings are spelled out in a box mid-screen: LOW OIL PRESSURE (engine running, below the setting for
2 s; the screen flashes red), ENGINE OVERHEATING (coolant at the alarm setting), TRANS HOT / TRANS
OVERHEATING (at the setting / 20 °F above), LOW BATTERY (below the setting for 5 seconds), OIL / TRANS
SENSOR LOST (worked this drive, now unplugged) and PI RUNNING HOT / PI TOO HOT (the Pi's own chip at
75 / 80 °C). Oil pressure and trans temp come from senders on the Nano's A0 / A1 (Nano firmware 1.1,
docs/build-guide.pdf); without them those readings show -- and a grey NO SENSOR. IGNORE in the box mutes that warning for the IGNORE TIME setting (default 15 minutes;
a muted overheat also stops the red flash, and comes back early if coolant climbs 5 °F more). The Pi chip temperature shows on the settings page and is logged every 30 s to the drive
log's _pitemp.csv (time, °C, °F); a hot Pi is also written to _marks.csv.
Beeper (pc/buzzer.py, docs/build-guide.pdf): one short beep at startup, a click-beep for every screen button,
and beep-beep once a second while a warning box shows (IGNORE silences it along with the box).
Tap MARK or press M to mark the log. Keys: Space or the arrows step through the pages, Q or Esc quits.

Settings are changed on the screen with - and + (hold to repeat) and saved straight away to
screen5_settings.json next to this file, so they survive the ignition being switched off.
SENSORS on the settings page opens an on / off switch for each sensor (Dec 24, 2026). A sensor that is off shows OFF
everywhere and raises no warnings; the drive log keeps recording it. RPM has no switch: the oil alarm and the idle
shutdown use it to know the engine is running.
"""

import time as _t
def _since_boot():
    """Seconds since the kernel started (Linux); any steady clock elsewhere, Windows included."""
    if hasattr(_t, "clock_gettime"):
        return _t.clock_gettime(getattr(_t, "CLOCK_BOOTTIME", _t.CLOCK_MONOTONIC))
    return _t.monotonic()


_BOOT_T = {"python": _since_boot()}   # startup timing (Dec 12): seconds since the kernel started
import argparse
import glob
import json
import os
import time
from collections import deque

import xj_screen as xs  # sets up pygame quietly; shares the colors and helpers
from xj_screen import (AMBER, BG, BLUE, Dial, DIM, EDGE, GREEN, GREY, PANEL, RED, TRIM_MAX, TRIM_MIN, WHITE,
                       Readings, loop_state, num, panel, sweep_state, text, trim_pct, vacuum_inhg)
from xj_dash import Poller
from fan_control import FAN_PINS, FanControl, RelayOutputs
from buzzer import Buzzer
import radios

# Radiator fan control from the Pi. OFF (Dec 6): the fans stay manual, switched by a real
# thermostat controller and the override toggle; the dash only reads and warns. Set True to bring back
# the FANS button, the fan settings and the relay output.
FAN_CONTROL = False

pygame = xs.pygame

W, H = 800, 480
COLD = 160               # coolant bar is blue below this
PEAK_HOLD_S = 2.0        # the white tick on the rpm bar holds the highest rpm this long
HOLD_DELAY, HOLD_EVERY = 0.5, 0.12   # holding - or +: first repeat after, then every (seconds)
LOW_BATTERY_S = 5        # battery must stay low this long before its warning shows (not while cranking)
WARN_RECT = pygame.Rect(60, 128, 680, 224)
IGNORE_BTN = pygame.Rect(WARN_RECT.centerx - 150, WARN_RECT.y + 136, 300, 58)
REALERT_F = 5            # a muted overheat comes back early if coolant climbs this much more
# Oil pressure and trans temp come from senders wired to the Nano (pc/sensors.py, docs/build-guide.pdf).
RUNNING_RPM, RUNNING_FOR_S = 400, 3   # engine counted as running (oil pressure needs a moment to build)
# Idle shutdown (Dec 12, 2026): the dash is on a toggle switch, so if it's left on, the Pi shuts itself down after
# this long with the engine not running and no taps (the last minute shows a "tap to keep on" banner). Only on
# the Pi (framebuffer mode). XJ_IDLE_OFF_MIN overrides it (bench test); 0 turns it off.
def _idle_off_min():
    """Minutes: XJ_IDLE_OFF_MIN, else pc/idle_off_min.txt (for a bench test, no password needed), else 60."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "idle_off_min.txt")) as f:
            from_file = f.read().strip()
    except OSError:
        from_file = ""
    return float(os.environ.get("XJ_IDLE_OFF_MIN") or from_file or "60")


IDLE_OFF_MIN = _idle_off_min()
IDLE_WARN_S = 60
LOW_OIL_S = 2                         # oil must stay low this long before the alarm (no blips)
TRANS_RED_ABOVE = 20                  # trans turns red this far above TRANS WARNING
SENSOR_LOST_S = 5                     # a sender that worked this drive and then reads unplugged this long

# The Pi's own chip temperature (summer heat, sun on the pod). The Pi 4 starts slowing itself down at 80 °C.
PI_TEMP_FILE = "/sys/class/thermal/thermal_zone0/temp"   # millidegrees C; missing off the Pi
PI_WARN_C, PI_HOT_C = 75, 80     # amber warning, then red (the Pi is slowing down)
PI_READ_EVERY = 5                # seconds between readings
PI_LOG_EVERY = 30                # seconds between rows in the drive log's _pitemp.csv
PCM_FILE = "/run/xj-dash/pcm"    # touched while engine data comes in
PCM_TOUCH_EVERY = 5
DEBUG_EVENTS = os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".debug-events"))   # touch ~/buggy-dash/.debug-events: log taps to the journal

MARK_BTN = pygame.Rect(602, 366, 190, 106)      # BARS page
TUNE_MARK = pygame.Rect(652, 430, 140, 42)
PAGES = ["gauges", "bars", "tune", "settings", "race", "trail", "classic", "sensors"]
SENSORS_PAGE = 7         # opened from SETTINGS; DONE goes back there
# dash designs with a top button (page numbers in PAGES). RACE and TRAIL are built but have no button
# ; they open with --page race / --page trail. Add them here and to TOP to bring them back.
DASHES = [0, 1, 6]
TREND_S = 600            # TRAIL page: coolant graph covers the last 10 minutes
TREND_EVERY = 2          # one graph point every 2 seconds

# AUX buttons switch spare relay-board channels (lights etc.): tap = on / off, lit green while on, every
# load starts OFF when the dash starts. (label, BCM pin). Rename a button by changing its label, e.g. "LIGHTS".
# GPIO 5 (header pin 29) -> board IN1, GPIO 6 (pin 31) -> IN2: both are pulled high while the Pi boots, so an
# active-low board stays off until the dash takes over. Each load goes through its own fused automotive relay.
# No AUX buttons for now: add e.g. ("LIGHTS", 5) here to put one back on the top row.
AUX_RELAYS = []
if FAN_CONTROL:                      # the fans take GPIO 5 and the third button
    AUX_RELAYS = AUX_RELAYS[1:]
AUX_LABELS = [label for label, _ in AUX_RELAYS]
# top row: (label, page it opens or None)
# top row: (label, page it opens or None)
TOP = [("STANDARD", 0), ("BARS", 1), ("CLASSIC", 6)] + ([("FANS", None)] if FAN_CONTROL else []) \
    + [(label, None) for label in AUX_LABELS] + [("CODES", 2), ("SETTINGS", 3)]
_BTN_W = (784 - 8 * (len(TOP) - 1)) // len(TOP)
TOP_BTNS = [pygame.Rect(8 + i * (_BTN_W + 8), 4, _BTN_W, 34) for i in range(len(TOP))]
ALARM = pygame.Surface((W, H), pygame.SRCALPHA)
ALARM.fill((255, 0, 0, 125))
NIGHT = pygame.Surface((W, H), pygame.SRCALPHA)
NIGHT.fill((0, 0, 0, 130))


# ---------- settings ----------
class Setting:
    def __init__(self, key, label, hint, lo, hi, step, default, spec=None, words=None):
        self.key, self.label, self.hint = key, label, hint
        self.lo, self.hi, self.step, self.default = lo, hi, step, default
        self.spec, self.words = spec, words      # words: names for 0, 1, ... (on/off, page names)

    def show(self, v):
        return self.words[int(v)] if self.words else self.spec.format(v)


SETTINGS = [
    Setting("coolant_hot", "OVERHEAT ALARM", "°F: the whole screen flashes red", 200, 240, 1, xs.COOLANT_HOT, "{:.0f}"),
    Setting("coolant_warn", "COOLANT WARNING", "°F: coolant turns amber", 190, 239, 1, xs.COOLANT_WARN, "{:.0f}"),
    Setting("fan_on", "FANS ON AT", "°F: radiator fans switch on", 170, 230, 1, 200, "{:.0f}"),
    Setting("fan_off", "FANS OFF AT", "°F: and off again", 160, 228, 1, 190, "{:.0f}"),
    Setting("shift_at", "SHIFT POINT", "rpm: tach turns amber", 3000, 5000, 100, 4200, "{:,.0f}"),
    Setting("redline", "REDLINE", "rpm: red zone, flashes above", 4000, 6000, 100, xs.REDLINE, "{:,.0f}"),
    Setting("low_volts", "LOW BATTERY", "volts: battery turns amber", 11.5, 13.5, 0.1, xs.LOW_VOLTS, "{:.1f}"),
    Setting("low_oil", "LOW OIL PRESSURE", "psi: alarm below this, engine running", 5, 30, 1, 10, "{:.0f}"),
    Setting("trans_warn", "TRANS WARNING", "°F: trans amber here, red 20 above", 200, 280, 5, 230, "{:.0f}"),
    Setting("brightness", "BRIGHTNESS", "% backlight", 10, 100, 10, 100, "{:.0f}"),
    Setting("night", "NIGHT MODE", "dims the whole screen", 0, 1, 1, 0, words=["OFF", "ON"]),
    Setting("start_page", "START PAGE", "shown when the dash starts", 0, 2, 1, 0,
            words=["STANDARD", "BARS", "CLASSIC"]),
    Setting("mute_min", "IGNORE TIME", "minutes IGNORE mutes a warning", 5, 60, 5, 15, "{:.0f}"),
    Setting("fan_engine", "FANS WITH ENGINE", "fans on while the engine runs", 0, 1, 1, 1, words=["OFF", "ON"]),
]
FAN_KEYS = {"fan_on", "fan_off", "fan_engine"}
if not FAN_CONTROL:
    SETTINGS = [s for s in SETTINGS if s.key not in FAN_KEYS]
BY_KEY = {s.key: s for s in SETTINGS}
CFG = {s.key: s.default for s in SETTINGS}
TOGGLES = {s.key for s in SETTINGS if s.words}

# SENSORS page: (id saved in the settings, name, what it feeds, the readings it covers)
SENSORS = [
    ("oil", "OIL PRESSURE", "low oil pressure alarm", ("oil",)),
    ("trans", "TRANS TEMP", "trans hot alarm", ("trans",)),
    ("ect", "COOLANT TEMP", "OVERHEAT ALARM", ("ect", "ect_v")),
    ("bat", "BATTERY", "low battery warning", ("bat",)),
    ("o2", "O2 SENSOR", "O2 loop", ("o2",)),
    ("map", "MAP / VACUUM", "MAP and vacuum", ("map", "map_v", "vacuum")),
    ("iat", "INTAKE AIR", "intake air temp", ("iat",)),
    ("tps", "THROTTLE", "throttle volts", ("tps",)),
    ("trim", "LONG TRIM", "fuel trim", ("trim",)),
]
SENSOR_OF = {key: sid for sid, _, _, keys in SENSORS for key in keys}
ALARM_SENSORS = {"oil", "trans", "ect", "bat"}      # switching these off also silences a warning
CFG["sensors_off"] = []


def is_off(key):
    """True when the sensor behind this reading is switched off on the SENSORS page."""
    return SENSOR_OF.get(key) in CFG["sensors_off"]


class DashReadings(Readings):
    """The readings, minus the sensors switched off: those are always missing, so no value and no alarm."""

    def get(self, key, *args, **kwargs):
        return None if is_off(key) else super().get(key, *args, **kwargs)


def val(key, v, spec="{:.0f}"):
    return "OFF" if is_off(key) else num(v, spec)


def fix_settings(cfg):
    """Keep every value in range and on its step; the warning stays below the alarm, the shift point below redline."""
    for s in SETTINGS:
        try:
            v = float(cfg.get(s.key, s.default))
        except (TypeError, ValueError):
            v = s.default
        v = round(round((min(s.hi, max(s.lo, v)) - s.lo) / s.step) * s.step + s.lo, 1)
        cfg[s.key] = int(v) if float(s.step).is_integer() else v
    cfg["coolant_warn"] = min(cfg["coolant_warn"], cfg["coolant_hot"] - 1)
    cfg["shift_at"] = min(cfg["shift_at"], cfg["redline"] - 100)
    if FAN_CONTROL:
        cfg["fan_on"] = min(cfg["fan_on"], cfg["coolant_hot"] - 1)
        cfg["fan_off"] = min(cfg["fan_off"], cfg["fan_on"] - 2)
    return cfg


def load_settings(path):
    try:
        with open(path) as f:
            saved = json.load(f)
        if isinstance(saved, dict):
            CFG.update({k: v for k, v in saved.items() if k in BY_KEY})
            off = saved.get("sensors_off")
            CFG["sensors_off"] = [sid for sid, *_ in SENSORS if isinstance(off, list) and sid in off]
    except (OSError, ValueError):
        pass   # no file yet, or unreadable: keep the defaults
    fix_settings(CFG)


def save_settings(path):
    """Write to a temporary file, then swap it in, so a power cut mid-write can't leave half a file."""
    try:
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(CFG, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        pass


def change(key, direction):
    """One step of - (direction -1) or + (+1). Returns True if the value changed."""
    s = BY_KEY[key]
    before = dict(CFG)
    if key in TOGGLES:
        CFG[key] = (CFG[key] + 1) % len(s.words)
    else:
        CFG[key] = CFG[key] + direction * s.step
        if key == "coolant_warn" and CFG[key] >= CFG["coolant_hot"]:
            CFG[key] = before[key]           # the warning can't pass the alarm
        if key == "shift_at" and CFG[key] >= CFG["redline"]:
            CFG[key] = before[key]           # nor the shift point the redline
        if key == "fan_on" and CFG[key] >= CFG["coolant_hot"]:
            CFG[key] = before[key]           # fans come on before the alarm
        if key == "fan_off" and CFG[key] > CFG["fan_on"] - 2:
            CFG[key] = before[key]           # and go off a little below where they came on
    fix_settings(CFG)
    return CFG != before


def backlight_dirs():
    return sorted(glob.glob("/sys/class/backlight/*"))


def apply_brightness(pct):
    """Sets the screen backlight on a Raspberry Pi with a DSI screen. False where there's none (a Mac) or no permission."""
    for d in backlight_dirs():
        try:
            with open(os.path.join(d, "max_brightness")) as f:
                top = int(f.read().strip())
            with open(os.path.join(d, "brightness"), "w") as f:
                f.write(str(max(1, round(top * pct / 100))))
            return True
        except (OSError, ValueError):
            continue
    return False


# settings page layout: two columns of four, - on the left of each box, + on the right
SET_PITCH = 76 if len(SETTINGS) <= 10 else 63      # five rows fit tall boxes, six need short ones
SET_BOXES = [pygame.Rect(8 + (i % 2) * 396, 44 + (i // 2) * SET_PITCH, 388, SET_PITCH - 3) for i in range(len(SETTINGS))]
MINUS = [pygame.Rect(b.x + 6, b.y + 6, 76, b.h - 12) for b in SET_BOXES]
PLUS = [pygame.Rect(b.right - 82, b.y + 6, 76, b.h - 12) for b in SET_BOXES]
RESET_BTN = pygame.Rect(8, 424, 200, 48)
RADIO_BTNS = {"wifi": pygame.Rect(216, 424, 110, 48), "bluetooth": pygame.Rect(334, 424, 110, 48)}   # pc/radios.py
SENSORS_BTN = pygame.Rect(452, 424, 160, 48)
RADIO_NAMES = {"wifi": "WI-FI", "bluetooth": "BLUETOOTH"}
DONE_BTN = pygame.Rect(620, 424, 172, 48)
# sensors page: two columns of five, tap anywhere in a box to switch it
SENSOR_BOXES = [pygame.Rect(8 + (i % 2) * 396, 44 + (i // 2) * 75, 388, 70) for i in range(len(SENSORS) + 1)]


# ---------- drawing ----------
def dim(color, k=0.22):
    return tuple(int(c * k + 16) for c in color)


class BarMeter:
    """A segmented bar like an LED strip: big number on the left, bar and scale on the right."""

    def __init__(self, y, label, unit, lo, hi, segments, ticks, color_of, fmt=lambda v: str(int(v))):
        self.y, self.label, self.unit = y, label, unit
        self.lo, self.hi, self.segments, self.ticks = lo, hi, segments, ticks
        self.color_of, self.fmt = color_of, fmt
        self.bar = pygame.Rect(214, y + 10, 556, 50)
        self.shown = None

    def x_of(self, v):
        v = max(self.lo, min(self.hi, v))
        return self.bar.x + (v - self.lo) / (self.hi - self.lo) * self.bar.w

    def face(self, surf):
        """The parts that only change with the settings, drawn once."""
        panel(surf, pygame.Rect(8, self.y, 784, 96))
        text(surf, self.label, 16, GREY, topleft=(22, self.y + 8))
        text(surf, self.unit, 14, DIM, topleft=(22, self.y + 74))
        for v in self.ticks:
            x = self.x_of(v)
            pygame.draw.line(surf, GREY, (x, self.bar.bottom + 3), (x, self.bar.bottom + 9), 2)
            text(surf, self.fmt(v), 14, GREY, center=(x, self.bar.bottom + 20))

    def draw(self, surf, value, color, flash=False, peak=None):
        if value is not None:
            self.shown = value if self.shown is None else self.shown + (value - self.shown) * 0.4
        gap = 3
        seg_w = (self.bar.w - gap * (self.segments - 1)) / self.segments
        step = (self.hi - self.lo) / self.segments
        for i in range(self.segments):
            v = self.lo + (i + 0.5) * step
            seg_color = self.color_of(v)
            lit = self.shown is not None and v <= self.shown and not flash
            x = self.bar.x + i * (seg_w + gap)
            pygame.draw.rect(surf, seg_color if lit else dim(seg_color),
                             (round(x), self.bar.y, max(2, round(seg_w)), self.bar.h), border_radius=2)
        if peak is not None and self.shown is not None and peak > self.shown + step:
            x = self.x_of(peak)
            pygame.draw.rect(surf, WHITE, (round(x) - 2, self.bar.y - 4, 4, self.bar.h + 8), border_radius=2)
        text(surf, val("ect" if self.label == "COOLANT" else "rpm", value), 54, color, center=(112, self.y + 51))


def rpm_color(v):
    return RED if v >= CFG["redline"] else AMBER if v >= CFG["shift_at"] else GREEN


def ect_color(v):
    return RED if v >= CFG["coolant_hot"] else AMBER if v >= CFG["coolant_warn"] else GREEN if v >= COLD else BLUE


def coolant_text_color(ect):
    if ect is None:
        return WHITE
    return RED if ect >= CFG["coolant_hot"] else AMBER if ect >= CFG["coolant_warn"] else WHITE


def low_battery(bat):
    return bat is not None and bat < CFG["low_volts"]


def oil_low(oil, peaks):
    return oil is not None and peaks.get("running", False) and oil < CFG["low_oil"]


def oil_color(oil, peaks):
    return RED if oil_low(oil, peaks) else WHITE


def trans_color(t):
    if t is None:
        return WHITE
    return RED if t >= CFG["trans_warn"] + TRANS_RED_ABOVE else AMBER if t >= CFG["trans_warn"] else WHITE


def sensor_note(r, key):
    """'NO SENSOR' / 'SHORTED' when the Nano says so, else ''."""
    if is_off(key):
        return "OFF"
    info = r.state.get("sensors") or {}
    if not info or r.now - info.get("t", 0) > 3:
        return ""
    return info.get(key, "")


def note_color(note):
    """A shorted wire is red; NO SENSOR stays quiet grey (normal until the senders are fitted)."""
    return RED if note == "SHORTED" else GREY


def oil_cell(surf, rect, r, peaks):
    oil, note = r.get("oil", 3), sensor_note(r, "oil")
    low = oil_low(oil, peaks)
    edge = RED if low or note == "SHORTED" else EDGE
    cell(surf, rect, "OIL PRESSURE", val("oil", oil), "psi", RED if low else WHITE, edge,
         "LOW" if low else "" if is_off("oil") else note)


def trans_cell(surf, rect, r):
    t, note = r.get("trans", 3), sensor_note(r, "trans")
    color = trans_color(t)
    edge = color if color != WHITE else (RED if note == "SHORTED" else EDGE)
    cell(surf, rect, "TRANS TEMP", val("trans", t), "°F", color, edge, "" if is_off("trans") else note)


TACH = BarMeter(44, "RPM", "", 0, 6000, 48, range(0, 6001, 1000), rpm_color,
                fmt=lambda v: f"{int(v / 1000)}k" if v else "0")
ECT = BarMeter(148, "COOLANT", "", 100, 260, 32, range(100, 261, 20), ect_color)

CELLS = [pygame.Rect(8 + (i % 4) * 198, 252 + (i // 4) * 114, 190, 106) for i in range(8)]

# GAUGES page: two big dials like the 7" dash, O2 loop and MARK between them, five boxes below
TACH_DIAL = Dial(154, 188, 140, 0, 6000, 1000, 250, "RPM x1000", fmt=lambda v: int(v / 1000), nums=24)
ECT_DIAL = Dial(646, 188, 140, 100, 260, 20, 5, "COOLANT °F", fmt=int, nums=16)
O2_BOX = pygame.Rect(312, 44, 176, 116)
GAUGE_MARK = pygame.Rect(312, 168, 176, 170)
LOWER = [pygame.Rect(8 + i * 158, 350, 150, 122) for i in range(5)]


def background():
    surf = pygame.Surface((W, H))
    surf.fill(BG)
    for y in range(0, H, 4):
        pygame.draw.line(surf, (13, 14, 17), (0, y), (W, y))   # faint scan lines
    return surf


def build_backs():
    """Draw the fixed parts of each page; called again whenever a setting moves a zone or label."""
    TACH_DIAL.zones = [(CFG["shift_at"], CFG["redline"], AMBER), (CFG["redline"], 6000, RED)]
    ECT_DIAL.zones = [(CFG["coolant_warn"], CFG["coolant_hot"], AMBER), (CFG["coolant_hot"], 260, RED)]
    TACH.unit = f"redline {CFG['redline']:,}"
    ECT.unit = f"°F  alarm {CFG['coolant_hot']}"
    plain = background()
    dials, bars = plain.copy(), plain.copy()
    TACH_DIAL.face(dials)
    ECT_DIAL.face(dials)
    TACH.face(bars)
    ECT.face(bars)
    CL_TACH.zones = TACH_DIAL.zones
    CL_ECT.zones = ECT_DIAL.zones
    CL_BAT.zones = [(10, CFG["low_volts"], AMBER)]
    classic = plain.copy()
    CL_OIL.zones = [(0, CFG["low_oil"], RED)]
    for dial in (CL_TACH, CL_ECT, CL_BAT, CL_OIL):
        dial.face(classic)
    return [dials, bars, plain, plain, plain, plain, classic, plain]


def cell(surf, rect, label, value, unit="", color=WHITE, edge=EDGE, note=""):
    panel(surf, rect, edge)
    text(surf, label, 15, GREY, center=(rect.centerx, rect.y + rect.h * 0.16))
    text(surf, value, 42 if len(value) <= 5 else 32, color, center=(rect.centerx, rect.y + rect.h * 0.52))
    text(surf, note or unit, 13, edge if note else GREY, center=(rect.centerx, rect.y + rect.h * 0.84))


def small_readout(surf, center, label, value, color=WHITE):
    rect = pygame.Rect(0, 0, 132, 52)
    rect.center = center
    panel(surf, rect)
    text(surf, label, 12, GREY, center=(rect.centerx, rect.y + 13))
    text(surf, value, 24, color, center=(rect.centerx, rect.y + 35))


def mark_button(surf, rect, r, peaks, size=26):
    marked = r.now < peaks.get("marked", 0)
    panel(surf, rect, AMBER if marked else EDGE, (44, 36, 18) if marked else PANEL)
    text(surf, "MARKED" if marked else "MARK", size, AMBER if marked else WHITE,
         center=(rect.centerx, rect.centery - 10))
    text(surf, "tap to mark the log" if rect.w >= 150 else "tap to mark", 12, GREY,
         center=(rect.centerx, rect.centery + 26))


def button(surf, rect, label, size=18, lit=False, color=WHITE, edge=EDGE):
    panel(surf, rect, AMBER if lit else edge, (52, 60, 72) if lit else PANEL)
    text(surf, label, size, color, center=rect.center)


def draw_gauges(surf, r, peaks, blink):
    rpm, ect = r.get("rpm"), r.get("ect")
    TACH_DIAL.needle(surf, rpm)
    ECT_DIAL.needle(surf, ect)
    over = rpm is not None and rpm >= CFG["redline"]
    text(surf, num(rpm), 30, RED if over and blink else WHITE, center=(154, 248))
    text(surf, val("ect", ect), 34, coolant_text_color(ect), center=(646, 248))
    oil, trans = r.get("oil", 3), r.get("trans", 3)
    small_readout(surf, (154, 304), "OIL PRESSURE", (sensor_note(r, "oil") or num(oil) + " psi"),
                  note_color(sensor_note(r, "oil")) if sensor_note(r, "oil") else oil_color(oil, peaks))
    small_readout(surf, (646, 304), "TRANS TEMP", (sensor_note(r, "trans") or num(trans) + " °F"),
                  note_color(sensor_note(r, "trans")) if sensor_note(r, "trans") else trans_color(trans))

    panel(surf, O2_BOX)
    o2 = r.get("o2")
    loop, color = loop_state(r.now, o2, peaks)
    text(surf, "O2 LOOP", 13, GREY, center=(O2_BOX.centerx, O2_BOX.y + 20))
    text(surf, loop, 28, color, center=(O2_BOX.centerx, O2_BOX.y + 60))
    text(surf, val("o2", o2, "{:.2f} V"), 18, WHITE, center=(O2_BOX.centerx, O2_BOX.y + 96))
    mark_button(surf, GAUGE_MARK, r, peaks, 24)

    bat, mp = r.get("bat", 15), r.get("map")
    cell(surf, LOWER[0], "BATTERY", val("bat", bat, "{:.1f}"), "volts", AMBER if low_battery(bat) else WHITE)
    cell(surf, LOWER[1], "MAP", val("map", mp, "{:.1f}"), "psi")
    cell(surf, LOWER[2], "VACUUM", val("vacuum", vacuum_inhg(r), "{:.1f}"), "inHg")
    counts = r.get("trim", 15)
    at_limit = counts is not None and (counts <= TRIM_MIN or counts >= TRIM_MAX)
    cell(surf, LOWER[3], "LONG TRIM", val("trim", trim_pct(counts), "{:+.1f}"), "% fuel", RED if at_limit else WHITE,
         RED if at_limit else EDGE, "AT LIMIT" if at_limit else "")
    cell(surf, LOWER[4], "THROTTLE", val("tps", r.get("tps"), "{:.2f}"), "sensor volts")


def draw_bars(surf, r, peaks, blink):
    rpm, ect = r.get("rpm"), r.get("ect")
    over = rpm is not None and rpm >= CFG["redline"]
    TACH.draw(surf, rpm, RED if over else WHITE, flash=over and not blink, peak=peaks.get("rpm_hold"))
    ECT.draw(surf, ect, coolant_text_color(ect))

    oil_cell(surf, CELLS[0], r, peaks)
    trans_cell(surf, CELLS[1], r)
    bat = r.get("bat", 15)
    cell(surf, CELLS[2], "BATTERY", val("bat", bat, "{:.1f}"), "volts", AMBER if low_battery(bat) else WHITE)
    cell(surf, CELLS[3], "VACUUM", val("vacuum", vacuum_inhg(r), "{:.1f}"), "inHg")
    iat = r.get("iat", 15)
    cell(surf, CELLS[4], "INTAKE AIR", val("iat", iat), "°F", AMBER if iat is not None and iat >= 160 else WHITE)
    counts = r.get("trim", 15)
    at_limit = counts is not None and (counts <= TRIM_MIN or counts >= TRIM_MAX)
    cell(surf, CELLS[5], "LONG TRIM", val("trim", trim_pct(counts), "{:+.1f}"), "% fuel", RED if at_limit else WHITE,
         RED if at_limit else EDGE, "AT LIMIT" if at_limit else "")
    o2 = r.get("o2")
    loop, color = loop_state(r.now, o2, peaks)
    cell(surf, CELLS[6], "O2 LOOP", loop, val("o2", o2, "{:.2f} V"), color)

    mark_button(surf, MARK_BTN, r, peaks)


# ---------- RACE: shift-light strip, one huge rpm number, coolant and battery big ----------
SHIFT_STRIP = pygame.Rect(8, 44, 784, 56)
SHIFT_SEGS = 24
RACE_RPM = pygame.Rect(8, 108, 784, 226)
RACE_ECT = pygame.Rect(8, 342, 300, 130)
RACE_BAT = pygame.Rect(316, 342, 230, 130)
RACE_MARK = pygame.Rect(554, 342, 238, 130)


def draw_race(surf, r, peaks, blink):
    rpm, ect = r.get("rpm"), r.get("ect")
    panel(surf, SHIFT_STRIP)
    shift = rpm is not None and rpm >= CFG["shift_at"]
    over = rpm is not None and rpm >= CFG["redline"]
    gap = 4
    seg_w = (SHIFT_STRIP.w - 16 - gap * (SHIFT_SEGS - 1)) / SHIFT_SEGS
    start_rpm = 1000
    for i in range(SHIFT_SEGS):
        v = start_rpm + (i + 0.5) * (CFG["redline"] - start_rpm) / SHIFT_SEGS
        color = rpm_color(v) if v < CFG["redline"] else RED
        lit = rpm is not None and v <= rpm
        if shift and blink:                       # time to shift: the whole strip flashes
            color, lit = (RED if over else AMBER), True
        x = SHIFT_STRIP.x + 8 + i * (seg_w + gap)
        pygame.draw.rect(surf, color if lit else dim(color), (round(x), SHIFT_STRIP.y + 8, max(2, round(seg_w)),
                                                               SHIFT_STRIP.h - 16), border_radius=3)
    panel(surf, RACE_RPM, RED if over else EDGE)
    text(surf, "RPM", 18, GREY, topleft=(RACE_RPM.x + 16, RACE_RPM.y + 12))
    text(surf, f"shift {CFG['shift_at']:,}  ·  redline {CFG['redline']:,}", 14, DIM,
         topleft=(RACE_RPM.x + 16, RACE_RPM.bottom - 28))
    hold = peaks.get("rpm_hold")
    if hold:
        text(surf, f"peak {hold:,.0f}", 16, GREY, topleft=(RACE_RPM.right - 130, RACE_RPM.y + 12))
    color = RED if over and blink else AMBER if shift else WHITE
    text(surf, num(rpm), 190, color, center=(RACE_RPM.centerx, RACE_RPM.centery + 6))
    cell(surf, RACE_ECT, "COOLANT", val("ect", ect), "°F", coolant_text_color(ect),
         RED if ect is not None and ect >= CFG["coolant_hot"] else EDGE)
    bat = r.get("bat", 15)
    cell(surf, RACE_BAT, "BATTERY", val("bat", bat, "{:.1f}"), "volts", AMBER if low_battery(bat) else WHITE)
    mark_button(surf, RACE_MARK, r, peaks, 26)


# ---------- TRAIL: coolant first, with a 10-minute trend graph, cruising readings below ----------
TRAIL_ECT = pygame.Rect(8, 44, 250, 200)
TRAIL_GRAPH = pygame.Rect(266, 44, 526, 200)
TRAIL_LO, TRAIL_HI = 120, 250
TRAIL_MARK = CELLS[7]


def draw_trail(surf, r, peaks, blink, history):
    ect = r.get("ect")
    hot = ect is not None and ect >= CFG["coolant_hot"]
    panel(surf, TRAIL_ECT, RED if hot else EDGE)
    text(surf, "COOLANT °F", 16, GREY, center=(TRAIL_ECT.centerx, TRAIL_ECT.y + 22))
    text(surf, val("ect", ect), 96, coolant_text_color(ect), center=(TRAIL_ECT.centerx, TRAIL_ECT.y + 102))
    top = peaks.get("ect_max")
    text(surf, f"highest {top:.0f} °F" if top else "highest --", 15, GREY,
         center=(TRAIL_ECT.centerx, TRAIL_ECT.bottom - 26))

    g = TRAIL_GRAPH
    panel(surf, g)
    text(surf, "COOLANT, LAST 10 MINUTES", 14, GREY, topleft=(g.x + 14, g.y + 10))
    plot = pygame.Rect(g.x + 50, g.y + 34, g.w - 64, g.h - 54)

    def y_of(v):
        v = max(TRAIL_LO, min(TRAIL_HI, v))
        return plot.bottom - (v - TRAIL_LO) / (TRAIL_HI - TRAIL_LO) * plot.h

    for v in range(140, TRAIL_HI + 1, 40):
        y = y_of(v)
        pygame.draw.line(surf, (34, 38, 46), (plot.x, y), (plot.right, y))
        text(surf, str(v), 13, DIM, center=(plot.x - 22, y))
    for v, color in ((CFG["coolant_warn"], AMBER), (CFG["coolant_hot"], RED)):
        y = y_of(v)
        for x in range(plot.x, plot.right, 12):
            pygame.draw.line(surf, color, (x, y), (min(x + 6, plot.right), y), 2)
    text(surf, "-10 min", 12, DIM, topleft=(plot.x, plot.bottom + 4))
    text(surf, "now", 12, DIM, topleft=(plot.right - 24, plot.bottom + 4))
    if len(history) >= 2:
        pts = [(plot.right - (r.now - t) / TREND_S * plot.w, y_of(v)) for t, v in history]
        pts = [(max(plot.x, x), y) for x, y in pts]
        pygame.draw.lines(surf, coolant_text_color(ect) if ect is not None else WHITE, False, pts, 3)

    rpm = r.get("rpm")
    over = rpm is not None and rpm >= CFG["redline"]
    cell(surf, CELLS[0], "RPM", num(rpm), "", RED if over and blink else WHITE)
    bat = r.get("bat", 15)
    cell(surf, CELLS[1], "BATTERY", val("bat", bat, "{:.1f}"), "volts", AMBER if low_battery(bat) else WHITE)
    trans_cell(surf, CELLS[2], r)
    cell(surf, CELLS[3], "VACUUM", val("vacuum", vacuum_inhg(r), "{:.1f}"), "inHg")
    o2 = r.get("o2")
    loop, color = loop_state(r.now, o2, peaks)
    cell(surf, CELLS[4], "O2 LOOP", loop, val("o2", o2, "{:.2f} V"), color)
    counts = r.get("trim", 15)
    at_limit = counts is not None and (counts <= TRIM_MIN or counts >= TRIM_MAX)
    cell(surf, CELLS[5], "LONG TRIM", val("trim", trim_pct(counts), "{:+.1f}"), "% fuel", RED if at_limit else WHITE,
         RED if at_limit else EDGE, "AT LIMIT" if at_limit else "")
    oil_cell(surf, CELLS[6], r, peaks)
    mark_button(surf, TRAIL_MARK, r, peaks, 24)


# ---------- CLASSIC: four round gauges in a row like an old cluster, numbers below ----------
CL_TACH = Dial(102, 150, 92, 0, 6000, 1000, 500, "RPM x1000", fmt=lambda v: int(v / 1000), nums=16)
CL_ECT = Dial(301, 150, 92, 100, 260, 40, 10, "COOLANT °F", fmt=int, nums=14)
CL_BAT = Dial(500, 150, 92, 10, 16, 1, 0.5, "BATTERY V", fmt=int, nums=16)
CL_OIL = Dial(698, 150, 92, 0, 100, 20, 5, "OIL PSI", fmt=int, nums=16)
CL_CELLS = [pygame.Rect(8 + i * 198, 262, 190, 100) for i in range(4)]
CL_O2 = pygame.Rect(8, 370, 388, 102)
CL_MARK = pygame.Rect(404, 370, 388, 102)


def draw_classic(surf, r, peaks, blink):
    rpm, ect, bat, oil = r.get("rpm"), r.get("ect"), r.get("bat", 15), r.get("oil", 3)
    over = rpm is not None and rpm >= CFG["redline"]
    oil_shown = sensor_note(r, "oil") or num(oil)
    for dial, value, shown, color in ((CL_TACH, rpm, num(rpm), RED if over and blink else WHITE),
                                      (CL_ECT, ect, val("ect", ect), coolant_text_color(ect)),
                                      (CL_BAT, bat, val("bat", bat, "{:.1f}"), AMBER if low_battery(bat) else WHITE),
                                      (CL_OIL, oil, oil_shown,
                                       note_color(sensor_note(r, "oil")) if sensor_note(r, "oil") else oil_color(oil, peaks))):
        dial.needle(surf, value)
        text(surf, shown, 24 if len(shown) <= 5 else 16, color, center=(dial.cx, dial.cy + 56))
    trans_cell(surf, CL_CELLS[0], r)
    cell(surf, CL_CELLS[1], "VACUUM", val("vacuum", vacuum_inhg(r), "{:.1f}"), "inHg")
    iat = r.get("iat", 15)
    cell(surf, CL_CELLS[2], "INTAKE AIR", val("iat", iat), "°F", AMBER if iat is not None and iat >= 160 else WHITE)
    counts = r.get("trim", 15)
    at_limit = counts is not None and (counts <= TRIM_MIN or counts >= TRIM_MAX)
    cell(surf, CL_CELLS[3], "LONG TRIM", val("trim", trim_pct(counts), "{:+.1f}"), "% fuel", RED if at_limit else WHITE,
         RED if at_limit else EDGE, "AT LIMIT" if at_limit else "")
    o2 = r.get("o2")
    loop, color = loop_state(r.now, o2, peaks)
    cell(surf, CL_O2, "O2 LOOP", loop, val("o2", o2, "{:.2f} V"), color)
    mark_button(surf, CL_MARK, r, peaks, 24)


def draw_tune(surf, r, codes, peaks):
    for i, (label, key, spec, unit) in enumerate(xs.TUNE):
        rect = pygame.Rect(8 + (i % 4) * 198, 44 + (i // 4) * 96, 190, 90)
        panel(surf, rect)
        text(surf, label, 14, GREY, center=(rect.centerx, rect.y + 15))
        text(surf, val(key, r.get(key, 30), spec), 36, WHITE, center=(rect.centerx, rect.y + 48))
        text(surf, unit, 12, GREY, center=(rect.centerx, rect.y + 76))
    names = ", ".join(c["code"] for c in codes["list"]) if codes else "not read yet"
    text(surf, f"STORED CODES: {names or 'none'}", 16, GREY, topleft=(14, 442))
    marked = r.now < peaks.get("marked", 0)
    panel(surf, TUNE_MARK, AMBER if marked else EDGE)
    text(surf, "MARKED" if marked else "MARK", 18, AMBER if marked else WHITE, center=TUNE_MARK.center)


def draw_settings(surf, now, held, peaks, backlight, radio_state):
    for i, s in enumerate(SETTINGS):
        box = SET_BOXES[i]
        panel(surf, box)
        text(surf, s.label, 13, GREY, center=(box.centerx, box.y + box.h * 0.17))
        value = s.show(CFG[s.key])
        changed = CFG[s.key] != s.default
        text(surf, value, 28 if box.h > 64 else 24, AMBER if changed else WHITE, center=(box.centerx, box.y + box.h * 0.5))
        hint = s.hint
        if s.key == "brightness" and not backlight:
            hint = "only works on the Pi's screen"
        text(surf, hint, 11, GREY, center=(box.centerx, box.y + box.h * 0.83))
        if s.key in TOGGLES:
            button(surf, MINUS[i], "<", 30, lit=held == (s.key, -1))
            button(surf, PLUS[i], ">", 30, lit=held == (s.key, 1))
        else:
            button(surf, MINUS[i], "-", 40, lit=held == (s.key, -1))
            button(surf, PLUS[i], "+", 36, lit=held == (s.key, 1))
    pi_c = peaks.get("pi_c")
    if pi_c is None:
        pi_line, pi_color = "PI CHIP TEMPERATURE: only on the Pi", GREY
    else:
        pi_line = f"PI CHIP {pi_c:.0f} °C ({c_to_f(pi_c):.0f} °F)   ·   slows down at {PI_HOT_C} °C"
        pi_color = RED if pi_c >= PI_HOT_C else AMBER if pi_c >= PI_WARN_C else WHITE
    if len(SETTINGS) % 2:              # the empty slot beside the last setting
        last = SET_BOXES[-1]
        pi_rect = pygame.Rect(last.x + 396, last.y, last.w, last.h)
        panel(surf, pi_rect)
        text(surf, "PI CHIP", 13, GREY, center=(pi_rect.centerx, pi_rect.y + pi_rect.h * 0.17))
        text(surf, "only on the Pi" if pi_c is None else f"{pi_c:.0f} °C  ({c_to_f(pi_c):.0f} °F)",
             22 if pi_c is None else 28, pi_color, center=(pi_rect.centerx, pi_rect.y + pi_rect.h * 0.5))
        text(surf, f"slows itself down at {PI_HOT_C} °C", 11, GREY,
             center=(pi_rect.centerx, pi_rect.y + pi_rect.h * 0.83))
    else:
        pi_rect = pygame.Rect(8, SET_BOXES[-1].bottom + 10, 784, 44)
        if pi_rect.bottom <= RESET_BTN.y - 4:
            panel(surf, pi_rect)
            text(surf, pi_line, 18, pi_color, center=pi_rect.center)
    armed = now < peaks.get("reset_armed", 0)
    button(surf, RESET_BTN, "TAP AGAIN TO RESET" if armed else "RESET TO DEFAULTS", 14,
           color=AMBER if armed else WHITE, edge=AMBER if armed else EDGE)
    for kind, rect in RADIO_BTNS.items():     # Wi-Fi / Bluetooth: green when on; the Pi remembers them itself
        on = radio_state.get(kind)
        failed = now < peaks.get("radio_failed_" + kind, 0)
        pygame.draw.rect(surf, (18, 64, 36) if on else (24, 27, 32), rect, border_radius=8)
        pygame.draw.rect(surf, RED if failed else GREEN if on else EDGE, rect, 2, border_radius=8)
        text(surf, RADIO_NAMES[kind], 12, GREY if not on else WHITE, center=(rect.centerx, rect.y + 14))
        word = "NOT ALLOWED" if failed else "only on Pi" if on is None else "ON" if on else "OFF"
        text(surf, word, 18 if len(word) <= 3 else 13, RED if failed else WHITE if on else GREY,
             center=(rect.centerx, rect.y + 33))
    n = len(CFG["sensors_off"])
    button(surf, SENSORS_BTN, f"SENSORS: {n} OFF" if n else "SENSORS", 16, color=AMBER if n else WHITE,
           edge=AMBER if n else EDGE)
    button(surf, DONE_BTN, "DONE", 20)


def draw_sensors(surf):
    for (sid, name, feeds, _), box in zip(SENSORS, SENSOR_BOXES):
        off = sid in CFG["sensors_off"]
        panel(surf, box, AMBER if off else EDGE)
        text(surf, name, 20, GREY if off else WHITE, topleft=(box.x + 14, box.y + 12))
        hint = f"{feeds} is OFF" if off and sid in ALARM_SENSORS else feeds
        text(surf, hint, 13, (RED if sid in ALARM_SENSORS else GREY) if off else GREY, topleft=(box.x + 14, box.y + 42))
        pill = pygame.Rect(box.right - 104, box.y + 12, 90, box.h - 24)
        pygame.draw.rect(surf, (24, 27, 32) if off else (18, 64, 36), pill, border_radius=pill.h // 2)
        pygame.draw.rect(surf, AMBER if off else GREEN, pill, 2, border_radius=pill.h // 2)
        text(surf, "OFF" if off else "ON", 20, AMBER if off else WHITE, center=pill.center)
    note = SENSOR_BOXES[-1]
    text(surf, "RPM is always on: the alarms need it", 14, GREY, center=(note.centerx, note.centery - 11))
    text(surf, "Sensors that are off are still in the log", 14, GREY, center=(note.centerx, note.centery + 11))
    button(surf, DONE_BTN, "DONE", 20)


def switch_sensor(sid):
    """Flip one sensor. Returns True if it is now on."""
    off = set(CFG["sensors_off"]) ^ {sid}
    CFG["sensors_off"] = [k for k, *_ in SENSORS if k in off]
    forget_needles()
    return sid not in off


def forget_needles():
    """The needles and bars glide from the last value; clear it so a sensor switched off doesn't leave one standing."""
    ECT.shown = None
    for dial in (ECT_DIAL, CL_ECT, CL_BAT, CL_OIL):
        dial.shown = dial.lo


def draw_top(surf, page, codes, peaks, now, fans=None, fans_running=False, aux_on=()):
    for (label, target), rect in zip(TOP, TOP_BTNS):
        if label in AUX_LABELS:
            on = label in aux_on
            pygame.draw.rect(surf, (18, 64, 36) if on else (24, 27, 32), rect, border_radius=8)
            pygame.draw.rect(surf, GREEN if on else EDGE, rect, 2, border_radius=8)
            text(surf, f"{label} {'ON' if on else 'OFF'}", 15, WHITE if on else GREY, center=rect.center)
            continue
        if label == "FANS" and fans is not None:
            off = fans.mode == "OFF"
            pygame.draw.rect(surf, (18, 64, 36) if fans_running else (24, 27, 32), rect, border_radius=8)
            pygame.draw.rect(surf, AMBER if off else GREEN if fans_running else EDGE, rect, 2, border_radius=8)
            text(surf, f"FANS {fans.mode}", 15, AMBER if off else WHITE if fans_running else GREY, center=rect.center)
            continue
        active = target == page
        pressed = now < peaks.get("pressed", {}).get(label, 0)
        if label == "CODES" and codes:      # same look as the others, never amber; the count tells
            label = f"CODES {len(codes['list'])}"
        fill = (52, 60, 72) if active or pressed else (24, 27, 32)
        pygame.draw.rect(surf, fill, rect, border_radius=8)
        pygame.draw.rect(surf, BLUE if active else EDGE, rect, 2, border_radius=8)
        color = WHITE if active or pressed else (GREY if target is not None else DIM)
        text(surf, label, 15, color, center=rect.center)


def draw_status(surf, state, page):
    status = state["status"]
    if status != "live" and page not in (3, SENSORS_PAGE):
        words = {"connecting": "CONNECTING", "no_bridge": "NO NANO", "no_signal": "NO SIGNAL: IGNITION ON?"}
        rect = pygame.Rect(250, 230, 300, 30)
        panel(surf, rect, RED)
        text(surf, words.get(status, status.upper()), 16, WHITE, center=rect.center)
    if state["demo"] and page < 2:
        text(surf, "DEMO", 13, AMBER, center={0: (400, 344), 1: (160, 124)}[page])


def read_pi_temp():
    """Pi chip temperature in °C, or None when not on a Pi."""
    try:
        with open(PI_TEMP_FILE) as f:
            return int(f.read().strip()) / 1000
    except (OSError, ValueError):
        return None


def c_to_f(c):
    return c * 9 / 5 + 32


def log_pi_temp(poller, now, pi_c):
    """One row in <drive log>_pitemp.csv: time, °C, °F."""
    if not poller or not poller.marks_path or pi_c is None:
        return
    path = poller.marks_path[:-len("_marks.csv")] + "_pitemp.csv"
    try:
        new = not os.path.exists(path)
        with open(path, "a", encoding="utf-8") as f:
            if new:
                f.write("time,pi_c,pi_f\n")
            f.write(f"{time.strftime('%H:%M:%S', time.localtime(now))},{pi_c:.1f},{c_to_f(pi_c):.0f}\n")
    except OSError:
        pass


def active_warnings(r, peaks):
    """Warnings to spell out on screen, most serious first: (color, title, detail)."""
    out = []
    oil = r.get("oil", 3)
    if oil_low(oil, peaks):
        peaks.setdefault("oil_low_since", r.now)
        if r.now - peaks["oil_low_since"] >= LOW_OIL_S:
            out.append((RED, "LOW OIL PRESSURE", f"OIL {oil:.0f} PSI: STOP THE ENGINE"))
    else:
        peaks.pop("oil_low_since", None)
    ect = r.get("ect")
    if ect is not None and ect >= CFG["coolant_hot"]:
        out.append((RED, "ENGINE OVERHEATING", f"COOLANT {ect:.0f} °F"))
    trans = r.get("trans", 3)
    if trans is not None and trans >= CFG["trans_warn"] + TRANS_RED_ABOVE:
        out.append((RED, "TRANS OVERHEATING", f"TRANS {trans:.0f} °F: EASE OFF"))
    elif trans is not None and trans >= CFG["trans_warn"]:
        out.append((AMBER, "TRANS HOT", f"TRANS {trans:.0f} °F"))
    for key, name in (("oil", "OIL"), ("trans", "TRANS")):   # worked earlier this drive, now reads unplugged
        if is_off(key):
            peaks.get("lost_since", {}).pop(key, None)
            peaks.get("sensor_seen", set()).discard(key)
        elif r.get(key, 3) is not None:
            peaks.setdefault("sensor_seen", set()).add(key)
            peaks.get("lost_since", {}).pop(key, None)
        elif sensor_note(r, key) and key in peaks.get("sensor_seen", ()):
            since = peaks.setdefault("lost_since", {}).setdefault(key, r.now)
            if r.now - since >= SENSOR_LOST_S:
                out.append((AMBER, f"{name} SENSOR LOST", f"{sensor_note(r, key)}: CHECK THE WIRE"))
    bat = r.get("bat", 15)
    if low_battery(bat):
        peaks.setdefault("low_since", r.now)
        if r.now - peaks["low_since"] >= LOW_BATTERY_S:
            out.append((AMBER, "LOW BATTERY", f"{bat:.1f} VOLTS"))
    else:
        peaks.pop("low_since", None)
    pi_c = peaks.get("pi_c")
    if pi_c is not None and pi_c >= PI_HOT_C:
        out.append((RED, "PI TOO HOT, SLOWING", f"PI CHIP {pi_c:.0f} °C: SHADE IT"))
    elif pi_c is not None and pi_c >= PI_WARN_C:
        out.append((AMBER, "PI RUNNING HOT", f"PI CHIP {pi_c:.0f} °C ({c_to_f(pi_c):.0f} °F)"))
    return out


def muted(peaks, title, now):
    return now < peaks.get("hidden", {}).get(title, 0)


def draw_idle_banner(surf, left):
    """Last minute before the idle shutdown: tap anywhere to keep the dash on."""
    box = pygame.Rect(150, 400, 500, 64)
    pygame.draw.rect(surf, BG, box, border_radius=8)
    pygame.draw.rect(surf, AMBER, box, 3, border_radius=8)
    if left > 0:
        text(surf, f"NO ENGINE: TURNING OFF IN {left:.0f} s", 22, AMBER, center=(400, 422))
        text(surf, "TAP ANYWHERE TO KEEP IT ON", 15, WHITE, center=(400, 447))
    else:
        text(surf, "TURNING OFF", 24, AMBER, center=(400, 432))


def draw_warning(surf, warnings, peaks, now):
    """A big box in the middle naming the first warning not muted; returns the shown title or None."""
    showing = [w for w in warnings if not muted(peaks, w[1], now)]
    if not showing:
        return None
    color, title, detail = showing[0]
    pygame.draw.rect(surf, (22, 8, 8) if color == RED else (26, 20, 6), WARN_RECT, border_radius=14)
    pygame.draw.rect(surf, color, WARN_RECT, 5, border_radius=14)
    text(surf, title, 50, color, center=(WARN_RECT.centerx, WARN_RECT.y + 44))
    text(surf, detail, 40, WHITE, center=(WARN_RECT.centerx, WARN_RECT.y + 98))
    pressed = now < peaks.get("ignore_pressed", 0)
    panel(surf, IGNORE_BTN, color, (60, 60, 60) if pressed else (34, 34, 38))
    text(surf, f"IGNORE {CFG['mute_min']} MIN", 24, WHITE, center=IGNORE_BTN.center)
    more = [w[1] for w in showing[1:]]
    if more:
        text(surf, "ALSO: " + ", ".join(more), 13, GREY, center=(WARN_RECT.centerx, WARN_RECT.bottom - 14))
    return title


def sweep_values(t):
    """--sweep: xj_screen's moving values plus oil pressure and trans temp (no Nano needed)."""
    state = sweep_state(t, {"unsupported": []})
    wave = (state["values"]["rpm"] - 700) / 3900
    state["values"].update(oil=round(18 + wave * 42), trans=round(184 + wave * 30))
    state["stamp"].update(oil=time.time(), trans=time.time())
    return state


# ---------- main loop ----------
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default="auto", help="serial port, 'auto' (default) or DEMO")
    ap.add_argument("--speed-scale", type=float, default=1.0)
    ap.add_argument("--fullscreen", action="store_true")
    ap.add_argument("--fb", action="store_true",
                    help="draw through /dev/fb0 and read the touch chip directly (the Pi; see fbscreen.py)")
    ap.add_argument("--kms", action="store_true", help="on the Pi, draw the old way (KMSDRM) instead of /dev/fb0")
    ap.add_argument("--sweep", action="store_true", help="animate made-up values; no hardware, no log")
    ap.add_argument("--shot", metavar="PNG", help="save a picture of the screen after --after seconds and quit")
    ap.add_argument("--after", type=float, default=5.0)
    ap.add_argument("--page", choices=PAGES, help="page to start on (default: the START PAGE setting)")
    ap.add_argument("--settings", default=os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                       "screen5_settings.json"), help=argparse.SUPPRESS)
    _BOOT_T["imports"] = _since_boot()
    args = ap.parse_args()

    load_settings(args.settings)
    backlight = apply_brightness(CFG["brightness"])

    fb = None
    # Dec 11: KMS output stays blank on the DSI panel with kernel 6.18 (fbscreen.py). The dash service asks for
    # kmsdrm, so on the Pi that now means the framebuffer instead; --kms forces the old way to try a fixed kernel.
    if not args.kms and os.environ.get("SDL_VIDEODRIVER") == "kmsdrm" and os.access("/dev/fb0", os.W_OK):
        args.fb = True
    if args.fb:
        os.environ["SDL_VIDEODRIVER"] = "dummy"
    pygame.display.init()
    pygame.font.init()
    if args.fb:
        import fbscreen
        window = pygame.display.set_mode((W, H))
        fb = fbscreen.FbScreen()
        fb.boot_times = _BOOT_T
        print(f"drawing to /dev/fb0 ({fb.w}x{fb.h}, {fb.bpp} bit); touch: {getattr(fb.touch, 'path', 'none')}",
              flush=True)
    else:
        flags = pygame.FULLSCREEN | pygame.SCALED if args.fullscreen else pygame.RESIZABLE | pygame.SCALED
        window = pygame.display.set_mode((W, H), flags)
    pygame.display.set_caption('XJ Screen 5"')
    touch_as_click = pygame.display.get_driver().lower() == "kmsdrm"   # Pi with no desktop: no clicks from touch
    if args.fullscreen:
        pygame.mouse.set_visible(False)

    backs = build_backs()
    marks = [GAUGE_MARK, MARK_BTN, TUNE_MARK, None, RACE_MARK, TRAIL_MARK, CL_MARK, None]
    fans = FanControl(len(FAN_PINS)) if FAN_CONTROL else None
    relays = RelayOutputs(use_gpio=not args.sweep) if FAN_CONTROL else None   # --sweep never touches real relays
    aux = RelayOutputs(pins=[pin for _, pin in AUX_RELAYS], use_gpio=not args.sweep)
    aux_on = set()
    beeper = Buzzer(use_gpio=not args.sweep, sound=not args.shot)   # docs/build-guide.pdf

    poller = None
    if not args.sweep:
        poller = Poller(args.port, args.speed_scale)
        poller.start()

    page = PAGES.index(args.page) if args.page else DASHES[CFG["start_page"]]
    history = deque()                 # (time, coolant) for the TRAIL graph
    if args.sweep:                    # demo: a made-up 10-minute warm-up so the graph has something to show
        t0 = time.time()
        for i in range(TREND_S // TREND_EVERY):
            age = TREND_S - i * TREND_EVERY
            history.append((t0 - age, 150 + 50 * (1 - age / TREND_S) ** 0.6))
    peaks, clock, start = {}, pygame.time.Clock(), time.time()
    back = 0 if page in (3, SENSORS_PAGE) else page   # page DONE returns to
    held, next_repeat = None, 0.0     # the - or + being held down: (key, direction)
    shown_warning = None              # title of the warning box on screen, if any
    radio_state, radio_read_t = {}, 0.0   # Wi-Fi / Bluetooth on the settings page, re-read every 2 s
    running = True
    idle_since = time.monotonic()     # last tap or engine running (idle shutdown)
    powering_off = False
    beeper.startup()                  # one short beep: the dash is up
    if not args.sweep:
        radios.off_at_boot()          # Bluetooth starts off, Wi-Fi as it was; the settings page switches both

    def step(key, direction):
        nonlocal backs, backlight
        if change(key, direction):
            save_settings(args.settings)
            backs = build_backs()
            if key == "brightness":
                backlight = apply_brightness(CFG["brightness"])

    try:
        while running:
            marked = False
            now = time.time()
            if page == 3 and now - radio_read_t >= 2:
                radio_state = {kind: radios.state(kind) for kind in RADIO_BTNS}
                radio_read_t = now
            for event in pygame.event.get() + (fb.clicks(W, H) if fb else []):
                if touch_as_click and event.type in (pygame.FINGERDOWN, pygame.FINGERUP):
                    # straight-to-screen (KMSDRM) gives finger events only, no clicks: turn them into clicks
                    w, h = window.get_size()
                    event = pygame.event.Event(
                        pygame.MOUSEBUTTONDOWN if event.type == pygame.FINGERDOWN else pygame.MOUSEBUTTONUP,
                        pos=(min(w - 1, int(event.x * w)), min(h - 1, int(event.y * h))), button=1)
                if DEBUG_EVENTS and event.type not in (pygame.MOUSEMOTION, pygame.FINGERMOTION):
                    print("event", pygame.event.event_name(event.type), event.dict, flush=True)
                if event.type == pygame.QUIT:
                    running = False
                elif event.type == pygame.KEYDOWN:
                    if event.key in (pygame.K_q, pygame.K_ESCAPE):
                        running = False
                    elif event.key in (pygame.K_SPACE, pygame.K_RIGHT):   # keyboard only; the screen uses the buttons
                        page = (page + 1) % len(PAGES)
                    elif event.key == pygame.K_LEFT:
                        page = (page - 1) % len(PAGES)
                    elif event.key == pygame.K_m:
                        marked = True
                elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                    held = None
                elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:   # touch arrives as this too
                    pos = event.pos
                    idle_since = time.monotonic()
                    if shown_warning and WARN_RECT.collidepoint(pos):   # the box swallows taps under it
                        if IGNORE_BTN.collidepoint(pos):                  # mute this warning for IGNORE TIME
                            beeper.tap()
                            peaks.setdefault("hidden", {})[shown_warning] = now + CFG["mute_min"] * 60
                            peaks["ignore_pressed"] = now + 0.3
                            if shown_warning == "ENGINE OVERHEATING":
                                peaks["muted_ect"] = peaks.get("ect_now") or 0
                            if poller:
                                poller.mark(f"ignored {shown_warning} for {CFG['mute_min']} min")
                        continue
                    top_hit = False
                    for (label, target), rect in zip(TOP, TOP_BTNS):
                        if rect.collidepoint(pos):
                            top_hit = True
                            beeper.tap()
                            peaks.setdefault("pressed", {})[label] = now + 0.3
                            if label == "FANS" and fans:
                                mode = fans.next_mode()
                                if poller:
                                    poller.mark(f"fans mode {mode}")
                            elif target is not None:
                                if target == 3 and page not in (3, SENSORS_PAGE):
                                    back = page          # DONE returns here
                                page = target
                            elif label in AUX_LABELS:
                                aux_on ^= {label}
                                aux.set([name in aux_on for name in AUX_LABELS])
                                if poller:
                                    poller.mark(f"{label} {'ON' if label in aux_on else 'OFF'}")
                            break
                    if top_hit:
                        continue
                    if page == 3:
                        for i, s in enumerate(SETTINGS):
                            for direction, rect in ((-1, MINUS[i]), (1, PLUS[i])):
                                if rect.collidepoint(pos):
                                    beeper.tap()
                                    step(s.key, direction)
                                    if s.key not in TOGGLES:
                                        held, next_repeat = (s.key, direction), now + HOLD_DELAY
                        for kind, rect in RADIO_BTNS.items():
                            if rect.collidepoint(pos) and radio_state.get(kind) is not None:
                                beeper.tap()
                                if not radios.turn(kind, not radio_state[kind]):
                                    peaks["radio_failed_" + kind] = now + 3
                                radio_state[kind] = radios.state(kind)
                                if poller:
                                    poller.mark(f"{RADIO_NAMES[kind]} {'ON' if radio_state[kind] else 'OFF'}")
                        if SENSORS_BTN.collidepoint(pos):
                            beeper.tap()
                            page = SENSORS_PAGE
                        elif DONE_BTN.collidepoint(pos):
                            beeper.tap()
                            page = back
                        elif RESET_BTN.collidepoint(pos):
                            beeper.tap()
                            if now < peaks.get("reset_armed", 0):
                                CFG.update({s.key: s.default for s in SETTINGS}, sensors_off=[])
                                forget_needles()
                                save_settings(args.settings)
                                backs = build_backs()
                                backlight = apply_brightness(CFG["brightness"])
                                peaks["reset_armed"] = 0
                            else:
                                peaks["reset_armed"] = now + 3
                    elif page == SENSORS_PAGE:
                        for (sid, name, _, _), box in zip(SENSORS, SENSOR_BOXES):
                            if box.collidepoint(pos):
                                beeper.tap()
                                on = switch_sensor(sid)
                                save_settings(args.settings)
                                if poller:
                                    poller.mark(f"{name} switched {'on' if on else 'off'} on the dash")
                        if DONE_BTN.collidepoint(pos):
                            beeper.tap()
                            page = 3
                    elif marks[page] and marks[page].collidepoint(pos):
                        beeper.tap()
                        marked = True
            if held and page == 3 and now >= next_repeat:
                step(*held)
                next_repeat = now + HOLD_EVERY
            if marked and (poller is None or poller.mark("screen mark")):
                peaks["marked"] = time.time() + 1.5

            state = poller.snapshot(-1, 0) if poller else sweep_values(time.time() - start)
            r = DashReadings(state)
            if poller and r.now - peaks.get("pcm_touch_t", 0) >= PCM_TOUCH_EVERY:
                fresh = [t for k, t in state.get("stamp", {}).items() if k not in ("oil", "trans") and t]
                if fresh and r.now - max(fresh) < PCM_TOUCH_EVERY and os.path.isdir(os.path.dirname(PCM_FILE)):
                    peaks["pcm_touch_t"] = r.now
                    try:
                        with open(PCM_FILE, "w") as f:
                            f.write(f"{r.now:.0f}\n")
                    except OSError:
                        pass
            rpm = r.get("rpm")
            if rpm is not None and rpm >= RUNNING_RPM:
                idle_since = time.monotonic()
            if rpm is not None and rpm >= RUNNING_RPM:     # engine running long enough for oil pressure
                peaks.setdefault("run_since", r.now)
                peaks["running"] = r.now - peaks["run_since"] >= RUNNING_FOR_S
            else:
                peaks.pop("run_since", None)
                peaks["running"] = False
            if rpm is not None:   # peak hold for the white tick on the rpm bar
                if rpm >= peaks.get("rpm_hold", 0) or r.now > peaks.get("rpm_until", 0):
                    peaks["rpm_hold"], peaks["rpm_until"] = rpm, r.now + PEAK_HOLD_S
            blink = int(r.now * 4) % 2 == 0
            if r.now - peaks.get("pi_read_t", 0) >= PI_READ_EVERY:
                peaks["pi_read_t"] = r.now
                pi_c = read_pi_temp()
                if pi_c is None and args.sweep:
                    pi_c = 54.0                      # demo value, so the layout shows a number
                was_hot = peaks.get("pi_c") is not None and peaks["pi_c"] >= PI_WARN_C
                peaks["pi_c"] = pi_c
                if pi_c is not None and pi_c >= PI_WARN_C and not was_hot and poller:
                    poller.mark(f"Pi hot {pi_c:.0f} C")
                if r.now - peaks.get("pi_log_t", 0) >= PI_LOG_EVERY:
                    peaks["pi_log_t"] = r.now
                    log_pi_temp(poller, r.now, pi_c)
            ect_h = r.get("ect")
            if ect_h is not None:
                peaks["ect_max"] = max(peaks.get("ect_max", ect_h), ect_h)
                if not history or r.now - history[-1][0] >= TREND_EVERY:
                    history.append((r.now, ect_h))
                while history and history[0][0] < r.now - TREND_S:
                    history.popleft()
            fan_states = []
            if fans:
                fan_states, fan_note = fans.update(r.now, r.get("ect"), r.get("rpm"), CFG)
                relays.set(fan_states)
                if fan_note and poller:
                    poller.mark(fan_note)      # fan switching shows up in the log's _marks.csv

            window.blit(backs[page], (0, 0))
            if page == 0:
                draw_gauges(window, r, peaks, blink)
            elif page == 1:
                draw_bars(window, r, peaks, blink)
            elif page == 2:
                draw_tune(window, r, state.get("codes"), peaks)
            elif page == 3:
                draw_settings(window, r.now, held, peaks, backlight, radio_state)
            elif page == 4:
                draw_race(window, r, peaks, blink)
            elif page == 5:
                draw_trail(window, r, peaks, blink, history)
            elif page == SENSORS_PAGE:
                draw_sensors(window)
            else:
                draw_classic(window, r, peaks, blink)
            draw_top(window, 3 if page == SENSORS_PAGE else page, state.get("codes"), peaks, r.now, fans, any(fan_states), aux_on)
            draw_status(window, state, page)
            if CFG["night"]:
                window.blit(NIGHT, (0, 0))
            ect_now = r.get("ect")
            peaks["ect_now"] = ect_now
            if (ect_now is not None and muted(peaks, "ENGINE OVERHEATING", r.now)
                    and ect_now >= peaks.get("muted_ect", 0) + REALERT_F):
                peaks["hidden"].pop("ENGINE OVERHEATING", None)    # hotter than when muted: back on
            warnings = active_warnings(r, peaks)
            flash = ((ect_now is not None and ect_now >= CFG["coolant_hot"]
                      and not muted(peaks, "ENGINE OVERHEATING", r.now))
                     or any(w[1] == "LOW OIL PRESSURE" and not muted(peaks, w[1], r.now) for w in warnings))
            if flash and blink:
                window.blit(ALARM, (0, 0))   # after night mode, so the alarm is never dimmed
            shown_warning = draw_warning(window, warnings, peaks, r.now)
            beeper.alarm(shown_warning is not None)   # beep-beep every second while a warning box shows
            if fb and IDLE_OFF_MIN > 0 and not args.sweep and not powering_off:
                left = IDLE_OFF_MIN * 60 - (time.monotonic() - idle_since)
                if left <= 0:
                    powering_off = True
                    print(f"idle shutdown: engine not running and no taps for {IDLE_OFF_MIN:g} min", flush=True)
                    if poller:
                        poller.mark("idle shutdown")
                    os.system("sudo -n /usr/bin/systemctl poweroff")
                elif left <= IDLE_WARN_S:
                    draw_idle_banner(window, left)
            elif powering_off:
                draw_idle_banner(window, 0)
            if fb:
                fb.show(window)
            else:
                pygame.display.flip()

            if args.shot and time.time() - start >= args.after:
                pygame.image.save(window, args.shot)
                running = False
            clock.tick(20)
    finally:
        if fb:
            fb.close()
        beeper.close()
        if relays:
            relays.close()
        aux.close()             # every AUX load off when the dash stops
        if poller:
            poller.close()
        pygame.quit()


if __name__ == "__main__":
    main()
