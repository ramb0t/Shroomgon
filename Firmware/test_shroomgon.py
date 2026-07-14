#!/usr/bin/env python3
# Standalone validation of Shroomgon animation + power maths.
# Runs under plain CPython (or the unix micropython port). No badge hardware.
#   $ python3 test_shroomgon.py
#
# app.py imports badge-only modules at top; we stub them in sys.modules so we
# can import the real file and exercise its pure helpers (gamma, power clamp,
# effect frame generation) unchanged.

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


_stub("neopixel", NeoPixel=object)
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
      BUTTON_TYPES={"CONFIRM": 1, "CANCEL": 2, "UP": 3})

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

# --- every effect, every frame, over time, stays under budget -----------------
bpp = A.BYTES_PER_PIXEL
peak = 0.0
tw = [0.0] * A.NUM_LEDS
for step in range(600):            # ~ many seconds of animation
    t = step * 0.05
    for eff, raw in (
        (0, A.eff_moonphase(t, bpp)),
        (1, A.eff_breathe(t, bpp)),
        (2, A.eff_twinkle(t, bpp, tw)),
    ):
        frame = A.clamp_power(A.process_frame(raw, A.MAX_BRIGHTNESS, bpp))
        ma = frame_ma(frame)
        peak = max(peak, ma)
        if ma > A.POWER_BUDGET_MA + 0.5:
            check(False, "effect %d exceeded budget: %.1f mA" % (eff, ma))
            break
        # frame shape sanity
        if len(frame) != A.NUM_LEDS or any(len(px) != bpp for px in frame):
            check(False, "effect %d bad frame shape" % eff)
            break
        if any(c < 0 or c > 255 for px in frame for c in px):
            check(False, "effect %d channel out of range" % eff)
            break
print("  peak observed across all effects: %.0f mA (budget %d)"
      % (peak, A.POWER_BUDGET_MA))
check(peak <= A.POWER_BUDGET_MA + 0.5, "all effects/frames under budget")

# --- brightness cap honoured: processed <= gamma(255*MAX_BRIGHTNESS) ----------
solid = [(255, 255, 255) if bpp == 3 else (255, 255, 255, 255)
         for _ in range(A.NUM_LEDS)]
proc = A.process_frame(solid, A.MAX_BRIGHTNESS, bpp)
cap = A.GAMMA[int(255 * A.MAX_BRIGHTNESS)]
check(all(c <= cap for px in proc for c in px),
      "no channel exceeds brightness-capped gamma value (%d)" % cap)

# --- clamp is a no-op when already under budget -------------------------------
dim = A.process_frame(A.eff_breathe(0.0, bpp), 0.1, bpp)
check(A.clamp_power(dim) == dim, "clamp no-op below budget")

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

print()
print("RESULT:", "ALL PASS" if FAILS == 0 else ("%d FAILURES" % FAILS))
raise SystemExit(1 if FAILS else 0)
