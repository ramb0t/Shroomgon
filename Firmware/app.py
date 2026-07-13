# Shroomgon - moon hexpansion app (7x SK6812, auto-runs from EEPROM).
import math, random, asyncio

# board config - edit for your board / revision:
LED_PIN_INDEX = 0      # DIN: HS1=config.pin[0] .. HS4=config.pin[3]
NUM_LEDS = 7
BYTES_PER_PIXEL = 3    # 3=RGB SK6812, 4=RGBW (uses W channel)
MAX_BRIGHTNESS = 0.55  # 0..1 soft cap, applied before the power clamp
MA_PER_CHANNEL = 20    # power clamp: mA per fully-lit channel
POWER_BUDGET_MA = 450  # keep worst case under this (~600 mA rail)
MOON = (150, 180, 255)
GAMMA = bytes(int(((i / 255.0) ** 2.6) * 255 + 0.5) for i in range(256))
EFFECT_NAMES = ("Moon Phase", "Moonlight", "Twinkle")


def scale_moon(v, bpp):
    v = 0.0 if v < 0.0 else 1.0 if v > 1.0 else v
    if bpp == 4:
        return (0, 0, int(60 * v), int(255 * v))
    return (int(MOON[0] * v), int(MOON[1] * v), int(MOON[2] * v))


def process_frame(raw, brightness, bpp):
    out = []
    for px in raw:
        chan = []
        for c in px:
            v = int(c * brightness)
            v = 0 if v < 0 else 255 if v > 255 else v
            chan.append(GAMMA[v])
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


def eff_moonphase(t, bpp):
    center = (t * 0.30) % NUM_LEDS
    out = []
    for i in range(NUM_LEDS):
        d = abs(i - center)
        d = min(d, NUM_LEDS - d)
        out.append(scale_moon(1.0 - d / 2.5, bpp))
    return out


def eff_breathe(t, bpp):
    b = 0.30 + 0.50 * (0.5 + 0.5 * math.sin(t * 2 * math.pi * 0.12))
    return [scale_moon(b, bpp) for _ in range(NUM_LEDS)]


def eff_twinkle(t, bpp, state):
    for i in range(NUM_LEDS):
        state[i] *= 0.90
    if random.random() < 0.35:
        state[random.randrange(NUM_LEDS)] = 0.6 + 0.4 * random.random()
    return [scale_moon(max(0.06, state[i]), bpp) for i in range(NUM_LEDS)]


import neopixel
from app import App
from system.eventbus import eventbus
from system.scheduler.events import RequestForegroundPushEvent
from events.input import Buttons, BUTTON_TYPES


class ShroomgonApp(App):
    def __init__(self, config=None):
        super().__init__()
        self.config = config
        self.np = None
        self.effect = 0
        self.t = 0.0
        self.phase = 0.0
        self.twinkle_state = [0.0] * NUM_LEDS
        self._pushed = False
        self._was_foreground = False
        self.buttons = Buttons(self)
        if config is not None:
            try:
                self.np = neopixel.NeoPixel(
                    config.pin[LED_PIN_INDEX], NUM_LEDS, bpp=BYTES_PER_PIXEL)
                self._all_off()
            except Exception as e:
                print("shroom led init:", e)
                self.np = None

    def _all_off(self):
        if self.np is None: return
        try:
            self.np.fill((0,) * BYTES_PER_PIXEL)
            self.np.write()
        except Exception:
            pass

    def _render_leds(self):
        if self.np is None: return
        if self.effect == 0:
            raw = eff_moonphase(self.t, BYTES_PER_PIXEL)
        elif self.effect == 1:
            raw = eff_breathe(self.t, BYTES_PER_PIXEL)
        else:
            raw = eff_twinkle(self.t, BYTES_PER_PIXEL, self.twinkle_state)
        frame = clamp_power(process_frame(raw, MAX_BRIGHTNESS, BYTES_PER_PIXEL))
        for i, px in enumerate(frame):
            self.np[i] = px
        self.np.write()

    async def background_task(self):
        # push to fg only after RequestStartAppEvent registered us
        while True:
            try:
                if not self._pushed:
                    eventbus.emit(RequestForegroundPushEvent(self))
                    self._pushed = True
                fg = getattr(self, "_foreground", True)
                if self._was_foreground and not fg:
                    self._all_off()            # latch: blank on blur
                self._was_foreground = fg
            except Exception:
                pass
            await asyncio.sleep(0.1)

    def deinit(self):                          # OS calls on unplug/stop
        self._all_off()

    def update(self, delta):
        try:
            if not getattr(self, "_foreground", True):
                return False
            self.t += delta / 1000.0
            self.phase = (self.phase + delta / 20000.0) % 1.0
            if self.buttons is not None:
                if self.buttons.pressed(BUTTON_TYPES["CONFIRM"]):
                    self.effect = (self.effect + 1) % len(EFFECT_NAMES)
                if self.buttons.pressed(BUTTON_TYPES["CANCEL"]):
                    self._all_off()
                    self.minimise()
                    return False
            self._render_leds()
        except Exception as e:
            print("shroom update:", e)
        return True

    def draw(self, ctx):
        try:
            ctx.rgb(0.02, 0.02, 0.05).rectangle(-120, -120, 240, 240).fill()
            self._draw_moon(ctx, self.phase)
            ctx.save()
            ctx.text_align = ctx.CENTER
            ctx.font_size = 22
            ctx.rgb(0.72, 0.78, 1.0).move_to(0, 100).text("Shroomgon")
            ctx.font_size = 16
            label = EFFECT_NAMES[self.effect] + ("" if self.np else " (no LEDs)")
            ctx.rgb(0.5, 0.55, 0.7).move_to(0, -100).text(label)
            ctx.restore()
        except Exception as e:
            print("shroom draw:", e)
        self.draw_overlays(ctx)

    def _draw_moon(self, ctx, phase):
        R = 70
        dark, lit = (0.08, 0.09, 0.13), (0.72, 0.78, 1.0)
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
