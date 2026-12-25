# Buggy dash

A touchscreen dash for a buggy or Jeep with a 1991–95 Jeep engine computer. It shows rpm, coolant, battery, fuel trim and stored fault codes live, and warns you when something is wrong. It runs on a Raspberry Pi 4 with a 7 inch screen, and a $3 Arduino Nano talks to the engine computer.

![The dash](docs/img/dash.png)

**Start here: [the step-by-step build guide (PDF)](docs/build-guide.pdf).** It has the parts list, wiring diagrams and troubleshooting.

## Before you connect anything

**One cavity in the diagnostic plug is 12 volts with the key on. It will kill the Nano.** On the test Jeep its wire is the same color as the ground wire. Measure every cavity with a meter first. The guide and [docs/connector.md](docs/connector.md) show what to expect.

This talks to your engine computer. You use it at your own risk. Keep a real oil pressure gauge.

## Get the files

On a computer: click the green **Code** button above, choose **Download ZIP** and unzip it.

## Try it without a Jeep

Open a terminal in the folder. You need Python 3.

```sh
python3 -m venv .venv
.venv/bin/pip install -r pc/requirements.txt
.venv/bin/python pc/xj_screen5.py --sweep
```

On Windows, use `py -m venv .venv`, then `.venv\Scripts\pip` and `.venv\Scripts\python`. Windows is untested.

## Load the Nano

Open `arduino/xj_bridge/xj_bridge.ino` in the Arduino IDE, choose **Arduino Nano** and click Upload. If it says "not in sync", change Processor to **ATmega328P (Old Bootloader)**.

## Set up the Pi

Start with Raspberry Pi OS Lite (64-bit), the screen connected and Wi-Fi working. On the Pi:

```sh
sudo apt install -y git &&
git clone https://github.com/framemakerdig/buggy-dash.git &&
cd buggy-dash &&
sudo pi/setup-pi.sh &&
sudo reboot
```

The dash starts by itself after that. `pi/setup-pi.sh` lists what it changes at the top.

## Good to know

| To do this | Do this |
|---|---|
| Set alarms, or switch off a sensor you don't have | SETTINGS on the dash |
| Shrink the picture to fit an enclosure | Put left, top, right and bottom margins in `pc/screen_margins.txt`, for example `16 38 16 0` |
| Stop signal dropouts while revving | Delete `pc/rpm_stream.txt` and restart. The tach gets slower |
| Change the idle shutdown | Put the minutes in `pc/idle_off_min.txt` and restart. `0` turns it off |
| Use your own boot picture | Replace `pi/splash.png` (800 × 480), run the setup script again |
| See why the dash didn't start | `journalctl -u xj-dash -b` on the Pi |

## Enclosure

The 3D print files (STL) and the Blender file are in [`enclosure/`](enclosure), with printing notes in its README. Measure your screen before you print.

**Don't print it in PLA.** It starts to soften around 140 °F, which a hot vehicle can reach. Use ASA (best for heat and sun), ABS or PETG.

## What has been tested

- It runs in one buggy with a 1994 Jeep 4.0L computer. The scanner underneath was built on a 1994 Cherokee XJ 4.0L. Other 1991–95 computers of this family (SBEC) are likely but untested.
- Oil pressure and trans temperature are **not proven yet**. They need extra senders, and the readings haven't been checked against real gauges.
- `pi/setup-pi.sh` is a simplified version of the script used in the buggy. **This version hasn't been run on a blank Pi yet.**

## Credits and license

Built on [xj-scanner by MZULALI](https://github.com/MZULALI/xj-scanner), which worked out the three-wire hookup and wrote the scanner. Parameter IDs, formulas, the message sequence and fault code text come from [ChryslerScanner](https://github.com/laszlodaniel/ChryslerScanner) by László Dániel. The fuel-trim scale comes from [AR1972/jeep_2.5L](https://github.com/AR1972/jeep_2.5L).

Changes from xj-scanner, made in December 2026: the touchscreen dash, oil and trans sender support in the Nano firmware, streaming rpm, the beeper and the Raspberry Pi setup. The new code was written with Claude Code.

Free software under the [GPLv3](LICENSE), like the projects it's built on. The files in [`enclosure/`](enclosure) are separate: they're changed from [a design by christinloehner](https://www.thingiverse.com/thing:4834065), based on [one by lewdfinger](https://www.thingiverse.com/thing:2814678), and shared under [Creative Commons Attribution 4.0](https://creativecommons.org/licenses/by/4.0/). The Crawltopia name and logo belong to Crawltopia.
