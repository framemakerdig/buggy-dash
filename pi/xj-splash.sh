#!/bin/sh
# Copy the boot picture to the screen (pi/xj-splash.service). setup-pi.sh makes one raw file per pixel format.
# The screen changes format during boot (found Dec 11): first the firmware's simple framebuffer (32 bit), then
# the real display driver takes over (16 bit) and clears it. A file in the wrong format shows up scrambled, so
# pick the file by the format of the moment, and draw again when the format changes, until the dash takes over.
DIR=/usr/local/share/xj-dash
FB=/sys/class/graphics/fb0
draw() {
    bpp=$(cat $FB/bits_per_pixel 2>/dev/null) || return 1
    [ -r "$DIR/splash-$bpp.raw" ] && [ -w /dev/fb0 ] && cat "$DIR/splash-$bpp.raw" > /dev/fb0 2>/dev/null
    echo "$bpp$(cat $FB/name 2>/dev/null)"
}
i=0; last=""
while [ $i -lt 100 ]; do                       # ~10 s at most; the dash is drawing by then
    [ -e /run/xj-dash/drawing ] && exit 0      # the dash has the screen
    now="$(cat $FB/bits_per_pixel 2>/dev/null)$(cat $FB/name 2>/dev/null)"
    if [ -n "$now" ] && [ "$now" != "$last" ]; then draw >/dev/null && last="$now"; fi
    sleep 0.1; i=$((i + 1))
done
exit 0
