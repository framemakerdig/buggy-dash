"""The dash beeper (Dec 7, 2026). Code: used by pc/xj_screen5.py. Wiring: docs/build-guide.pdf.

Only three sounds (Dec 7):
- one short beep when the dash starts (the program is up and drawing),
- a short click-beep for every screen button pressed,
- beep-beep, once a second, while a warning box is showing (IGNORE silences it with the box).

The buzzer is an "active" one (it makes its own tone), so the Pi only switches it on and off:
GPIO 13 (header pin 33) -> MOSFET trigger module -> 12 V piezo. GPIO 13 is pulled LOW while the Pi boots,
so the buzzer stays quiet during boot and if the dash crashes. Off the Pi (laptop, --sweep) the same
patterns play through the computer's speaker, or silently if it has no sound.
"""

import array
import math
import threading
import time

BUZZER_PIN = 13              # BCM number (header pin 33); ground on pin 34
ACTIVE_HIGH = True           # MOSFET trigger modules switch on with a HIGH input

STARTUP_S = 0.15             # the one beep at startup
TAP_S = 0.04                 # a button press
ALARM_ON_S = 0.12            # beep-beep: on, gap, on, then quiet for the rest of the second
ALARM_GAP_S = 0.10
ALARM_EVERY_S = 1.0

TONE_HZ = 2700               # laptop stand-in only: about the pitch of a piezo buzzer
STEP_S = 0.005


class Buzzer:
    """Plays the beeps on a background thread, so the screen never waits for them."""

    def __init__(self, pin=BUZZER_PIN, use_gpio=True, sound=True):
        self.device = None
        self.real = False
        self.tone = None
        if use_gpio:
            try:
                from gpiozero import DigitalOutputDevice
                self.device = DigitalOutputDevice(pin, active_high=ACTIVE_HIGH, initial_value=False)
                self.real = True
            except Exception:       # not a Pi, or no GPIO access: use the speaker instead
                self.device = None
        if not self.real and sound:
            self.tone = _speaker_tone()
        self._lock = threading.Lock()
        self._queue = []            # one-off beeps waiting, in seconds
        self._alarm = False
        self._on = False
        self._stop = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    # ---- what the dash calls ----
    def startup(self):
        self._add(STARTUP_S)

    def tap(self):
        self._add(TAP_S)

    def alarm(self, on):
        """True while a warning box is showing; the beep-beep keeps going until False."""
        self._alarm = bool(on)

    def close(self):
        self._stop = True
        self._thread.join(timeout=1)
        self._set(False)
        if self.device:
            self.device.close()

    # ---- inside ----
    def _add(self, seconds):
        with self._lock:
            if len(self._queue) < 4:        # a burst of taps doesn't pile up
                self._queue.append(seconds)

    def _set(self, on):
        if on == self._on:
            return
        self._on = on
        if self.device:
            self.device.value = on
        elif self.tone:
            try:
                self.tone.play(loops=-1) if on else self.tone.stop()
            except Exception:
                self.tone = None

    def _beep(self, seconds):
        self._set(True)
        time.sleep(seconds)
        self._set(False)

    def _run(self):
        next_alarm = 0.0
        while not self._stop:
            with self._lock:
                one = self._queue.pop(0) if self._queue else None
            if one:
                self._beep(one)
                time.sleep(0.03)
                continue
            now = time.monotonic()
            if self._alarm and now >= next_alarm:
                next_alarm = now + ALARM_EVERY_S
                self._beep(ALARM_ON_S)
                time.sleep(ALARM_GAP_S)
                self._beep(ALARM_ON_S)
            elif not self._alarm:
                next_alarm = 0.0            # a new warning beeps straight away
            time.sleep(STEP_S)


def _speaker_tone():
    """A looping square-ish tone for the laptop, or None when there's no sound device."""
    try:
        import pygame
        if not pygame.mixer.get_init():
            pygame.mixer.init(frequency=44100, size=-16, channels=1, buffer=256)
        rate, _, channels = pygame.mixer.get_init()
        cycle = round(rate / TONE_HZ)
        wave = [round(6000 * max(-1.0, min(1.0, 3 * math.sin(2 * math.pi * i / cycle)))) for i in range(cycle)]
        samples = array.array("h", [v for v in wave for _ in range(channels)] * 50)
        return pygame.mixer.Sound(buffer=samples.tobytes())
    except Exception:
        return None
