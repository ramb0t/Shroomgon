# Shroomgon

Moon-themed [Tildagon](https://tildagon.badge.emfcamp.org) hexpansion app for the
EMF 2024/2026 badge (ESP32-S3). Drives **7× SK6812** addressable LEDs and stores
itself on an **ST M24C64** 8 KB I²C EEPROM (LittleFS). Auto-runs when the badge
detects the board on insertion.

Built and verified against `emfcamp/badge-2024-software` @ `2775c86` (branch `main`).

## Files

| File | Purpose |
|------|---------|
| `app.py` | The hexpansion app — **this is what gets flashed** to the EEPROM. |
| `prepare_shroomgon.py` | Runs *on the badge* to write the header + format LittleFS. |
| `test_shroomgon.py` | Standalone CPython test of the gamma / power-clamp / animation maths. |

## What it does

- **Auto-launch**: on insertion the badge OS mounts the EEPROM, imports `app`,
  reads `__app_export__`, constructs it with the `HexpansionConfig`, and starts it.
  The app then emits `RequestForegroundPushEvent` (from its first background tick,
  after it's registered with the scheduler) so it pops to the screen automatically.
- **3 effects** cycled with the **CONFIRM** button: slow moon-phase sweep,
  cool-white "moonlight" breathing, subtle twinkle. Gamma-corrected soft palette.
- A matching **moon phase** is drawn on the badge screen (ctx API). The on-screen
  phase advances on its own timeline; the LED "moon-phase" effect is an independent
  glowing sweep around the ring (not locked to the screen phase).
- **CANCEL** blanks the LEDs and drops the app to the background.
- **Power clamp (safety)**: estimates ~20 mA per fully-lit channel and scales the
  whole frame so worst case stays **under 450 mA** regardless of effect or
  brightness. RGB full white = 420 mA; RGBW full white would be 560 mA and is
  clamped to ~448 mA. Verified in `test_shroomgon.py`.
- **Never hangs**: `update`/`draw`/LED writes are guarded; launched from the app
  menu with no board inserted it degrades to **screen-only** mode.

## Which ports

Works in **any hexpansion port (1–6)**. No ADC or special pin needed — just the
one high-speed pin routed to the LED DIN and the I²C EEPROM at `0x50`. The DIN pin
is taken from `config.pin[LED_PIN_INDEX]`; see below to match your routing.

## Size / EEPROM fit

The M24C64 is 8 KB. After the 32-byte header page, LittleFS (512-byte blocks) leaves
a hard ceiling of **~6.5 KB for a single file**. `app.py` is **6.4 KB with all
features** and fits with ~150 bytes to spare — flashed as plain `.py`, so it works
on *any* badge OS version. ("Well under 6 KB" wasn't achievable with the full
feature set; 6.4 KB is the honest floor for the moon screen + 3 effects + clamp.)

> **Optional `.mpy`**: if you want more headroom (e.g. to add features), compile
> with `mpy-cross app.py` → `app.mpy` (~3.4 KB) and flash that instead. The loader
> imports `.mpy` transparently. **Caveat:** `.mpy` bytecode is version-locked to the
> badge's MicroPython — a mismatch makes auto-launch fail silently. Match it: on the
> badge REPL run `import sys; print(sys.version, sys.implementation._mpy)`, then
> `pip install mpy-cross==<that-version>`. Plain `app.py` avoids this entirely and
> is the recommended path.

## Flashing procedure (mpremote)

Plug the Shroomgon into a badge slot and connect over USB. **Set `PORT` at the top
of `prepare_shroomgon.py` to the physical slot number (1–6).**

Everything that touches the runtime mount must happen in **one mpremote session**
(chained with `+`) or a fresh invocation won't see the mount.

```bash
# Write header + format LittleFS + mount at /eeprom, copy the app, list it,
# then unmount cleanly — all in ONE session so the mount stays live:
mpremote run prepare_shroomgon.py \
  + fs cp app.py :/eeprom/app.py \
  + fs ls /eeprom \
  + exec "import vfs; vfs.umount('/eeprom')"
```

`prepare_shroomgon.py` prints `Header OK:` with the decoded header **only if the
checksum validates** (`HexpansionHeader.from_bytes` raises otherwise), and prints
the EEPROM/partition block counts from the badge tooling. The `fs ls` shows
`app.py` on the freshly formatted filesystem.

> Do **not** `import prepare_shroomgon` for verification — importing re-executes the
> script and reformats. The snippets below are self-contained instead.

### Verify the header independently (re-read + checksum)

```bash
mpremote exec "
from machine import I2C
from system.hexpansion.util import detect_eeprom_addr, read_hexpansion_header
i2c = I2C(2)                                   # <-- your PORT
addr, alen = detect_eeprom_addr(i2c)
h = read_hexpansion_header(i2c, addr, addr_len=alen)  # raises if checksum bad
print(h)
"
```

### Confirm auto-launch (hot re-plug)

Physically unplug and re-plug the hexpansion. On re-insertion the badge shows a
**"Shroomgon"** notification, mounts the EEPROM at `/hexpansion_<PORT>`, and the app
pops straight to the screen with the LEDs animating — the end-to-end auto-run path.
List the OS-mounted filesystem to confirm the file is there:

```bash
mpremote fs ls /hexpansion_2        # <-- your PORT
```

## Configuring for board revisions

Top-of-file constants in `app.py`:

| Constant | Meaning |
|----------|---------|
| `LED_PIN_INDEX` | Which high-speed pin drives DIN. `0` = HS1 (`config.pin[0]`) … `3` = HS4 (`config.pin[3]`). Change to match your routed pin. |
| `NUM_LEDS` | Number of SK6812 (default 7). |
| `BYTES_PER_PIXEL` | `3` for RGB SK6812, `4` for RGBW (drives the dedicated white channel). |
| `MAX_BRIGHTNESS` | 0..1 soft cap, applied before the power clamp. |
| `POWER_BUDGET_MA` / `MA_PER_CHANNEL` | Power-clamp budget and per-channel estimate. Leave unless you know the rail can take more. |

> This board routes DIN to **HS1 = pin 12**, so `LED_PIN_INDEX = 0`. If a revision
> moves DIN to a different high-speed pin, update the index accordingly.

**Tuning brightness:** the gamma + `MAX_BRIGHTNESS = 0.55` combination is deliberately
soft — measured peak across all effects is only ~27 mA (vs the 450 mA budget), so
there's huge headroom. If the moon looks too dim on real LEDs, raise `MAX_BRIGHTNESS`
freely; the power clamp still enforces the 450 mA ceiling.

**RGBW note:** with `BYTES_PER_PIXEL = 4` the app drives the pixel's dedicated W
channel. SK6812 colour order is handled by the stock `neopixel` module; confirm the
W channel lands correctly on your specific RGBW strip when you first power it.

## Updating the app on an already-provisioned EEPROM

The header and filesystem persist — mount the existing partition and overwrite the
file (no reformat, no `import prepare_shroomgon`). All in one session:

```bash
mpremote exec "
import vfs
from machine import I2C
from system.hexpansion.util import (detect_eeprom_addr,
    read_hexpansion_header, get_hexpansion_block_devices)
i2c = I2C(2)                                   # <-- your PORT
addr, alen = detect_eeprom_addr(i2c)
h = read_hexpansion_header(i2c, addr, addr_len=alen)
_, p = get_hexpansion_block_devices(i2c, h, addr, addr_len=alen)
try: vfs.umount('/eeprom')
except OSError: pass
vfs.mount(p, '/eeprom')
" \
  + fs cp app.py :/eeprom/app.py \
  + exec "import vfs; vfs.umount('/eeprom')"
```

Then hot re-plug to load the new version. (Simplest alternative: re-run the full
flashing procedure — it reformats, which is fine for an 8 KB single-file app.)

## Testing the maths without hardware

```bash
python3 test_shroomgon.py
```

The test stubs the badge-only modules, imports the real `app.py`, and checks that
gamma is monotonic/bounded, **every effect on every frame stays under the 450 mA
budget**, full white (RGB and RGBW) is clamped correctly, and the brightness cap is
honoured. All pass before you ever flash hardware.
