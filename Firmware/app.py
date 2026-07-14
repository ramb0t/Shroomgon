# Shroomgon - moon hexpansion app (7x SK6812, auto-runs from EEPROM).
import math, random, asyncio, time

VERSION = "1.6"        # shown on screen - check it after a reflash/reinstall

# board config - edit for your board / revision:
LED_PIN_INDEX = 0      # DIN: HS1=config.pin[0] .. HS4=config.pin[3]
NUM_LEDS = 7
BYTES_PER_PIXEL = 3    # 3=RGB SK6812, 4=RGBW (uses W channel)
MAX_BRIGHTNESS = 0.33  # 0..1 soft cap, applied after gamma, before the clamp
# DOWN cycles these x MAX_BRIGHTNESS -> 0.01 .. 0.33. Boots at BRIGHT_START.
BRIGHT_LEVELS = (0.03, 0.27, 0.52, 0.76, 1.0)
BRIGHT_START = 2
# Spin: the moon turns with rotation about one gyro axis, integrated per frame.
GYRO_AXIS = 0          # 0=X (tilt), 1=Y, 2=Z (spin about the screen normal)
GYRO_DEADBAND = 3.0    # deg/s - below this it is sensor noise, hold still
GYRO_SCALE = 1.0       # moon turns per badge turn. Negate to flip direction.
SPIN_START = 0.25      # turns: start half-lit rather than dark
SPIN_MAX_DT = 0.5      # s - ignore gaps longer than this, they would jump
AUTO_RATE = 0.05       # turns/sec for the auto moon: one cycle per 20s
MA_PER_CHANNEL = 20    # power clamp: mA per fully-lit channel
POWER_BUDGET_MA = 450  # keep worst case under this (~600 mA rail)
GAMMA = bytes(int(((i / 255.0) ** 2.6) * 255 + 0.5) for i in range(256))
EFFECT_NAMES = ("Shroomgon", "Auto Moon", "Moonlight", "Ripple", "Twinkle")
SPIN_EFFECT = 0        # only this one follows the badge; the rest auto-cycle
# None = live colour, taken from the badge's own front-panel LED each frame.
PALETTES = (("Moon", (150, 180, 255)), ("Amber", (255, 150, 40)),
            ("Spore", (120, 255, 90)), ("Rose", (255, 80, 140)),
            ("Badge", None))
LIVE = [150, 180, 255]  # what the Badge palette resolves to right now
# Front LEDs are tildagonos.leds[1..12]; port N sits at LED 2N (the notification
# component rotates by (2pi/12)*(2N-1)). Nudge if your board sits off by one.
PORT_LED_OFFSET = 0


def pal_rgb(pal):
    c = PALETTES[pal][1]
    return tuple(LIVE) if c is None else c


def scale_moon(v, bpp, pal=0):
    v = 0.0 if v < 0.0 else 1.0 if v > 1.0 else v
    r, g, b = pal_rgb(pal)
    if bpp == 4:
        # W is a dedicated white LED - only the moon palette wants it lit
        if pal == 0:
            return (0, 0, int(60 * v), int(255 * v))
        return (int(r * v), int(g * v), int(b * v), 0)
    return (int(r * v), int(g * v), int(b * v))


def process_frame(raw, brightness, bpp):
    out = []
    for px in raw:
        chan = []
        for c in px:
            v = 0 if c < 0 else 255 if c > 255 else int(c)
            # gamma first, brightness after: dimming before the gamma curve
            # crushes low levels to zero and skews the colour
            v = int(GAMMA[v] * brightness)
            chan.append(0 if v < 0 else 255 if v > 255 else v)
        while len(chan) < bpp: chan.append(0)
        out.append(tuple(chan[:bpp]))
    return out


def estimate_ma(frame):
    return sum(sum(px) for px in frame) / 255.0 * MA_PER_CHANNEL


def clamp_power(frame, budget=POWER_BUDGET_MA):
    est = estimate_ma(frame)
    if est <= budget or est == 0:
        return frame
    k = budget / est
    return [tuple(int(c * k) for c in px) for px in frame]


def gyro_to_phase_delta(g, dt):
    # deg/s about GYRO_AXIS -> turns of moon. Deadbanded so a resting badge
    # does not creep on sensor noise.
    if -GYRO_DEADBAND < g < GYRO_DEADBAND:
        return 0.0
    return g * dt / 360.0 * GYRO_SCALE


def eff_moonphase(phase, bpp, pal=0):
    center = (phase * NUM_LEDS) % NUM_LEDS
    out = []
    for i in range(NUM_LEDS):
        d = abs(i - center)
        d = min(d, NUM_LEDS - d)
        out.append(scale_moon(1.0 - d / 2.5, bpp, pal))
    return out


def eff_breathe(t, bpp, pal=0):
    b = 0.30 + 0.50 * (0.5 + 0.5 * math.sin(t * 2 * math.pi * 0.12))
    return [scale_moon(b, bpp, pal) for _ in range(NUM_LEDS)]


def eff_ripple(t, bpp, pal=0):
    # every LED breathes on its own period, so they drift out of phase
    out = []
    for i in range(NUM_LEDS):
        rate = 0.09 + 0.013 * i
        b = 0.08 + 0.92 * (0.5 + 0.5 * math.sin(t * 2 * math.pi * rate))
        out.append(scale_moon(b, bpp, pal))
    return out


def eff_twinkle(t, bpp, state, pal=0):
    for i in range(NUM_LEDS):
        state[i] *= 0.90
    if random.random() < 0.35:
        state[random.randrange(NUM_LEDS)] = 0.6 + 0.4 * random.random()
    return [scale_moon(max(0.06, state[i]), bpp, pal) for i in range(NUM_LEDS)]


import neopixel
try:
    import imu                    # native module: gyro_read() -> (x, y, z) deg/s
except ImportError:
    imu = None                    # no IMU: the moon falls back to a slow sweep
from app import App
from system.eventbus import eventbus
from system.scheduler.events import RequestForegroundPushEvent, RequestStopAppEvent
from events.input import ButtonDownEvent, BUTTON_TYPES
from system.hexpansion.config import HexpansionConfig

VID = 0xCA75           # must match prepare_shroomgon.py header
PID = 0x534D


class ShroomgonApp(App):
    def __init__(self, config=None):
        super().__init__()
        self.np = None
        self.effect = 0
        self.pal = 0
        self.bri = BRIGHT_START
        self.t = 0.0
        self.phase = SPIN_START
        self._last_t = 0.0
        self.twinkle_state = [0.0] * NUM_LEDS
        self._pushed = False
        self._msg = ""
        # Menu launch (no config) reconnects to a running board instead of
        # duplicating it. An OS launch always has a config and always keeps its
        # own instance - one per port, so several boards can run at once.
        self._reconnect = self._existing() if config is None else None
        if self._reconnect is not None:
            return
        # Launched from the menu (config=None) but the board may still be
        # plugged in - find our own port so the LEDs work there too.
        if config is None:
            config = self._find_config()
        self.config = config
        eventbus.on(ButtonDownEvent, self._on_button, self)
        if config is not None:
            try:
                self.np = neopixel.NeoPixel(
                    config.pin[LED_PIN_INDEX], NUM_LEDS, bpp=BYTES_PER_PIXEL)
                self._all_off()
            except Exception as e:
                print("shroom led init:", e)
                self.np = None

    def _peers(self):
        from system.scheduler import scheduler
        return [a for a in scheduler.apps
                if a is not self and type(a).__name__ == "ShroomgonApp"]

    def _existing(self):
        p = self._peers()
        return p[0] if p else None

    def _find_config(self):
        from machine import I2C
        from system.hexpansion.util import (detect_eeprom_addr,
                                             read_hexpansion_header)
        for port in range(1, 7):
            try:
                i2c = I2C(port)
                addr, alen = detect_eeprom_addr(i2c)
                if addr is None:
                    continue
                h = read_hexpansion_header(i2c, addr, addr_len=alen)
                if h and h.vid == VID and h.pid == PID:
                    return HexpansionConfig(port)
            except Exception:
                pass
        return None

    def _badge_rgb(self):
        # The front-panel LED above our port. Stored values are the pattern
        # colour x pattern_brightness (0.1 by default), so normalise back up:
        # we want its hue, at our own brightness.
        try:
            from tildagonos import tildagonos
            port = self.config.port if self.config else 1
            led = ((2 * port - 1 + PORT_LED_OFFSET) % 12) + 1
            r, g, b = tildagonos.leds[led][:3]
        except Exception:
            return None
        m = max(r, g, b)
        if m < 1:                       # LED is off: nothing to match
            return None
        k = 255.0 / m
        return (int(r * k + 0.5), int(g * k + 0.5), int(b * k + 0.5))

    def _spin_phase(self):
        if imu is None:
            return (self.t * AUTO_RATE) % 1.0   # no IMU: slow sweep as before
        try:
            g = imu.gyro_read()[GYRO_AXIS]
        except Exception:
            return self.phase
        dt = self.t - self._last_t
        self._last_t = self.t
        if dt <= 0 or dt > SPIN_MAX_DT:     # first tick or a stall: no jump
            return self.phase
        return (self.phase + gyro_to_phase_delta(g, dt)) % 1.0

    def _all_off(self):
        if self.np is None: return
        try:
            self.np.fill((0,) * BYTES_PER_PIXEL)
            self.np.write()
        except Exception:
            pass

    def _render_leds(self):
        if self.np is None: return
        if self.effect <= 1:            # spin-driven and auto moon: same sweep
            raw = eff_moonphase(self.phase, BYTES_PER_PIXEL, self.pal)
        elif self.effect == 2:
            raw = eff_breathe(self.t, BYTES_PER_PIXEL, self.pal)
        elif self.effect == 3:
            raw = eff_ripple(self.t, BYTES_PER_PIXEL, self.pal)
        else:
            raw = eff_twinkle(self.t, BYTES_PER_PIXEL, self.twinkle_state,
                              self.pal)
        bri = MAX_BRIGHTNESS * BRIGHT_LEVELS[self.bri]
        frame = clamp_power(process_frame(raw, bri, BYTES_PER_PIXEL))
        for i, px in enumerate(frame):
            self.np[i] = px
        self.np.write()

    async def background_task(self):
        # Duplicate launch: hand focus to the running instance and stop self.
        if self._reconnect is not None:
            eventbus.emit(RequestForegroundPushEvent(self._reconnect))
            eventbus.emit(RequestStopAppEvent(self))
            return
        # LEDs + timeline live here, so the show keeps running even when the
        # app is not focused. push to fg once, after the scheduler has us.
        while True:
            try:
                if not self._pushed:
                    self._pushed = True
                    # one moon on screen: skip if a peer board already claimed it
                    if not any(getattr(p, "_pushed", False) for p in self._peers()):
                        eventbus.emit(RequestForegroundPushEvent(self))
                self.t = time.ticks_ms() / 1000.0    # shared clock: boards sync
                # only the spin effect follows the badge; the rest cycle on
                # the clock, which keeps every board's moon in step
                self.phase = (self._spin_phase() if self.effect == SPIN_EFFECT
                              else (self.t * AUTO_RATE) % 1.0)
                if PALETTES[self.pal][1] is None:   # Badge: follow the front LED
                    c = self._badge_rgb()
                    if c is not None:
                        LIVE[0], LIVE[1], LIVE[2] = c
                self._render_leds()
            except Exception as e:
                print("shroom bg:", e)
            await asyncio.sleep(0.05)

    def _on_button(self, event):               # edge-triggered, focus-gated
        if BUTTON_TYPES["CANCEL"] in event.button:
            self.minimise()                    # exit screen; LEDs keep running
        elif BUTTON_TYPES["CONFIRM"] in event.button:
            self.effect = (self.effect + 1) % len(EFFECT_NAMES)
            for p in self._peers():            # keep every board in step
                p.effect = self.effect
        elif BUTTON_TYPES["DOWN"] in event.button:
            self.bri = (self.bri + 1) % len(BRIGHT_LEVELS)
            for p in self._peers():
                p.bri = self.bri
        elif BUTTON_TYPES["LEFT"] in event.button:
            self.pal = (self.pal + 1) % len(PALETTES)
            for p in self._peers():
                p.pal = self.pal
        elif BUTTON_TYPES["UP"] in event.button:
            self._install()

    def _install(self):
        # copy the app off the hexpansion into /apps so it shows in the launcher
        import os
        port = self.config.port if self.config else 1
        try:
            for d in ("/apps", "/apps/Shroomgon"):
                try:
                    os.mkdir(d)
                except OSError:
                    pass
            for name in ("app.mpy", "app.py"):
                try:
                    with open("/hexpansion_%d/%s" % (port, name), "rb") as s:
                        data = s.read()
                except OSError:
                    continue
                with open("/apps/Shroomgon/" + name, "wb") as f:
                    f.write(data)
                self._msg = "Installed v" + VERSION
                return
            self._msg = "No source"
        except Exception as e:
            self._msg = "Install failed"
            print("shroom install:", e)

    def deinit(self):                          # OS calls on unplug/stop
        self._all_off()

    def update(self, delta):
        return getattr(self, "_foreground", True)   # redraw only while focused

    def draw(self, ctx):
        try:
            ctx.rgb(0.02, 0.02, 0.05).rectangle(-120, -120, 240, 240).fill()
            self._draw_moon(ctx, self.phase)
            ctx.save()
            ctx.text_align = ctx.CENTER
            ctx.font_size = 14
            label = EFFECT_NAMES[self.effect] + ("" if self.np else " (no LEDs)")
            boards = 1 + len(self._peers())
            if boards > 1:
                label += " x%d" % boards
            ctx.rgb(*self._pal_rgb()).move_to(0, -82).text(label)
            # hints sit at their button: A=12, C=4, D=6, E=8, F=10 o'clock
            ctx.font_size = 13
            ctx.rgb(0.45, 0.6, 0.5).move_to(0, -104).text(self._msg or "Install")
            nxt = EFFECT_NAMES[(self.effect + 1) % len(EFFECT_NAMES)]
            ctx.rgb(0.45, 0.5, 0.62).move_to(78, 52).text(nxt)
            ctx.rgb(0.62, 0.45, 0.45).move_to(-78, -52).text("EXIT")
            ctx.rgb(0.5, 0.5, 0.55).move_to(0, 104).text(
                "Bri %d/%d" % (self.bri + 1, len(BRIGHT_LEVELS)))
            npal = PALETTES[(self.pal + 1) % len(PALETTES)][0]
            ctx.rgb(0.5, 0.5, 0.55).move_to(-78, 52).text(npal)
            ctx.font_size = 11
            ctx.rgb(0.3, 0.3, 0.34).move_to(0, 86).text("v" + VERSION)
            ctx.restore()
        except Exception as e:
            print("shroom draw:", e)
        self.draw_overlays(ctx)

    def _pal_rgb(self):
        return tuple(c / 255.0 for c in pal_rgb(self.pal))

    def _draw_moon(self, ctx, phase):
        R = 70
        dark, lit = (0.08, 0.09, 0.13), self._pal_rgb()
        tp = 2 * math.pi
        ck = math.cos(phase * tp)
        ctx.rgb(*dark).arc(0, 0, R, 0, tp, False).fill()
        if phase <= 0.5:
            ctx.rgb(*lit).arc(0, 0, R, -math.pi / 2, math.pi / 2, False).fill()
            term = dark if phase < 0.25 else lit
        else:
            ctx.rgb(*lit).arc(0, 0, R, math.pi / 2, 3 * math.pi / 2, False).fill()
            term = lit if phase < 0.75 else dark
        ctx.save()
        ctx.rgb(*term).scale(max(0.01, abs(ck)), 1.0)
        ctx.arc(0, 0, R, 0, tp, False).fill()
        ctx.restore()


__app_export__ = ShroomgonApp
