"""Draw the Filler Cutter app icon (1024 x 1024 PNG) with the standard library.

The agreed "Studio grey" look: a warm grey case, one pill key with the keys'
hard shadow, an orange light, and a cut mark: a dark waveform with one stretch
taken out, held in orange [ ] brackets (the filler, cut).

    ~/.venvs/fillercut/bin/python app/icon/make_icon.py [out.png]
"""
import math
import struct
import sys
import zlib
from pathlib import Path

N = 1024

# ---- Colours: change these, then run this script and app/make_dock_app.sh --icon-only ----
COLOURS = {
    "case_top": "#d2ccc4",      # the tile, top of its gradient (warm grey; darker 16 Dec for contrast, was #ece9e4)
    "case_bottom": "#bcb5ab",   # the tile, bottom (was #d9d4cd)
    "key_top": "#f4f3f0",       # the pill key, top: the app's Claude toggle colour
    "key_bottom": "#f0eeeb",    # the pill key, bottom (55% white over the case)
    "key_shadow": "#a39c94",    # the key's hard shadow (as on the app's keys)
    "light": "#ff6a1f",         # the orange light and the [ ] brackets
    "light_shine": "#ffdbbf",   # the small shine on the light
    "wave": "#2E2723",          # the waveform bars (ink)
}
FULL_TILE = True  # fill the whole square: macOS rounds the corners (no grey frame around it)


def hexrgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def cover(d, aa=1.0):
    """Signed distance (negative inside) -> coverage 0..1, anti-aliased."""
    return max(0.0, min(1.0, 0.5 - d / aa))


def rrect(x, y, cx, cy, hw, hh, r):
    qx, qy = abs(x - cx) - hw + r, abs(y - cy) - hh + r
    return math.hypot(max(qx, 0), max(qy, 0)) + min(max(qx, qy), 0) - r


def circle(x, y, cx, cy, r):
    return math.hypot(x - cx, y - cy) - r


def blend(px, col, a):
    return tuple(p * (1 - a) + c * a for p, c in zip(px, col))


# layout
CASE = (512, 512, 412, 412, 92)            # cx, cy, half w, half h, radius (macOS icon grid)
KEY = (512, 512, 330, 128, 128)            # the pill key, centred on the tile
SHADOW_DROP = 22
LED = (262, 512, 30)
WAVE_X0, WAVE_X1, WAVE_Y = 330, 790, 512
GAP = (520, 640)                            # the stretch that's cut out
BARS = 23


def bar_height(i):
    # a fixed, speech-like waveform
    return 18 + 62 * abs(math.sin(i * 1.7) * math.cos(i * 0.45)) + 10 * (i % 3)


def pixel(x, y):
    px = (0.0, 0.0, 0.0)
    alpha = 0.0
    # soft shadow under the case
    sd = rrect(x, y, CASE[0], CASE[1] + 14, CASE[2], CASE[3], CASE[4])
    sh = max(0.0, min(1.0, 0.5 - sd / 26)) * 0.28
    px, alpha = blend(px, (0, 0, 0), sh), alpha + sh * (1 - alpha)
    # the case: warm grey gradient with a light top edge
    c = cover(rrect(x, y, *CASE))
    if c > 0:
        t = (y - (CASE[1] - CASE[3])) / (2 * CASE[3])
        top, bot = hexrgb(COLOURS["case_top"]), hexrgb(COLOURS["case_bottom"])
        col = tuple(a + (b - a) * t for a, b in zip(top, bot))
        # a thin light rim along the top edge only
        inner = cover(rrect(x, y, CASE[0], CASE[1] + 3, CASE[2], CASE[3], CASE[4]), 2.0)
        col = blend(col, (1, 1, 1), (c - inner) * 0.7)
        px, alpha = blend(px, col, c), alpha + c * (1 - alpha)
    # the key's hard shadow, then the key
    ks = cover(rrect(x, y, KEY[0], KEY[1] + SHADOW_DROP, KEY[2], KEY[3], KEY[4]))
    px = blend(px, hexrgb(COLOURS["key_shadow"]), ks)
    kb = cover(rrect(x, y, KEY[0], KEY[1] + SHADOW_DROP + 10, KEY[2] + 6, KEY[3] + 4, KEY[4] + 4), 30)
    px = blend(px, (0, 0, 0), kb * 0.10 * (1 - ks))
    k = cover(rrect(x, y, *KEY))
    if k > 0:
        t = (y - (KEY[1] - KEY[3])) / (2 * KEY[3])
        col = tuple(a + (b - a) * t for a, b in zip(hexrgb(COLOURS["key_top"]), hexrgb(COLOURS["key_bottom"])))
        px = blend(px, col, k)
    # orange light with its glow
    glow = max(0.0, 1 - circle(x, y, *LED[:2], 0) / 74) ** 2
    px = blend(px, hexrgb(COLOURS["light"]), glow * 0.35 * k)
    px = blend(px, hexrgb(COLOURS["light"]), cover(circle(x, y, *LED)))
    px = blend(px, hexrgb(COLOURS["light_shine"]), cover(circle(x, y, LED[0] - 9, LED[1] - 9, 8)) * 0.6)
    # waveform with the cut-out stretch
    step = (WAVE_X1 - WAVE_X0) / (BARS - 1)
    for i in range(BARS):
        bx = WAVE_X0 + i * step
        if GAP[0] - 6 < bx < GAP[1] + 6 or abs(x - bx) > 12:
            continue
        h = bar_height(i)
        px = blend(px, hexrgb(COLOURS["wave"]), cover(rrect(x, y, bx, WAVE_Y, 6, h / 2, 6)))
    # orange [ ] brackets around the gap
    for gx, sgn in ((GAP[0], 1), (GAP[1], -1)):
        v = cover(rrect(x, y, gx, WAVE_Y, 5, 52, 3))
        h1 = cover(rrect(x, y, gx + sgn * 14, WAVE_Y - 49, 14, 5, 3))
        h2 = cover(rrect(x, y, gx + sgn * 14, WAVE_Y + 49, 14, 5, 3))
        px = blend(px, hexrgb(COLOURS["light"]), max(v, h1, h2))
    return px, alpha


def png(path, rows):
    raw = b"".join(b"\x00" + bytes(r) for r in rows)
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", N, N, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
    Path(path).write_bytes(data)


def main(out):
    global CASE, pixel
    if FULL_TILE:
        k = N / (2 * CASE[2])
        CASE = (CASE[0], CASE[1], CASE[2] + 2, CASE[3] + 2, 0)
        draw = pixel
        pixel = lambda x, y: draw(512 + (x - 512) / k, 512 + (y - 512) / k)  # noqa: E731
    rows = []
    for y in range(N):
        row = bytearray()
        for x in range(N):
            (r, g, b), a = pixel(x + 0.5, y + 0.5)
            if a > 0:
                r, g, b = r / max(a, 1e-6) if a < 1 else r, g / max(a, 1e-6) if a < 1 else g, b / max(a, 1e-6) if a < 1 else b
            row += bytes((int(min(1, r) * 255 + .5), int(min(1, g) * 255 + .5),
                          int(min(1, b) * 255 + .5), int(min(1, a) * 255 + .5)))
        rows.append(row)
    png(out, rows)
    return out


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).with_name("Filler Cutter icon.png"))
    print(main(out))
