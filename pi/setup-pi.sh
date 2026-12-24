#!/bin/bash
# Sets up the buggy dash on a Raspberry Pi 4 with Raspberry Pi OS Lite (64-bit). One script, then reboot:
#
#   sudo pi/setup-pi.sh
#   sudo reboot
#
# The dash then starts by itself every time the Pi gets power. Safe to run again.
#   --wifi-off    start with Wi-Fi off (the dash's SETTINGS page can switch it back on)
#
# What it changes: installs Python and pygame, starts the dash as a service, shows a boot picture, hides the boot
# messages and the login prompt on the screen, turns off services a dash doesn't need, turns Bluetooth off, and lets
# the dash shut the Pi down after an hour with the engine off. SSH is left as it is.
# The original boot files are kept next to the new ones, ending in .before-xj.
set -euo pipefail

WIFI=1
for a in "$@"; do
    case "$a" in
        --wifi-off) WIFI=0 ;;
        *) echo "unknown option: $a"; exit 1 ;;
    esac
done
[ "$(id -u)" -eq 0 ] || { echo "run it with sudo:  sudo pi/setup-pi.sh"; exit 1; }

REPO="$(cd "$(dirname "$0")/.." && pwd -P)"
USER_NAME="${SUDO_USER:-$(stat -c %U "$REPO")}"
BOOT=/boot/firmware
[ -d "$BOOT" ] || BOOT=/boot
CONFIG="$BOOT/config.txt"
CMDLINE="$BOOT/cmdline.txt"
[ -f "$CONFIG" ] && [ -f "$CMDLINE" ] || { echo "no $CONFIG: this script is for a Raspberry Pi"; exit 1; }
echo "== dash folder $REPO, user $USER_NAME, boot files in $BOOT"

say() { echo; echo "== $*"; }

# ---------------------------------------------------------------- packages
say "packages (needs the internet)"
apt-get update
apt-get install -y --no-install-recommends python3-venv python3-pip python3-gpiozero python3-lgpio \
    rfkill bluez pi-bluetooth \
    fontconfig fonts-dejavu-core libsdl2-2.0-0 libdrm2 libgbm1 libegl1 libgles2 libudev1

# ---------------------------------------------------------------- python + pygame
say "python environment"
for g in video render input dialout gpio tty netdev; do
    if getent group "$g" >/dev/null; then usermod -aG "$g" "$USER_NAME"; fi
done
if [ ! -x "$REPO/.venv/bin/python" ]; then
    sudo -u "$USER_NAME" python3 -m venv --system-site-packages "$REPO/.venv"
fi
sudo -u "$USER_NAME" "$REPO/.venv/bin/pip" install -q -r "$REPO/pc/requirements.txt"
systemctl stop xj-dash.service 2>/dev/null || true      # it holds the screen, which would fail the check below
test_kms() {
    SDL_VIDEODRIVER=kmsdrm sudo -u "$USER_NAME" -E "$REPO/.venv/bin/python" -c \
        "import pygame; pygame.display.init(); print('pygame draws with', pygame.display.get_driver())" 2>/dev/null
}
if ! test_kms; then
    echo "building pygame against the Pi's own SDL (takes a few minutes)"
    apt-get install -y --no-install-recommends build-essential python3-dev libsdl2-dev libsdl2-image-dev \
        libsdl2-mixer-dev libsdl2-ttf-dev libportmidi-dev libfreetype-dev libjpeg-dev libpng-dev
    sudo -u "$USER_NAME" "$REPO/.venv/bin/pip" install -q --force-reinstall --no-binary pygame-ce "pygame-ce>=2.5"
    test_kms || echo "!! pygame can't open the screen: is its ribbon connected? Power off, reseat it, run this again"
fi

# ---------------------------------------------------------------- config.txt (firmware)
say "config.txt: no rainbow splash, no boot delay, no sound"
[ -e "$CONFIG.before-xj" ] || cp "$CONFIG" "$CONFIG.before-xj"
sed -i '/^# >>> xj-dash/,/^# <<< xj-dash/d' "$CONFIG"
sed -i 's/^camera_auto_detect=1/camera_auto_detect=0/; s/^dtparam=audio=on/dtparam=audio=off/' "$CONFIG"
{
    echo "# >>> xj-dash (pi/setup-pi.sh)"
    echo "[all]"
    echo "disable_splash=1"
    echo "boot_delay=0"
    echo "avoid_warnings=1"
    echo "initial_turbo=30"
    echo "# <<< xj-dash"
} >> "$CONFIG"

# ---------------------------------------------------------------- cmdline.txt (kernel): no messages, no cursor
say "cmdline.txt: quiet boot"
[ -e "$CMDLINE.before-xj" ] || cp "$CMDLINE" "$CMDLINE.before-xj"
line=""
for w in $(head -n1 "$CMDLINE"); do
    case "$w" in
        console=tty1) w=console=tty3 ;;                 # boot messages off the dash screen
        quiet|splash|loglevel=*|logo.nologo|vt.global_cursor_default=*|consoleblank=*) continue ;;
    esac
    line="$line $w"
done
line="${line# } quiet loglevel=3 logo.nologo vt.global_cursor_default=0 consoleblank=0"
echo "$line" > "$CMDLINE"
echo "$line"

# ---------------------------------------------------------------- services a dash doesn't need
say "switching off services"
for unit in getty@tty1.service \
            NetworkManager-wait-online.service systemd-networkd-wait-online.service ModemManager.service \
            triggerhappy.service triggerhappy.socket \
            apt-daily.timer apt-daily-upgrade.timer man-db.timer e2scrub_all.timer \
            dphys-swapfile.service rpi-eeprom-update.service keyboard-setup.service; do
    systemctl disable --now "$unit" >/dev/null 2>&1 || true
    systemctl mask "$unit" >/dev/null 2>&1 || true
done
# cloud-init only applies Imager's first-boot settings; after that it just costs time at every start
if [ -d /etc/cloud ]; then touch /etc/cloud/cloud-init.disabled; fi

# ---------------------------------------------------------------- Wi-Fi and Bluetooth buttons on the SETTINGS page
echo 'KERNEL=="rfkill", GROUP="netdev", MODE="0664"' > /etc/udev/rules.d/60-xj-rfkill.rules
if [ -e /dev/rfkill ]; then chgrp netdev /dev/rfkill || true; chmod 0664 /dev/rfkill || true; fi
rfkill block bluetooth 2>/dev/null || true
if [ "$WIFI" -eq 1 ]; then rfkill unblock wifi 2>/dev/null || true; else rfkill block wifi 2>/dev/null || true; fi

# ---------------------------------------------------------------- shut down after an hour with the engine off
say "idle shutdown"
echo "$USER_NAME ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff" > /tmp/xj-poweroff
visudo -c -q -f /tmp/xj-poweroff || { echo "!! sudoers rule invalid: stopping"; exit 1; }
install -m 440 -o root -g root /tmp/xj-poweroff /etc/sudoers.d/xj-poweroff
rm -f /tmp/xj-poweroff
# Pi 4 firmware: really cut the power when shut down, so a forgotten switch draws very little
if command -v rpi-eeprom-config >/dev/null; then
    cur=$(rpi-eeprom-config || true)
    if [ -z "$cur" ]; then
        echo "   couldn't read the firmware settings: left as they are"
    elif echo "$cur" | grep -q "^POWER_OFF_ON_HALT=1"; then
        echo "   firmware already set"
    else
        { echo "$cur" | grep -v -E "^(POWER_OFF_ON_HALT|WAKE_ON_GPIO)="; echo "POWER_OFF_ON_HALT=1"; echo "WAKE_ON_GPIO=0"; } > /tmp/xj-eeprom.txt
        rpi-eeprom-config --apply /tmp/xj-eeprom.txt || echo "   firmware setting not applied: the dash works without it"
    fi
fi

# ---------------------------------------------------------------- boot picture
say "boot picture (pi/splash.png)"
install -d /usr/local/share/xj-dash
install -m 755 "$REPO/pi/xj-splash.sh" /usr/local/bin/xj-splash
if [ -r /sys/class/graphics/fb0/virtual_size ]; then
    IFS=, read -r FW FH < /sys/class/graphics/fb0/virtual_size
    # one file per pixel format: the screen is 32 bit early in the boot and 16 bit once the display driver is up
    for BPP in 16 32; do
        sudo -u "$USER_NAME" "$REPO/.venv/bin/python" "$REPO/pi/make_splash_raw.py" "$REPO/pi/splash.png" \
            /tmp/xj-splash-$BPP.raw "$FW" "$FH" "$BPP" "$((FW * BPP / 8))"
        install -m 644 /tmp/xj-splash-$BPP.raw /usr/local/share/xj-dash/splash-$BPP.raw
        rm -f /tmp/xj-splash-$BPP.raw
    done
else
    echo "!! no screen found: connect it and run this script again for the boot picture"
fi
install -m 644 "$REPO/pi/xj-splash.service" /etc/systemd/system/xj-splash.service

# ---------------------------------------------------------------- the dash itself
say "dash service"
sed -e "s#@USER@#$USER_NAME#g" -e "s#@REPO@#$REPO#g" "$REPO/pi/xj-dash.service" > /etc/systemd/system/xj-dash.service
systemctl daemon-reload
systemctl enable xj-splash.service xj-dash.service

say "done. Restart to see the dash:  sudo reboot"
