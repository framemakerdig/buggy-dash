"""Draw the dash through the Pi's framebuffer (/dev/fb0) and read the touch screen directly (Dec 11, 2026).

Why: on the Pi OS release of Dec 11, 2026 (kernel 6.18), nothing that takes the screen over the modern way (KMS)
reaches the Hosyond DSI panel: pygame's KMSDRM output, a plain red test and the kernel's own modetest pattern
all stayed blank, with no errors. Writing to /dev/fb0 (how the boot logo gets there) still works. So with --fb
the dash draws into an ordinary pygame surface (SDL's "dummy" video driver), and every frame is copied to
/dev/fb0, converted to the framebuffer's pixel format by pygame. Taps come from the touch chip's /dev/input
device (the dash's user is in the input group), read here and handed back as clicks, since the dummy driver
gets no touch events.

Nothing here runs on the Mac: FbScreen is only made with --fb.
"""

import fcntl
import glob
import os
import struct
import time

import pygame

EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
SYN_REPORT = 0
BTN_TOUCH = 0x14A
ABS_X, ABS_Y, ABS_MT_SLOT, ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_TRACKING_ID = 0, 1, 0x2F, 0x35, 0x36, 0x39
EVENT = struct.Struct("llHHi")          # struct input_event: timeval (2 longs), type, code, value
KDSETMODE, KD_TEXT, KD_GRAPHICS = 0x4B3A, 0, 1

# The enclosure's opening is smaller than the screen (Dec 24, 2026): its lip hid the top buttons. This file holds
# the margins to leave black, in screen pixels: "left top right bottom". The whole dash is scaled into what's left
# and taps are mapped back to match. Re-read while running, so it can be tuned without a restart. No file = full screen.
MARGINS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "screen_margins.txt")
MARGIN_MAX = 120
EDGE_TAP = 6                             # a tap on the black border counts as this many pixels inside the picture


def read_margins(path=MARGINS_FILE):
    try:
        with open(path) as f:
            m = [int(v) for v in f.read().split()]
    except (OSError, ValueError):
        return (0, 0, 0, 0)
    return tuple(m) if len(m) == 4 and all(0 <= v <= MARGIN_MAX for v in m) else (0, 0, 0, 0)


def _eviocgabs(axis):
    return 0x80184540 + axis              # _IOR('E', 0x40 + axis, struct input_absinfo): 6 ints = 24 bytes


def _sysfs(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


class Touch:
    """The first /dev/input device with touch positions (the screen's ft5x06 chip). Non-blocking: events() returns
    the taps since the last call as ("down" | "up", x 0..1, y 0..1)."""

    def __init__(self):
        self.fd = None
        self.x = self.y = 0.0
        self.down = False
        self.was_down = False
        for path in sorted(glob.glob("/dev/input/event*")):
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                continue
            ranges = {}
            for axis in (ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_X, ABS_Y):
                buf = bytearray(24)
                try:
                    fcntl.ioctl(fd, _eviocgabs(axis), buf)
                except OSError:
                    continue
                _, lo, hi, _, _, _ = struct.unpack("6i", buf)
                if hi > lo:
                    ranges[axis] = (lo, hi)
            if (ABS_MT_POSITION_X in ranges and ABS_MT_POSITION_Y in ranges) or (ABS_X in ranges and ABS_Y in ranges):
                self.fd, self.path, self.ranges = fd, path, ranges
                break
            os.close(fd)

    def _scale(self, axis, value):
        lo, hi = self.ranges[axis]
        return min(1.0, max(0.0, (value - lo) / (hi - lo)))

    def events(self):
        out = []
        if self.fd is None:
            return out
        while True:
            try:
                data = os.read(self.fd, EVENT.size * 64)
            except BlockingIOError:
                break
            except OSError:
                break
            if not data:
                break
            for i in range(0, len(data) - EVENT.size + 1, EVENT.size):
                _, _, etype, code, value = EVENT.unpack_from(data, i)
                if etype == EV_KEY and code == BTN_TOUCH:
                    self.down = value != 0
                elif etype == EV_ABS:
                    if code in (ABS_MT_POSITION_X, ABS_X) and code in self.ranges:
                        self.x = self._scale(code, value)
                    elif code in (ABS_MT_POSITION_Y, ABS_Y) and code in self.ranges:
                        self.y = self._scale(code, value)
                elif etype == EV_SYN and code == SYN_REPORT and self.down != self.was_down:
                    out.append(("down" if self.down else "up", self.x, self.y))
                    self.was_down = self.down
        return out

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


class FbScreen:
    """Copies a pygame surface to /dev/fb0 in the framebuffer's own format (16-bit RGB565 on the Hosyond)."""

    def __init__(self, dev="/dev/fb0"):
        self.dev = dev
        self.name = os.path.basename(dev)
        # Early in the boot fb0 is the firmware's simple framebuffer (32 bit); the display driver replaces it with
        # its own (16 bit) a few seconds later. Draw into whichever is there now (the dash shows up sooner) and
        # reopen when it changes (Dec 12, 2026; before, the dash waited for the driver).
        self.fd = None
        self.key = None
        self.checked = 0.0
        self.margins = read_margins()
        self._reopen()
        self.shown = False
        self.touch = Touch()
        self.touch_checked = time.monotonic()
        self.tty = None
        try:                               # keep the text console from drawing over the dash
            fcntl.ioctl(0, KDSETMODE, KD_GRAPHICS)
            self.tty = 0
        except OSError:
            pass

    def _state(self):
        base = f"/sys/class/graphics/{self.name}/"
        return (_sysfs(base + "name"), _sysfs(base + "bits_per_pixel"), _sysfs(base + "virtual_size"),
                _sysfs(base + "stride"))

    def _reopen(self):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None
        self.key = self._state()
        name, bpp, size, stride = self.key
        self.w, self.h = (int(v) for v in (size or "800,480").split(","))
        self.bpp = int(bpp or "16")
        self.stride = int(stride or str(self.w * self.bpp // 8))
        if self.bpp == 16:
            self.out = pygame.Surface((self.w, self.h), 0, 16, (0xF800, 0x07E0, 0x001F, 0))
        else:
            self.out = pygame.Surface((self.w, self.h), 0, 32, (0xFF0000, 0x00FF00, 0x0000FF, 0))
        try:
            self.fd = os.open(self.dev, os.O_WRONLY)
        except OSError:
            self.fd = None                 # between the two framebuffers: try again next frame

    def _area(self):
        """The part of the screen the dash is drawn in: (x, y, width, height)."""
        left, top, right, bottom = self.margins
        return left, top, self.w - left - right, self.h - top - bottom

    def show(self, surf):
        now = time.monotonic()
        if self.fd is None or now - self.checked > 0.25:     # did the display driver swap the framebuffer?
            self.checked = now
            margins = read_margins()
            if margins != self.margins:
                self.margins = margins
                self.out.fill((0, 0, 0))
            if self.fd is None or self._state() != self.key:
                self._reopen()
                if self.fd is None:
                    return
        x, y, w, h = self._area()
        if surf.get_size() != (w, h):
            surf = pygame.transform.smoothscale(surf, (w, h))
        self.out.blit(surf, (x, y))
        data = self.out.get_buffer().raw
        pitch = self.out.get_pitch()
        try:
            os.lseek(self.fd, 0, os.SEEK_SET)
            if pitch == self.stride:
                os.write(self.fd, data)
            else:                          # rows padded differently: one row at a time
                row = self.w * self.bpp // 8
                for y in range(self.h):
                    os.lseek(self.fd, y * self.stride, os.SEEK_SET)
                    os.write(self.fd, data[y * pitch:y * pitch + row])
        except OSError:                    # the framebuffer went away mid-swap: reopen next frame
            self._reopen()
            return
        if not self.shown:                 # tells the boot picture (pi/xj-splash.sh) to stop drawing
            self.shown = True
            t = getattr(self, "boot_times", {})
            print("first frame " + ", ".join(f"{k} {v:.2f}" for k, v in t.items())
                  + f", frame {time.clock_gettime(getattr(time, 'CLOCK_BOOTTIME', time.CLOCK_MONOTONIC)):.2f} s after the kernel started", flush=True)
            try:
                open("/run/xj-dash/drawing", "w").close()
            except OSError:
                pass

    def clicks(self, w, h):
        """The taps since the last call, as the mouse clicks the dash already handles."""
        events = []
        if self.touch.fd is None and time.monotonic() - self.touch_checked > 1.0:   # touch chip not up yet
            self.touch_checked = time.monotonic()
            self.touch = Touch()
        for kind, x, y in self.touch.events():
            events.append(pygame.event.Event(pygame.MOUSEBUTTONDOWN if kind == "down" else pygame.MOUSEBUTTONUP,
                                             pos=self._to_dash(x, y, w, h), button=1))
        return events

    def _to_dash(self, x, y, w, h):
        """A touch (0..1 across the whole panel) as a position on the w x h dash picture."""
        ax, ay, aw, ah = self._area()
        px, py = x * self.w - ax, y * self.h - ay

        def fit(v, size, full):
            if 0 <= v < size:
                return min(full - 1, int(v * full / size))
            return EDGE_TAP if v < 0 else full - 1 - EDGE_TAP
        return fit(px, aw, w), fit(py, ah, h)

    def close(self):
        self.touch.close()
        if self.tty is not None:
            try:
                fcntl.ioctl(self.tty, KDSETMODE, KD_TEXT)
            except OSError:
                pass
        if self.fd is not None:
            os.close(self.fd)
