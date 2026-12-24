"""XJ Screen: a dash for a 1024x600 touchscreen, drawn directly (no browser), in the style of a race dash.

    python3 xj_screen.py                      finds the Nano, shows the dash in a window
    python3 xj_screen.py --fullscreen         fill the screen (a small display)
    python3 xj_screen.py --port DEMO          the simulated Jeep (idling, warming up)
    python3 xj_screen.py --sweep              no hardware: sweeps every gauge, logs nothing

Tap (or click) the middle of the screen, or press Space, to switch between DRIVE and TUNE.
Tap MARK (or press M) to mark a moment in the log. Q or Esc quits.

Needs pygame-ce. Reads and logs through the same code as xj_dash.py; read-only toward the computer.
"""

import argparse
import math
import os
import time

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import pygame  # noqa: E402

from xj_dash import Poller  # noqa: E402

# ---------- settings for this buggy ----------
COOLANT_WARN = 210       # °F: amber
COOLANT_HOT = 218        # °F: red, and the whole screen flashes red
REDLINE = 5000           # rpm
SHIFT_FROM = 2000        # first shift light comes on here, the last at REDLINE
LOW_VOLTS = 12.5
TRIM_MIN, TRIM_MAX = -20, 40   # the computer's learning limits, counts
STALE_S = 6

W, H = 1024, 600
BG = (10, 11, 13)
PANEL = (20, 23, 28)
EDGE = (58, 64, 74)
WHITE = (238, 240, 242)
GREY = (138, 147, 158)
DIM = (70, 76, 86)
RED = (232, 52, 44)
AMBER = (255, 176, 32)
GREEN = (46, 204, 96)
BLUE = (70, 150, 255)

A0, SWEEP = 135.0, 270.0     # screen degrees (clockwise from 3 o'clock); gap at the bottom

_fonts = {}


def font(size, bold=True):
    key = (size, bold)
    if key not in _fonts:
        _fonts[key] = pygame.font.SysFont("helveticaneue,helvetica,arial,dejavusans,liberationsans", size, bold=bold)
    return _fonts[key]


def text(surf, s, size, color, center=None, topleft=None, bold=True):
    img = font(size, bold).render(str(s), True, color)
    rect = img.get_rect()
    if center:
        rect.center = center
    else:
        rect.topleft = topleft
    surf.blit(img, rect)
    return rect


def polar(cx, cy, r, deg):
    a = math.radians(deg)
    return cx + r * math.cos(a), cy + r * math.sin(a)


def band(surf, color, cx, cy, r0, r1, a0, a1):
    steps = max(2, int(abs(a1 - a0) / 3))
    angles = [a0 + (a1 - a0) * i / steps for i in range(steps + 1)]
    points = [polar(cx, cy, r1, a) for a in angles] + [polar(cx, cy, r0, a) for a in reversed(angles)]
    pygame.draw.polygon(surf, color, points)


class Dial:
    def __init__(self, cx, cy, r, lo, hi, major, minor, label, zones=(), fmt=str, nums=None):
        self.cx, self.cy, self.r = cx, cy, r
        self.lo, self.hi, self.major, self.minor = lo, hi, major, minor
        self.label, self.zones, self.fmt = label, zones, fmt
        self.nums = nums or max(14, int(r * 0.135))
        self.shown = lo

    def angle(self, v):
        v = max(self.lo, min(self.hi, v))
        return A0 + (v - self.lo) / (self.hi - self.lo) * SWEEP

    def face(self, surf):
        cx, cy, r = self.cx, self.cy, self.r
        pygame.draw.circle(surf, EDGE, (cx, cy), r + 6)
        pygame.draw.circle(surf, (12, 13, 15), (cx, cy), r)
        for lo, hi, color in self.zones:
            band(surf, color, cx, cy, r * 0.88, r * 0.96, self.angle(lo), self.angle(hi))
        count = int(round((self.hi - self.lo) / self.minor))
        for i in range(count + 1):
            v = self.lo + i * self.minor
            big = abs((v - self.lo) / self.major - round((v - self.lo) / self.major)) < 1e-6
            a = self.angle(v)
            pygame.draw.line(surf, WHITE if big else DIM, polar(cx, cy, r * (0.82 if big else 0.88), a),
                             polar(cx, cy, r * 0.96, a), max(2, r // 50) if big else 2)
            if big:
                text(surf, self.fmt(v), self.nums, WHITE, center=polar(cx, cy, r * 0.66, a))
        text(surf, self.label, max(14, int(r * 0.085)), GREY, center=(cx, cy + r * 0.24))

    def needle(self, surf, value, color=RED):
        if value is not None:
            self.shown += (value - self.shown) * 0.35   # smooth between readings
        a = self.angle(self.shown)
        cx, cy, r = self.cx, self.cy, self.r
        pygame.draw.polygon(surf, color, [polar(cx, cy, r * 0.90, a), polar(cx, cy, r * 0.05, a + 90),
                                          polar(cx, cy, r * 0.16, a + 180), polar(cx, cy, r * 0.05, a - 90)])
        pygame.draw.circle(surf, EDGE, (cx, cy), max(8, int(r * 0.09)))
        pygame.draw.circle(surf, PANEL, (cx, cy), max(5, int(r * 0.06)))


def carbon():
    surf = pygame.Surface((W, H))
    surf.fill(BG)
    for y in range(0, H, 12):
        for x in range(0, W, 12):
            odd = (x // 12 + y // 12) % 2
            pygame.draw.rect(surf, (19, 21, 25) if odd else (14, 15, 18), (x + 1, y + 1, 10, 5))
            pygame.draw.rect(surf, (12, 13, 15) if odd else (18, 20, 23), (x + 1, y + 6, 10, 5))
    return surf


def panel(surf, rect, edge=EDGE, fill=PANEL):
    pygame.draw.rect(surf, fill, rect, border_radius=10)
    pygame.draw.rect(surf, edge, rect, 2, border_radius=10)


TACH = Dial(232, 264, 202, 0, 6000, 1000, 250, "RPM x1000", zones=[(REDLINE, 6000, RED)],
            fmt=lambda v: int(v / 1000), nums=32)
ECT = Dial(792, 264, 202, 100, 260, 20, 5, "COOLANT °F",
           zones=[(COOLANT_WARN, COOLANT_HOT, AMBER), (COOLANT_HOT, 260, RED)], fmt=int, nums=22)
IAT = Dial(512, 150, 86, 40, 200, 40, 10, "INTAKE °F", zones=[(160, 200, AMBER)], fmt=int, nums=14)

ALARM = pygame.Surface((W, H), pygame.SRCALPHA)
ALARM.fill((255, 0, 0, 125))
MARK_BTN = pygame.Rect(457, 390, 110, 48)
TUNE_MARK = pygame.Rect(457, 544, 110, 48)
BOTTOM = [pygame.Rect(9 + i * 203, 482, 197, 110) for i in range(5)]


class Readings:
    """The latest values, with anything not updated lately treated as missing."""

    def __init__(self, state):
        self.state = state
        self.now = time.time()

    def get(self, key, max_age=STALE_S):
        stamp = self.state["stamp"].get(key)
        if stamp is None or self.now - stamp > max_age:
            return None
        return self.state["values"].get(key)


def num(v, spec="{:.0f}"):
    return "--" if v is None else spec.format(v)


def trim_pct(counts):
    return None if counts is None else counts * 100 / 384


def vacuum_inhg(r):
    vac = r.get("vacuum", 30)
    if vac is None:
        baro, mp = r.get("baro", 60), r.get("map")
        vac = None if baro is None or mp is None else baro - mp
    return None if vac is None else vac * 2.036


def box(surf, rect, label, value, unit="", color=WHITE, edge=EDGE, note=""):
    panel(surf, rect, edge)
    text(surf, label, 16, GREY, center=(rect.centerx, rect.y + 19))
    text(surf, value, 42 if len(value) <= 5 else 32, color, center=(rect.centerx, rect.y + 56))
    text(surf, note or unit, 14, edge if note and edge != EDGE else GREY, center=(rect.centerx, rect.y + 92))


def draw_lamps(surf, r, codes, blink):
    rpm = r.get("rpm") or 0
    colors = [GREEN] * 4 + [AMBER] * 3 + [RED] * 3
    step = (REDLINE - SHIFT_FROM) / 9
    for i, color in enumerate(colors):
        on = rpm >= SHIFT_FROM + i * step and (rpm < REDLINE or blink)
        x = W // 2 - 9 * 19 + i * 38
        pygame.draw.circle(surf, color if on else (32, 35, 40), (x, 28), 13)
    ect, bat, trim = r.get("ect"), r.get("bat"), r.get("trim", 15)
    lamps = [
        (10, "HOT", RED, ect is not None and ect >= COOLANT_HOT and blink or
         ect is not None and COOLANT_WARN <= ect < COOLANT_HOT),
        (122, "LOW VOLT", AMBER, bat is not None and bat < LOW_VOLTS),
        (794, "TRIM LIMIT", AMBER, trim is not None and (trim <= TRIM_MIN or trim >= TRIM_MAX)),
        (906, f"CODES {len(codes['list'])}" if codes else "CODES", AMBER, bool(codes and codes["list"])),
    ]
    for x, label, color, on in lamps:
        rect = pygame.Rect(x, 11, 108, 34)
        pygame.draw.rect(surf, color if on else (24, 27, 32), rect, border_radius=8)
        text(surf, label, 15, BG if on else DIM, center=rect.center)


def readout(surf, center, label, value, unit, color=WHITE):
    rect = pygame.Rect(0, 0, 150, 62)
    rect.center = center
    panel(surf, rect)
    text(surf, label, 13, GREY, center=(rect.centerx, rect.y + 14))
    text(surf, f"{value} {unit}".strip(), 28, color, center=(rect.centerx, rect.y + 41))


def draw_drive(surf, r, peaks, blink):
    rpm, ect, iat = r.get("rpm"), r.get("ect"), r.get("iat", 15)
    TACH.needle(surf, rpm)
    ECT.needle(surf, ect)
    IAT.needle(surf, iat)
    text(surf, num(rpm), 40, WHITE, center=(232, 347))
    ect_color = RED if ect is not None and ect >= COOLANT_HOT else \
        AMBER if ect is not None and ect >= COOLANT_WARN else WHITE
    text(surf, num(ect), 48, ect_color, center=(792, 347))
    text(surf, num(iat), 21, WHITE, center=(512, 209))

    readout(surf, (232, 427), "SPARK ADVANCE", num(r.get("spark"), "{:.1f}"), "°")
    trim = trim_pct(r.get("trim", 15))
    readout(surf, (792, 427), "FUEL TRIM", num(trim, "{:+.1f}"), "%")

    panel(surf, pygame.Rect(457, 252, 110, 122))
    o2 = r.get("o2")
    loop, color = loop_state(r.now, o2, peaks)
    text(surf, "O2 LOOP", 13, GREY, center=(512, 270))
    text(surf, loop, 25, color, center=(512, 308))
    text(surf, num(o2, "{:.2f} V"), 19, WHITE, center=(512, 348))

    panel(surf, MARK_BTN, AMBER if r.now < peaks.get("marked", 0) else EDGE)
    text(surf, "MARKED" if r.now < peaks.get("marked", 0) else "MARK", 20, WHITE, center=MARK_BTN.center)

    bat = r.get("bat", 15)
    mp = r.get("map")
    box(surf, BOTTOM[0], "BATTERY", num(bat, "{:.1f}"), "volts",
        AMBER if bat is not None and bat < LOW_VOLTS else WHITE)
    box(surf, BOTTOM[1], "MAP", num(mp, "{:.1f}"), "psi")
    box(surf, BOTTOM[2], "VACUUM", num(vacuum_inhg(r), "{:.1f}"), "inHg")
    counts = r.get("trim", 15)
    pct = trim_pct(counts)
    at_limit = counts is not None and (counts <= TRIM_MIN or counts >= TRIM_MAX)
    box(surf, BOTTOM[3], "LONG TRIM", num(pct, "{:+.1f}"), "% fuel", RED if at_limit else WHITE,
        RED if at_limit else EDGE, "AT LIMIT" if at_limit else "")
    box(surf, BOTTOM[4], "THROTTLE", num(r.get("tps"), "{:.2f}"), "sensor volts")


def loop_state(now, o2, peaks):
    """Closed loop is inferred: the O2 signal keeps crossing 0.45 V."""
    hist = peaks.setdefault("o2", [])
    if o2 is not None:
        hist.append((now, o2))
    while hist and now - hist[0][0] > 8:
        hist.pop(0)
    if o2 is None or len(hist) < 5 or now - hist[0][0] < 3:
        return "--", GREY
    values = [v for _, v in hist]
    changes = [v for i, v in enumerate(values) if i == 0 or v != values[i - 1]]
    crossings = sum((a - 0.45) * (b - 0.45) < 0 for a, b in zip(changes, changes[1:]))
    return ("CLOSED", GREEN) if crossings >= 3 else ("OPEN", AMBER)


TUNE = [
    ("RPM", "rpm", "{:.0f}", ""), ("COOLANT", "ect", "{:.0f}", "°F"), ("INTAKE AIR", "iat", "{:.0f}", "°F"),
    ("AIR AT BATTERY", "ambient", "{:.0f}", "°F"),
    ("SPARK", "spark", "{:.1f}", "degrees"), ("MAP", "map", "{:.1f}", "psi"),
    ("BAROMETER", "baro", "{:.1f}", "psi"), ("THROTTLE", "tps", "{:.2f}", "volts"),
    ("O2 SENSOR", "o2", "{:.2f}", "volts"), ("LONG TRIM", "trim", "{:+.0f}", "counts"),
    ("IDLE TRIM", "idle_trim", "{:.0f}", "raw, 128 = none"), ("IDLE AIR", "iac", "{:.0f}", "steps"),
    ("BATTERY", "bat", "{:.1f}", "volts"), ("CHARGE TARGET", "bat_target", "{:.1f}", "volts"),
    ("COOLANT SENSOR", "ect_v", "{:.2f}", "volts"), ("MAP SENSOR", "map_v", "{:.2f}", "volts"),
]


def draw_tune(surf, r, codes):
    for i, (label, key, spec, unit) in enumerate(TUNE):
        rect = pygame.Rect(8 + (i % 4) * 253, 56 + (i // 4) * 114, 249, 108)
        box_value = r.get(key, 30)
        panel(surf, rect)
        text(surf, label, 16, GREY, center=(rect.centerx, rect.y + 19))
        text(surf, num(box_value, spec), 42, WHITE, center=(rect.centerx, rect.y + 57))
        text(surf, unit, 14, GREY, center=(rect.centerx, rect.y + 91))
    names = ", ".join(c["code"] for c in codes["list"]) if codes else "not read yet"
    text(surf, f"STORED CODES: {names or 'none'}", 18, GREY, center=(512, 526))
    panel(surf, TUNE_MARK)
    text(surf, "MARK", 20, WHITE, center=TUNE_MARK.center)


def draw_status(surf, state, page):
    status = state["status"]
    if status != "live":
        words = {"connecting": "CONNECTING", "no_bridge": "NO NANO", "no_signal": "NO SIGNAL: KEY ON?"}
        rect = pygame.Rect(332, 446, 360, 32)
        panel(surf, rect, RED)
        text(surf, words.get(status, status.upper()), 17, WHITE, center=rect.center)
    if state["demo"]:
        text(surf, "DEMO", 14, AMBER, center=(660, 534) if page else (512, 52))


def sweep_state(t, state):
    """Made-up values that move every gauge, for looking at the layout."""
    wave = (math.sin(t * 0.7) + 1) / 2
    now = time.time()
    values = {"rpm": 700 + wave * 3900, "ect": 178 + wave * 50, "iat": 96 + wave * 25, "spark": 14 + wave * 24,
              "trim": -14, "o2": 0.8 if int(t * 3) % 2 else 0.12, "bat": 13.9, "bat_target": 14.0,
              "map": 4.8 + wave * 7, "tps": 0.8 + wave * 1.6, "baro": 12.4, "vacuum": 12.4 - (4.8 + wave * 7),
              "ambient": 91, "idle_trim": 128, "iac": 31, "ect_v": 1.32, "map_v": 1.6 + wave}
    state.update(status="live", values=values, stamp={k: now for k in values}, demo=True,
                 codes={"ok": True, "list": [{"code": "0B", "text": ""}, {"code": "0E", "text": ""}]})
    return state


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default="auto", help="serial port, 'auto' (default) or DEMO")
    ap.add_argument("--speed-scale", type=float, default=1.0)
    ap.add_argument("--fullscreen", action="store_true")
    ap.add_argument("--sweep", action="store_true", help="animate made-up values; no hardware, no log")
    ap.add_argument("--shot", metavar="PNG", help="save a picture of the screen after --after seconds and quit")
    ap.add_argument("--after", type=float, default=5.0)
    ap.add_argument("--page", choices=["drive", "tune"], default="drive")
    args = ap.parse_args()

    pygame.display.init()
    pygame.font.init()
    flags = pygame.FULLSCREEN | pygame.SCALED if args.fullscreen else pygame.RESIZABLE | pygame.SCALED
    window = pygame.display.set_mode((W, H), flags)
    pygame.display.set_caption("XJ Screen")
    if args.fullscreen:
        pygame.mouse.set_visible(False)

    background = carbon()
    faces = background.copy()
    for dial in (TACH, ECT, IAT):
        dial.face(faces)

    poller = None
    if not args.sweep:
        poller = Poller(args.port, args.speed_scale)
        poller.start()

    page = 0 if args.page == "drive" else 1
    peaks, clock, start = {}, pygame.time.Clock(), time.time()
    running = True
    try:
        while running:
            marked = False
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    running = False
                elif event.type == pygame.KEYDOWN:
                    if event.key in (pygame.K_q, pygame.K_ESCAPE):
                        running = False
                    elif event.key in (pygame.K_SPACE, pygame.K_LEFT, pygame.K_RIGHT):
                        page = 1 - page
                    elif event.key == pygame.K_m:
                        marked = True
                elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:   # touch arrives as this too
                    button = MARK_BTN if page == 0 else TUNE_MARK
                    if button.collidepoint(event.pos):
                        marked = True
                    else:
                        page = 1 - page
            if marked and (poller is None or poller.mark("screen mark")):
                peaks["marked"] = time.time() + 1.5

            if poller:
                state = poller.snapshot(-1, 0)
            else:
                state = sweep_state(time.time() - start, {"unsupported": []})
            r = Readings(state)
            for key in ("ect", "rpm"):
                v = r.get(key)
                if v is not None:
                    peaks[key] = max(peaks.get(key, v), v)
            blink = int(r.now * 4) % 2 == 0

            window.blit(faces if page == 0 else background, (0, 0))
            draw_lamps(window, r, state.get("codes"), blink)
            if page == 0:
                draw_drive(window, r, peaks, blink)
            else:
                draw_tune(window, r, state.get("codes"))
            draw_status(window, state, page)
            ect_now = r.get("ect")
            if ect_now is not None and ect_now >= COOLANT_HOT and blink:
                window.blit(ALARM, (0, 0))
            pygame.display.flip()

            if args.shot and time.time() - start >= args.after:
                pygame.image.save(window, args.shot)
                running = False
            clock.tick(20)
    finally:
        if poller:
            poller.close()
        pygame.quit()


if __name__ == "__main__":
    main()
