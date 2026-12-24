"""Wi-Fi and Bluetooth on/off for the dash's settings page (Dec 10, 2026).

Uses the kernel's radio switch (rfkill): /sys/class/rfkill says whether each radio is on, and writing to
/dev/rfkill turns it on or off. pi/setup-pi.sh lets the dash's user write /dev/rfkill (a udev rule, group netdev),
so no password is needed. The kernel remembers the state across restarts (systemd-rfkill), so the dash doesn't
store it. The dash switches Bluetooth off once each time the Pi starts (off_at_boot); Wi-Fi stays as it was (Dec 11). On the Mac there is no /sys/class/rfkill: state() is None and the buttons say "only on the Pi".
"""

import glob
import os
import struct

KINDS = {"wifi": ("wlan", 1), "bluetooth": ("bluetooth", 2)}   # rfkill type name, RFKILL_TYPE_* number
_OP_CHANGE_ALL = 3


def state(kind):
    """True on, False off, None if this computer has no such radio."""
    name, _ = KINDS[kind]
    found = None
    for d in glob.glob("/sys/class/rfkill/rfkill*"):
        try:
            with open(os.path.join(d, "type")) as f:
                if f.read().strip() != name:
                    continue
            with open(os.path.join(d, "soft")) as f:
                soft = f.read().strip() == "1"
            with open(os.path.join(d, "hard")) as f:
                hard = f.read().strip() == "1"
        except OSError:
            continue
        on = not soft and not hard
        found = on if found is None else (found or on)
    return found


BOOT_MARK = "/dev/shm/xj-radios-off"   # memory only: gone after every restart of the Pi


def off_at_boot():
    """The dash starts with Bluetooth off. Once per boot of the Pi, so a restart of the
    dash program alone doesn't undo what was switched on by hand since. Dec 11: Wi-Fi is left alone (it stays
    on: it connects in the background and doesn't slow the boot); the settings page still turns it off."""
    if os.path.exists(BOOT_MARK) or not os.path.isdir("/sys/class/rfkill"):
        return
    turn("bluetooth", False)
    try:
        open(BOOT_MARK, "w").close()
    except OSError:
        pass


def turn(kind, on):
    """Switch every radio of this kind on or off. False if it couldn't (no permission, or not a Pi)."""
    _, number = KINDS[kind]
    event = struct.pack("IBBBB", 0, number, _OP_CHANGE_ALL, 0 if on else 1, 0)   # idx, type, op, soft, hard
    try:
        fd = os.open("/dev/rfkill", os.O_WRONLY)
    except OSError:
        return False
    try:
        return os.write(fd, event) == len(event)
    except OSError:
        return False
    finally:
        os.close(fd)
