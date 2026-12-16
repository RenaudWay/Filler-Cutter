import shutil
import wave
from array import array

import pytest

from fillercut import refine as R
from fillercut.timing import cut_ranges
from fractions import Fraction as F

RATE = 16000


def tone_with_silences(silences, length=2.0, amp=8000):
    """Square-ish noise everywhere except the given (a, b) silent ranges."""
    s = array("h", [0]) * int(length * RATE)
    for i in range(len(s)):
        t = i / RATE
        if not any(a <= t < b for a, b in silences):
            s[i] = amp if i % 2 else -amp
    return s


def test_edges_move_to_quiet_points():
    # filler really spans 0.65..1.05 (silence around it); Whisper says 0.60..1.00
    s = tone_with_silences([(0.62, 0.66), (1.03, 1.07)])
    (f,) = R.refine_fillers([{"start": 0.60, "end": 1.00}], s, RATE)
    assert 0.62 <= f["start"] <= 0.66
    assert 1.03 <= f["end"] <= 1.07
    assert f["whisper_start"] == 0.60


def test_never_crosses_neighbour():
    # quietest point lies inside the previous word; must not go there
    s = tone_with_silences([(0.55, 0.57)])
    (f,) = R.refine_fillers([{"start": 0.60, "end": 1.0, "prev_end": 0.59}], s, RATE)
    assert f["start"] >= 0.59


def test_kept_entries_untouched():
    s = tone_with_silences([(0.62, 0.66)])
    f = {"start": 0.60, "end": 1.0, "keep": True}
    assert R.refine_fillers([f], s, RATE) == [f]


def test_padding_clamped_to_neighbours():
    # negative padding would widen into neighbours; it stops at their edges
    f = {"start": 1.0, "end": 2.0, "prev_end": 0.98, "next_start": 2.02}
    (cut,) = cut_ranges([f], F(1, 25), pre=-3, post=-3, merge_gap=0, total=10)
    assert cut == (F(1), F(2))


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_read_pcm_roundtrip(tmp_path):
    p = tmp_path / "a.wav"
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(48000)
        w.writeframes(array("h", [1000] * 48000).tobytes())
    samples, rate = R.read_pcm(p)
    assert rate == RATE and abs(len(samples) - RATE) < 50
