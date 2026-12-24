"""Radiator fan control for the buggy, used by xj_screen5.py on the Raspberry Pi.

The Pi switches a small relay board; its contact grounds pin 85 of the existing Bosch fan relays, in
parallel with the radiator thermostat switch and the manual override toggle.
So the Pi can only ADD "fans on": the thermostat switch and the toggle keep working if the Pi doesn't.

Modes (the FANS button cycles AUTO -> ON -> OFF): the dash always starts in AUTO.
    AUTO  fans on at the FANS ON setting, off again at FANS OFF, but only once the engine has been
          running a few seconds (never while cranking: that's what the 10-second delay relays did).
          With FANS WITH ENGINE on (the default safeguard), fans run whenever the engine runs,
          whatever the coolant reads: a stuck sensor or a slow reading can't leave them off.
          No coolant reading for NO_DATA_S while running, or since start: fans on, to be safe.
    ON    fans on, whatever the engine is doing.
    OFF   fans off (e.g. a water crossing); goes back to AUTO by itself at the overheat alarm.

Pure logic here, plus a thin wrapper for the relay pins (gpiozero on the Pi; simulated anywhere else).
"""

import time

# Relay board inputs, BCM numbering. GPIO 5 and 6 (header pins 29 and 31) are pulled HIGH by the Pi
# while it boots, which keeps an active-low relay board OFF until the dash takes over, so fans can't
# load the starter during boot. One channel switches both Bosch relays (their pin 85s are joined);
# add a second pin here only after separating the two pin 85s.
FAN_PINS = (5,)
RELAY_ACTIVE_HIGH = False      # most opto relay boards switch on when the input is pulled LOW
RUNNING_RPM = 400              # above this the engine is running (cranking is ~150-300 rpm)
RUNNING_FOR_S = 3              # running this long before AUTO may turn fans on
NO_DATA_S = 20                 # no coolant reading this long: fans on
STAGGER_S = 2                  # with several channels: seconds between each one switching on
MODES = ("AUTO", "ON", "OFF")


class FanControl:
    def __init__(self, n_channels=1, now=None):
        now = time.time() if now is None else now
        self.mode = "AUTO"
        self.want = False
        self.reason = "starting"
        self.changed_at = now
        self.started = now
        self.last_reading = None
        self.running_since = None
        self.n = n_channels

    def next_mode(self):
        self.mode = MODES[(MODES.index(self.mode) + 1) % len(MODES)]
        return self.mode

    def update(self, now, ect, rpm, cfg):
        """Decide fans on/off. ect/rpm are None when there's no fresh reading.
        Returns (channel states, note) where note says what changed, or None."""
        if ect is not None:
            self.last_reading = now
        if rpm is not None:
            if rpm >= RUNNING_RPM:
                if self.running_since is None:
                    self.running_since = now
            else:
                self.running_since = None
        running = self.running_since is not None and now - self.running_since >= RUNNING_FOR_S
        since = self.last_reading if self.last_reading is not None else self.started
        no_data = ect is None and now - since >= NO_DATA_S

        note = None
        if self.mode == "OFF" and ect is not None and ect >= cfg["coolant_hot"]:
            self.mode = "AUTO"
            note = "fans OFF cancelled: overheat alarm"

        want, reason = self.want, self.reason
        if self.mode == "ON":
            want, reason = True, "manual ON"
        elif self.mode == "OFF":
            want, reason = False, "manual OFF"
        elif no_data:
            want, reason = True, "no coolant reading"
        elif running and cfg.get("fan_engine", 1):
            want, reason = True, "engine running"   # safeguard: fans on whenever the engine runs
        elif ect is None:
            pass                                    # brief gap: keep what we had
        elif rpm is not None and rpm < RUNNING_RPM:
            want, reason = False, "engine not running"
        elif not running:
            if not self.want:
                reason = "waiting for the engine to run"
        elif ect >= cfg["fan_on"]:
            want, reason = True, f"coolant {ect:.0f} °F"
        elif ect <= cfg["fan_off"]:
            want, reason = False, f"coolant {ect:.0f} °F"

        if want != self.want:
            self.want, self.changed_at = want, now
            change = f"fans {'ON' if want else 'OFF'} ({reason})"
            note = f"{note}; {change}" if note else change
        self.reason = reason
        states = [self.want and now >= self.changed_at + i * STAGGER_S for i in range(self.n)]
        return states, note


class RelayOutputs:
    """The relay board. Real pins via gpiozero on a Raspberry Pi; otherwise only remembered (simulated)."""

    def __init__(self, pins=FAN_PINS, active_high=RELAY_ACTIVE_HIGH, use_gpio=True):
        self.states = [False] * len(pins)
        self.devices = []
        self.real = False
        if use_gpio:
            try:
                from gpiozero import DigitalOutputDevice
                self.devices = [DigitalOutputDevice(p, active_high=active_high, initial_value=False) for p in pins]
                self.real = True
            except Exception:       # not a Pi, or no GPIO access: simulate
                self.devices = []

    def set(self, states):
        for i, on in enumerate(states):
            if on != self.states[i] and self.devices:
                self.devices[i].value = on
            self.states[i] = on

    def close(self):
        for d in self.devices:
            d.off()
            d.close()
