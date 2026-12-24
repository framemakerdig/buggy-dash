"""Turn pi/splash.png into a raw picture the boot splash can copy straight onto the screen (Dec 7, 2026).

Run by pi/setup-pi.sh on the Pi, which reads the screen's framebuffer layout from /sys/class/graphics/fb0:
    python make_splash_raw.py splash.png out.raw WIDTH HEIGHT BITS_PER_PIXEL STRIDE
Copying a ready-made file to /dev/fb0 needs no programs at boot, so the picture shows within a few seconds.
"""

import os
import sys

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
import pygame  # noqa: E402


def main():
    src, out, w, h, bpp, stride = sys.argv[1], sys.argv[2], *map(int, sys.argv[3:7])
    pygame.init()
    img = pygame.image.load(src)
    if img.get_size() != (w, h):
        img = pygame.transform.smoothscale(img.convert(), (w, h))
    rgb = pygame.image.tobytes(img, "RGB")
    rows = []
    for y in range(h):
        row = bytearray()
        line = rgb[y * w * 3:(y + 1) * w * 3]
        for x in range(w):
            r, g, b = line[x * 3:x * 3 + 3]
            if bpp == 16:                       # RGB565, little-endian
                v = ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)
                row += bytes((v & 0xFF, v >> 8))
            elif bpp == 32:                     # XRGB8888, little-endian: B G R X
                row += bytes((b, g, r, 0))
            else:
                sys.exit(f"framebuffer {bpp} bits per pixel: not handled")
        row += bytes(stride - len(row))         # pad each line to the framebuffer's stride
        rows.append(bytes(row))
    with open(out, "wb") as f:
        f.write(b"".join(rows))
    print(f"splash: {w}x{h}, {bpp} bpp, stride {stride} -> {out}")


if __name__ == "__main__":
    main()
