"""Builds a small fake multicam project with real audio files for the tests.

Three angles, 25 fps, 30 s:
- Cam A: Wayne's camera, its audio is Wayne's mic
- Cam B: Guest's camera, its audio is the guest's mic
- Cam C: wide camera, room sound only
Who talks (multicam seconds): Wayne 0-8, Guest 8-15 (Wayne says "yeah" at
11.0-11.4), Wayne 15-24, both 24-27, Wayne 27-30.
The project has four pieces of the multicam with three cuts, like the filler
cutter's output.
"""
from __future__ import annotations

import os
import wave

import numpy as np

RATE = 16000
DUR = 30.0

WAYNE = [(0, 8), (11.0, 11.4), (15, 24), (24, 27), (27, 30)]
GUEST = [(8, 15), (24, 27)]
# (multicam start, multicam end) of each piece on the timeline
PIECES = [(0.0, 12.0), (12.5, 14.9), (15.2, 20.0), (20.4, 30.0)]


def _speech(spans, level_db, seed):
    rng = np.random.default_rng(seed)
    n = int(DUR * RATE)
    sig = np.zeros(n)
    amp = 10 ** (level_db / 20) * np.sqrt(3)
    t = np.arange(n) / RATE
    for a, b in spans:
        i, j = int(a * RATE), int(b * RATE)
        noise = rng.uniform(-amp, amp, j - i)
        syll = (np.sin(2 * np.pi * 4 * t[i:j]) > -0.6).astype(float)  # short dips between syllables
        sig[i:j] += noise * syll
    return sig


def _write(path, sig):
    sig = np.clip(sig, -1, 1)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((sig * 32767).astype("<i2").tobytes())


def make_audio(folder):
    rng = np.random.default_rng(0)
    floor = lambda: rng.normal(0, 10 ** (-65 / 20), int(DUR * RATE))  # noqa: E731
    a = _speech(WAYNE, -20, 1) + 0.12 * _speech(GUEST, -20, 2) + floor()
    b = _speech(GUEST, -20, 3) + 0.12 * _speech(WAYNE, -20, 4) + floor()
    c = floor()
    paths = {}
    for name, sig in (("camA.wav", a), ("camB.wav", b), ("camC.wav", c)):
        p = os.path.join(folder, name)
        _write(p, sig)
        paths[name] = p
    return paths


def _t(x) -> str:
    from fractions import Fraction
    fr = Fraction(x).limit_denominator(100)
    return f"{fr.numerator}s" if fr.denominator == 1 else f"{fr.numerator}/{fr.denominator}s"


def make_fcpxml(folder, paths, pieces=PIECES, tc_start=3600, extra_piece_xml="",
                src_enable_all=True, camc_until=None):
    assets = ""
    for i, (name, hv) in enumerate((("camA.wav", 1), ("camB.wav", 1), ("camC.wav", 1))):
        assets += (f'<asset id="a{i}" name="{name}" start="3600s" duration="30s" hasVideo="{hv}" '
                   f'hasAudio="1" format="r1"><media-rep kind="original-media" '
                   f'src="file://{paths[name].replace(" ", "%20")}"/></asset>\n')
    camc_dur = _t(camc_until) if camc_until else "30s"
    angles = (
        '<mc-angle name="Cam A" angleID="AAA"><asset-clip ref="a0" offset="0s" start="3600s" '
        'duration="30s"/></mc-angle>'
        '<mc-angle name="Cam B" angleID="BBB"><asset-clip ref="a1" offset="0s" start="3600s" '
        'duration="30s"/></mc-angle>'
        f'<mc-angle name="Cam C" angleID="CCC"><asset-clip ref="a2" offset="0s" start="3600s" '
        f'duration="{camc_dur}"/></mc-angle>')
    spine = ""
    tl = 0.0
    for k, (m0, m1) in enumerate(pieces):
        src = ('<mc-source angleID="AAA" srcEnable="all"/>' if src_enable_all else
               '<mc-source angleID="AAA" srcEnable="audio"/><mc-source angleID="AAA" srcEnable="video"/>')
        extra = extra_piece_xml if k == 0 else ""
        spine += (f'<mc-clip ref="r2" offset="{_t(tc_start + tl)}" name="Talk" start="{_t(m0)}" '
                  f'duration="{_t(m1 - m0)}">{src}{extra}</mc-clip>\n')
        tl += m1 - m0
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.11">
<resources>
<format id="r1" frameDuration="1/25s" width="1920" height="1080"/>
{assets}
<media id="r2" name="Talk"><multicam format="r1" tcStart="0s">{angles}</multicam></media>
</resources>
<library location="file:///Users/x/Movies/Test.fcpbundle/">
<event name="Test"><project name="Interview" uid="ABC">
<sequence format="r1" duration="{_t(tl)}" tcStart="{_t(tc_start)}" tcFormat="NDF">
<spine>
{spine}</spine>
</sequence></project></event></library>
</fcpxml>
"""
    path = os.path.join(folder, "Interview.fcpxml")
    with open(path, "w") as fh:
        fh.write(xml)
    return path


def make_config(folder):
    import json
    cfg = {
        "people": [
            {"name": "Wayne", "angle": "Cam A", "mic": {"angle": "Cam A"}, "cover": []},
            {"name": "Guest", "angle": "Cam B", "mic": {"angle": "Cam B"}, "cover": []},
        ],
        "wide": "Cam C",
        "settings": {},
    }
    path = os.path.join(folder, "angles.json")
    with open(path, "w") as fh:
        json.dump(cfg, fh)
    return path
