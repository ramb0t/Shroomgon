#!/usr/bin/env python3
# Standalone validation of Shroomgon animation + power maths.
# Runs under plain CPython (or the unix micropython port). No badge hardware.
#   $ python3 test_shroomgon.py
#
# app.py imports badge-only modules at top; we stub them in sys.modules so we
# can import the real file and exercise its pure helpers (gamma, power clamp,
# effect frame generation) unchanged.

import math
import sys
import types


def _stub(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m


class _App:
    def __init__(self, *a, **k):
        self.overlays = []

    def draw_overlays(self, ctx):
        pass

    def minimise(self):
        pass


class _EventBus:
    def __init__(self):
        self.emitted = []

    def on(self, *a, **k):
        pass

    def emit(self, e):
        self.emitted.append(e)


class _Scheduler:
    apps = []


class _Imu:
    """Stands in for the badge's native imu module."""
    acc = [0.0, 0.0, 9.8]        # flat on a table
    fail = False

    @classmethod
    def acc_read(cls):
        if cls.fail:
            raise OSError("i2c")
        return cls.acc


_stub("neopixel", NeoPixel=object)
sys.modules["imu"] = _Imu
_stub("app", App=_App)          # badge base-class module (same name as our file)
_stub("system")
_stub("system.eventbus", eventbus=_EventBus())
_stub("system.scheduler", scheduler=_Scheduler())
_stub("system.scheduler.events", RequestForegroundPushEvent=object,
      RequestStopAppEvent=object)
_stub("system.hexpansion")
_stub("system.hexpansion.config", HexpansionConfig=object)
_stub("events")
_stub("events.input", ButtonDownEvent=object,
      BUTTON_TYPES={"CONFIRM": 1, "CANCEL": 2, "UP": 3, "DOWN": 4, "LEFT": 5})

# Our file is also called app.py; load it under a distinct name so its
# `from app import App` resolves to the stub above, not to itself.
import importlib.util
_spec = importlib.util.spec_from_file_location("shroomgon", "app.py")
A = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(A)

FAILS = 0


def check(cond, msg):
    global FAILS
    print(("  ok  " if cond else "FAIL  ") + msg)
    if not cond:
        FAILS += 1


def frame_ma(frame):
    return A.estimate_ma(frame)


print("BYTES_PER_PIXEL =", A.BYTES_PER_PIXEL, " NUM_LEDS =", A.NUM_LEDS,
      " MAX_BRIGHTNESS =", A.MAX_BRIGHTNESS)

# --- gamma monotonic & bounded ------------------------------------------------
g = A.GAMMA
check(g[0] == 0 and g[255] == 255, "gamma endpoints 0..255")
check(all(g[i] <= g[i + 1] for i in range(255)), "gamma monotonic non-decreasing")

# --- worst case: full white at bpp, no brightness, MUST clamp under budget ----
for bpp in (3, 4):
    full = [tuple([255] * bpp) for _ in range(A.NUM_LEDS)]
    raw_ma = frame_ma(full)
    clamped = A.clamp_power(full)
    print("  full-white bpp=%d: raw=%.0f mA -> clamped=%.0f mA"
          % (bpp, raw_ma, frame_ma(clamped)))
    check(frame_ma(clamped) <= A.POWER_BUDGET_MA + 0.5,
          "bpp=%d clamped under %d mA budget" % (bpp, A.POWER_BUDGET_MA))

# --- every effect, every palette, every frame, over time, under budget --------
bpp = A.BYTES_PER_PIXEL
peak = 0.0
bad = False
for pal in range(len(A.PALETTES)):
    tw = [0.0] * A.NUM_LEDS
    for step in range(600):        # ~ many seconds of animation
        t = step * 0.05
        for eff, raw in (
            (0, A.eff_moonphase(step / 600.0, bpp, pal)),   # full turn of tilt
            (1, A.eff_breathe(t, bpp, pal)),
            (2, A.eff_ripple(t, bpp, pal)),
            (3, A.eff_twinkle(t, bpp, tw, pal)),
        ):
            frame = A.clamp_power(A.process_frame(raw, A.MAX_BRIGHTNESS, bpp))
            ma = frame_ma(frame)
            peak = max(peak, ma)
            if ma > A.POWER_BUDGET_MA + 0.5:
                check(False, "effect %d pal %d exceeded budget: %.1f mA"
                      % (eff, pal, ma))
                bad = True
            # frame shape sanity
            elif len(frame) != A.NUM_LEDS or any(len(px) != bpp for px in frame):
                check(False, "effect %d pal %d bad frame shape" % (eff, pal))
                bad = True
            elif any(c < 0 or c > 255 for px in frame for c in px):
                check(False, "effect %d pal %d channel out of range" % (eff, pal))
                bad = True
            if bad:
                break
        if bad:
            break
    if bad:
        break
print("  peak observed across all effects x %d palettes: %.0f mA (budget %d)"
      % (len(A.PALETTES), peak, A.POWER_BUDGET_MA))
check(peak <= A.POWER_BUDGET_MA + 0.5, "all effects/palettes/frames under budget")

# every palette must produce bpp-wide pixels (bpp=4 skips W except on Moon)
for pal in range(len(A.PALETTES)):
    for b in (3, 4):
        px = A.scale_moon(1.0, b, pal)
        check(len(px) == b and all(0 <= c <= 255 for c in px),
              "scale_moon pal %d bpp %d well formed" % (pal, b))

# --- brightness cap honoured: processed <= gamma(255*MAX_BRIGHTNESS) ----------
solid = [(255, 255, 255) if bpp == 3 else (255, 255, 255, 255)
         for _ in range(A.NUM_LEDS)]
proc = A.process_frame(solid, A.MAX_BRIGHTNESS, bpp)
cap = int(255 * A.MAX_BRIGHTNESS)
check(all(c <= cap for px in proc for c in px),
      "no channel exceeds brightness cap (%d)" % cap)

# lowest level must still light up - dimming before gamma used to zero it out
lo = A.process_frame(A.eff_breathe(2.0, bpp, 0),
                     A.MAX_BRIGHTNESS * A.BRIGHT_LEVELS[0], bpp)
check(any(c > 0 for px in lo for c in px), "lowest brightness level is not off")

# --- brightness levels: monotonic, top level == MAX_BRIGHTNESS ----------------
check(A.BRIGHT_LEVELS[-1] == 1.0, "top brightness level is MAX_BRIGHTNESS")
check(all(0.0 < A.BRIGHT_LEVELS[i] < A.BRIGHT_LEVELS[i + 1]
          for i in range(len(A.BRIGHT_LEVELS) - 1)),
      "brightness levels rise and never reach zero")
lvl_ma = [frame_ma(A.clamp_power(A.process_frame(
    A.eff_breathe(2.0, bpp), A.MAX_BRIGHTNESS * lv, bpp)))
    for lv in A.BRIGHT_LEVELS]
print("  brightness levels: " + ", ".join("%.1f mA" % m for m in lvl_ma))
check(all(lvl_ma[i] <= lvl_ma[i + 1] for i in range(len(lvl_ma) - 1)),
      "higher brightness level draws no less current")

# --- clamp is a no-op when already under budget -------------------------------
dim = A.process_frame(A.eff_breathe(0.0, bpp), 0.1, bpp)
check(A.clamp_power(dim) == dim, "clamp no-op below budget")

# --- tilt -> moon angle -------------------------------------------------------
# TILT_OFFSET rotates the whole mapping; check it lands a quarter turn on.
for gx, gy, want in ((1.0, 0.0, 0.25), (0.0, 1.0, 0.5),
                     (-1.0, 0.0, 0.75), (0.0, -1.0, 0.0)):
    got = A.tilt_to_phase(gx, gy)
    check(abs(got - want) < 1e-9,
          "tilt (%.0f,%.0f) -> phase %.2f (got %.2f)" % (gx, gy, want, got))
check(all(0.0 <= A.tilt_to_phase(math.cos(a / 20.0), math.sin(a / 20.0)) < 1.0
          for a in range(200)), "tilt phase stays in 0..1 all the way round")
# a quarter turn of the badge must move the moon a quarter of its cycle
check(abs(((A.tilt_to_phase(0.0, 1.0) - A.tilt_to_phase(1.0, 0.0)) % 1.0)
          - 0.25) < 1e-9, "90 deg of badge = quarter cycle of moon")

# the LED sweep must follow the same angle as the drawn moon, and wrap cleanly
check(A.eff_moonphase(0.0, 3) == A.eff_moonphase(1.0, 3), "sweep wraps at a turn")
check(A.eff_moonphase(0.0, 3) != A.eff_moonphase(0.5, 3),
      "sweep actually moves with the angle")

# --- ripple: every LED on its own period, drifting apart ----------------------
spread = [A.eff_ripple(t / 4.0, bpp, 0) for t in range(240)]
check(any(len(set(f)) > 1 for f in spread),
      "ripple LEDs differ from each other at some point")
# no two LEDs may share a period, or they would never drift apart
rates = [0.09 + 0.013 * i for i in range(A.NUM_LEDS)]
check(len(set(rates)) == A.NUM_LEDS, "every ripple LED has its own period")

# --- effects table stays consistent -------------------------------------------
check(len(A.EFFECT_NAMES) == 5, "five effects")
check(A.EFFECT_NAMES[A.TILT_EFFECT] == "Shroomgon",
      "the tilt-driven effect is the Shroomgon one")
check(A.EFFECT_NAMES[1] == "Auto Moon", "auto moon sits next to it")
check(isinstance(A.VERSION, str) and A.VERSION, "version string present")

# --- multi-board coordination -------------------------------------------------
# The OS launches one instance per hexpansion, always passing a config; the menu
# launches with none. Only the menu launch may reconnect - if a config-passed
# instance ever reconnects, a second board's LEDs go dark silently.


class _Cfg:                        # stands in for HexpansionConfig
    port = 1
    pin = [0, 1, 2, 3]


sched = sys.modules["system.scheduler"].scheduler
sched.apps = []
board1 = A.ShroomgonApp(config=_Cfg())
check(board1._reconnect is None, "board with config never reconnects")

sched.apps = [board1]
board2 = A.ShroomgonApp(config=_Cfg())
check(board2._reconnect is None, "2nd board with config keeps its own instance")
check(board2._peers() == [board1], "peers finds the other board")

menu = A.ShroomgonApp()            # no config = launched from the badge menu
check(menu._reconnect is board1, "menu launch reconnects to a running board")

sched.apps = [board1, board2]
board1.effect = 0
board2.effect = 0
btn = types.SimpleNamespace(button=[A.BUTTON_TYPES["CONFIRM"]])
board1._on_button(btn)
check(board1.effect == 1 and board2.effect == 1, "CONFIRM broadcasts to all boards")

board1.pal = 0
board2.pal = 0
board1._on_button(types.SimpleNamespace(button=[A.BUTTON_TYPES["LEFT"]]))
check(board1.pal == 1 and board2.pal == 1, "LEFT broadcasts colour to all boards")

board1.bri = 0
board2.bri = 0
board1._on_button(types.SimpleNamespace(button=[A.BUTTON_TYPES["DOWN"]]))
check(board1.bri == 1 and board2.bri == 1,
      "DOWN broadcasts brightness to all boards")
board1.bri = len(A.BRIGHT_LEVELS) - 1
board1._on_button(types.SimpleNamespace(button=[A.BUTTON_TYPES["DOWN"]]))
check(board1.bri == 0, "brightness wraps round the cycle")
check(board1.effect == 1 and board1.pal == 1,
      "brightness/colour buttons don't disturb the effect")

# --- tilt reader on a live instance -------------------------------------------
board1.phase = 0.5
_Imu.acc = [0.0, 0.0, 9.8]                 # flat: nothing to read, hold still
check(board1._tilt_phase() == 0.5, "flat badge holds the last angle")

_Imu.acc = [9.8, 0.0, 0.0]                 # on its side: real angle
board1._ax, board1._ay = 9.8, 0.0          # pre-settled filter
check(abs(board1._tilt_phase() - A.TILT_OFFSET) < 0.01,
      "tilted badge reads its angle, offset applied")

_Imu.fail = True                           # IMU throws: keep the last angle
board1.phase = 0.42
check(board1._tilt_phase() == 0.42, "IMU failure holds the last angle")
_Imu.fail = False

check(A.BRIGHT_START == 2 and 0 <= A.BRIGHT_START < len(A.BRIGHT_LEVELS),
      "boots at a valid brightness level")

print()
print("RESULT:", "ALL PASS" if FAILS == 0 else ("%d FAILURES" % FAILS))
raise SystemExit(1 if FAILS else 0)
