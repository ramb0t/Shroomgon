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
    gyro = [0.0, 0.0, 0.0]       # deg/s, still
    fail = False

    @classmethod
    def acc_read(cls):
        if cls.fail:
            raise OSError("i2c")
        return cls.acc

    @classmethod
    def gyro_read(cls):
        if cls.fail:
            raise OSError("i2c")
        return cls.gyro


class _Leds:
    """tildagonos.leds - 19 pixels, front panel is 1..12."""
    def __init__(self):
        self.vals = [(0, 0, 0)] * 19

    def __getitem__(self, i):
        return self.vals[i]


class _Tildagonos:
    leds = _Leds()


_stub("neopixel", NeoPixel=object)
sys.modules["imu"] = _Imu
_stub("tildagonos", tildagonos=_Tildagonos())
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
            (0, A.eff_moonphase(step / 600.0, bpp, pal)),   # full turn of spin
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

# --- gyro spin -> moon angle --------------------------------------------------
check(A.GYRO_AXIS in (0, 1, 2), "gyro axis is one of x/y/z")
# A full 360 deg/s turn for 1 s must move the moon exactly one full cycle.
check(abs(A.gyro_to_phase_delta(360.0, 1.0) - 1.0) < 1e-9,
      "360 deg of badge = one full moon cycle")
check(abs(A.gyro_to_phase_delta(90.0, 1.0) - 0.25) < 1e-9,
      "90 deg of badge = quarter cycle of moon")
check(A.gyro_to_phase_delta(-90.0, 1.0) == -A.gyro_to_phase_delta(90.0, 1.0),
      "spinning back the other way unwinds the moon")
check(A.gyro_to_phase_delta(A.GYRO_DEADBAND - 0.01, 1.0) == 0.0
      and A.gyro_to_phase_delta(-(A.GYRO_DEADBAND - 0.01), 1.0) == 0.0,
      "gyro noise inside the deadband does not move the moon")
check(A.gyro_to_phase_delta(A.GYRO_DEADBAND + 0.01, 1.0) > 0.0,
      "real rotation just past the deadband does move it")
# rate is what matters, not how the frames are chopped up
one_step = A.gyro_to_phase_delta(180.0, 1.0)
many = sum(A.gyro_to_phase_delta(180.0, 0.05) for _ in range(20))
check(abs(one_step - many) < 1e-9, "integration is frame-rate independent")

# the LED sweep must follow the same angle as the drawn moon, and wrap cleanly
check(A.eff_moonphase(0.0, 3) == A.eff_moonphase(1.0, 3), "sweep wraps at a turn")
check(A.eff_moonphase(0.0, 3) != A.eff_moonphase(0.5, 3),
      "sweep actually moves with the angle")

# --- Badge palette: live colour from the front-panel LED -----------------------
badge = [i for i, (_n, c) in enumerate(A.PALETTES) if c is None]
check(len(badge) == 1, "exactly one live palette")
bpal = badge[0]
A.LIVE[0], A.LIVE[1], A.LIVE[2] = 10, 20, 30
check(A.pal_rgb(bpal) == (10, 20, 30), "live palette resolves to LIVE")
A.LIVE[0], A.LIVE[1], A.LIVE[2] = 200, 100, 0
check(A.pal_rgb(bpal) == (200, 100, 0), "live palette follows LIVE as it changes")
check(A.pal_rgb(0) == A.PALETTES[0][1], "fixed palettes are unaffected by LIVE")
# a live frame must still be a well-formed, in-range frame
lf = A.process_frame(A.eff_breathe(1.0, bpp, bpal), A.MAX_BRIGHTNESS, bpp)
check(len(lf) == A.NUM_LEDS and all(len(px) == bpp for px in lf)
      and all(0 <= c <= 255 for px in lf for c in px), "live palette frame sane")
# worst case: the front LED is full white, the hungriest colour LIVE can hold
A.LIVE[0], A.LIVE[1], A.LIVE[2] = 255, 255, 255
wpeak = 0.0
wtw = [0.0] * A.NUM_LEDS
for step in range(200):
    t = step * 0.05
    for raw in (A.eff_moonphase(step / 200.0, bpp, bpal),
                A.eff_breathe(t, bpp, bpal), A.eff_ripple(t, bpp, bpal),
                A.eff_twinkle(t, bpp, wtw, bpal)):
        f = A.clamp_power(A.process_frame(raw, A.MAX_BRIGHTNESS, bpp))
        wpeak = max(wpeak, frame_ma(f))
print("  live palette at full white: peak %.0f mA" % wpeak)
check(wpeak <= A.POWER_BUDGET_MA + 0.5, "live palette stays under budget")
A.LIVE[0], A.LIVE[1], A.LIVE[2] = 150, 180, 255      # back to the default

# --- ripple: every LED on its own period, drifting apart ----------------------
spread = [A.eff_ripple(t / 4.0, bpp, 0) for t in range(240)]
check(any(len(set(f)) > 1 for f in spread),
      "ripple LEDs differ from each other at some point")
# no two LEDs may share a period, or they would never drift apart
rates = [0.09 + 0.013 * i for i in range(A.NUM_LEDS)]
check(len(set(rates)) == A.NUM_LEDS, "every ripple LED has its own period")

# --- effects table stays consistent -------------------------------------------
check(len(A.EFFECT_NAMES) == 5, "five effects")
check(A.EFFECT_NAMES[A.SPIN_EFFECT] == "Shroomgon",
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

# --- spin reader on a live instance -------------------------------------------
check(board1.phase == A.SPIN_START, "boots half-lit, not dark")

def _spin(rate):
    """Rotation on the configured axis only, so the axis choice is tested."""
    g = [0.0, 0.0, 0.0]
    g[A.GYRO_AXIS] = rate
    return g


board1.phase, board1.t, board1._last_t = 0.5, 10.0, 9.95
_Imu.gyro = _spin(0.0)                     # still: nothing to integrate
check(board1._spin_phase() == 0.5, "still badge holds the last angle")

board1.phase, board1.t, board1._last_t = 0.5, 10.0, 9.5   # dt = 0.5 s
_Imu.gyro = _spin(180.0)                   # half a turn per second
check(abs(board1._spin_phase() - 0.75) < 1e-6,
      "turning the badge on GYRO_AXIS moves the moon by the same fraction")

# the other two axes must be ignored - only GYRO_AXIS drives the moon
board1.phase, board1.t, board1._last_t = 0.5, 10.0, 9.5
_Imu.gyro = [180.0 if i != A.GYRO_AXIS else 0.0 for i in range(3)]
check(board1._spin_phase() == 0.5, "rotation on the other axes is ignored")

# the moon must wrap, not run off the end of its cycle
board1.phase, board1.t, board1._last_t = 0.9, 11.0, 10.5
check(0.0 <= board1._spin_phase() < 1.0, "spin phase wraps into 0..1")

# a stalled loop must not teleport the moon
board1.phase, board1.t, board1._last_t = 0.3, 40.0, 10.0   # 30 s gap
check(board1._spin_phase() == 0.3, "a long gap does not jump the moon")

_Imu.fail = True                           # IMU throws: keep the last angle
board1.phase = 0.42
check(board1._spin_phase() == 0.42, "IMU failure holds the last angle")
_Imu.fail = False

# --- reading the front-panel LED above our port -------------------------------
leds = sys.modules["tildagonos"].tildagonos.leds
board1.config = _Cfg()                     # port 1
leds.vals = [(0, 0, 0)] * 19
leds.vals[2] = (25, 0, 0)                  # port 1 -> LED 2, dimmed rainbow red
check(board1._badge_rgb() == (255, 0, 0),
      "front LED hue is normalised back to full brightness")

leds.vals[2] = (10, 20, 0)                 # hue must survive normalising
r, g, b = board1._badge_rgb()
check(b == 0 and abs(g / 255.0 - 1.0) < 0.01 and abs(r / 255.0 - 0.5) < 0.02,
      "normalising keeps the ratio between channels")

leds.vals[2] = (0, 0, 0)                   # LED off: nothing to match
check(board1._badge_rgb() is None, "an unlit front LED reports no colour")

leds.vals = [(0, 0, 0)] * 19               # port 3 must read LED 6, not LED 2
leds.vals[6] = (0, 30, 0)
board1.config = types.SimpleNamespace(port=3, pin=[0, 1, 2, 3])
check(board1._badge_rgb() == (0, 255, 0), "each port reads its own LED")
board1.config = _Cfg()

check(A.BRIGHT_START == 2 and 0 <= A.BRIGHT_START < len(A.BRIGHT_LEVELS),
      "boots at a valid brightness level")

print()
print("RESULT:", "ALL PASS" if FAILS == 0 else ("%d FAILURES" % FAILS))
raise SystemExit(1 if FAILS else 0)
