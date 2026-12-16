import json
import shutil
from array import array
from pathlib import Path

from fillercut import cli, gaps as G

RATE = 16000
FIX = Path(__file__).parent / "fixtures" / "multicam.fcpxml"


def audio(loud, length=3.0, amp=8000):
    """Quiet hiss everywhere, loud where (a, b) in `loud`."""
    s = array("h", [0]) * int(length * RATE)
    for i in range(len(s)):
        t = i / RATE
        a = amp if any(x <= t < y for x, y in loud) else 30
        s[i] = a if i % 2 else -a
    return s


WORDS = [{"text": "Hello", "start": 0.0, "end": 0.5},
         {"text": "there", "start": 1.5, "end": 2.0},
         {"text": "friend", "start": 2.1, "end": 2.6}]


def test_sound_in_gap_is_flagged():
    # words are loud; an untranscribed "um" sounds at 0.9..1.2
    s = audio([(0, 0.5), (0.9, 1.2), (1.5, 2.0), (2.1, 2.6)])
    (m,) = G.find_gaps(WORDS, s, RATE)
    assert m["possible_miss"] and m["needs_review"] and m["text"] == G.LABEL
    assert 0.85 <= m["start"] <= 0.95 and 1.15 <= m["end"] <= 1.25


def test_quiet_gap_and_short_gap_ignored():
    s = audio([(0, 0.5), (1.5, 2.0), (2.1, 2.6)])
    assert G.find_gaps(WORDS, s, RATE) == []


def test_possible_miss_never_cut_unheard(tmp_path, capsys):
    f = {"fillers": [{"index": 0, "text": G.LABEL, "start": 4.0, "end": 4.6,
                      "needs_review": True, "keep": False, "possible_miss": True}]}
    (tmp_path / "f.json").write_text(json.dumps(f))
    cli.main(["cut", str(FIX), str(tmp_path / "f.json"), "-o", str(tmp_path / "o.fcpxml"),
              "--no-refine", "--min-clear", "0", "--include-unreviewed"])
    assert "0 cuts" in capsys.readouterr().out


def test_late_filler_sound_not_reported_twice():
    # Whisper put "um" at 1.2-1.5 but its sound is at 0.8-1.1: not a missed filler
    misses = [{"start": 0.8, "end": 1.1}]
    assert G.drop_known(misses, [(0.78, 1.12)]) == []
    assert G.drop_known(misses, [(2.0, 2.5)]) == misses
