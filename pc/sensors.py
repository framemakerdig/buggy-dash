"""Oil pressure and trans temperature from the Nano's analog inputs (xj_bridge.ino 1.1, Dec 2026; 1.2 pulls open inputs to 5 V).

The engine computer doesn't report either, so the senders are wired straight to the Nano
(docs/build-guide.pdf). Each reading arrives as the sum of 4 analog samples: 0 to 4092.
Both senders run off the Nano's 5 V, the same reference its analog inputs use, so everything
here works in fractions of full scale and a low USB voltage cancels out.
"""

import math

FULL = 4092  # 4 x 1023

# Oil: a 3-wire 0-150 psi sender (1/8 NPT):
# assumed 0.5 V = 0 psi, 4.5 V = 150 psi (10% to 90% of 5 V). Not yet checked against a real gauge.
# Nano firmware 1.2 turns on A0's internal pull-up, so an unplugged sender (or a broken wire) reads 5 V.
# A working sender never goes above 4.5 V. (Before 1.2 an open input floated and showed made-up numbers.)
OIL_PSI_MAX = 150
OIL_LO, OIL_HI = 0.10, 0.90      # fraction of supply at 0 psi and at OIL_PSI_MAX
OIL_SHORT_BELOW = 0.05           # under 0.25 V: signal shorted to ground (a working sender reads 0.5 V at 0 psi)
OIL_OPEN_ABOVE = 0.95            # over 4.75 V: no sender (pulled up to 5 V)

# Trans: 2-wire GM-style thermistor (the common GM coolant temp sensor) against a 2.2k pull-up,
# in parallel with the Nano's own pull-up (on from firmware 1.2, about 35k): 2.07k together.
PULLUP_OHMS = round(1 / (1 / 2200 + 1 / 35000))
# GM curve, (°C, ohms). Check a new sender with a meter: about 2,800 ohms at 77 °F (25 °C).
GM_CURVE = [(-40, 100700), (-30, 52700), (-20, 28680), (-10, 16180), (0, 9420), (10, 5670),
            (20, 3520), (25, 2796), (30, 2238), (40, 1459), (50, 973), (60, 667), (70, 467),
            (80, 332), (90, 241), (100, 177)]
OPEN_OHMS = 150000               # colder than -40: unplugged
SHORT_OHMS = 30                  # hotter than ~150 °C: shorted to ground


def oil_psi(raw):
    """(psi, problem): psi is None when the sender looks unplugged or shorted."""
    frac = raw / FULL
    if frac > OIL_OPEN_ABOVE:
        return None, "NO SENSOR"
    if frac < OIL_SHORT_BELOW:
        return None, "SHORTED"
    psi = (frac - OIL_LO) / (OIL_HI - OIL_LO) * OIL_PSI_MAX
    return round(max(0.0, min(OIL_PSI_MAX, psi)), 1), ""


def thermistor_c(ohms):
    """°C from the GM curve: straight lines between points on a log scale, beta beyond the ends."""
    pts = GM_CURVE
    if ohms >= pts[0][1]:
        (c1, r1), (c2, r2) = pts[0], pts[1]
    elif ohms <= pts[-1][1]:
        (c1, r1), (c2, r2) = pts[-2], pts[-1]
    else:
        for (c1, r1), (c2, r2) in zip(pts, pts[1:]):
            if r2 <= ohms <= r1:
                break
    k1, k2 = c1 + 273.15, c2 + 273.15
    beta = math.log(r1 / r2) / (1 / k1 - 1 / k2)
    return 1 / (1 / k1 + math.log(ohms / r1) / beta) - 273.15


def trans_f(raw):
    """(°F, problem): °F is None when the sender looks unplugged or shorted."""
    if raw >= FULL - 2:
        return None, "NO SENSOR"
    ohms = PULLUP_OHMS * raw / (FULL - raw)
    if ohms >= OPEN_OHMS:
        return None, "NO SENSOR"
    if ohms <= SHORT_OHMS:
        return None, "SHORTED"
    return round(thermistor_c(ohms) * 9 / 5 + 32), ""


def raw_for_psi(psi):
    """The reading a working sender gives at `psi` (for the simulated Jeep)."""
    return round((OIL_LO + psi / OIL_PSI_MAX * (OIL_HI - OIL_LO)) * FULL)


def raw_for_f(f):
    """The reading a GM sender gives at `f` °F (for the simulated Jeep)."""
    lo, hi = 1.0, 1e6
    for _ in range(60):                     # bisect the curve for the resistance
        mid = math.sqrt(lo * hi)
        if thermistor_c(mid) * 9 / 5 + 32 > f:
            lo = mid
        else:
            hi = mid
    ohms = math.sqrt(lo * hi)
    return round(FULL * ohms / (ohms + PULLUP_OHMS))
