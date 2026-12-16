import json
import math
import shutil
import wave
from array import array
from fractions import Fraction
from pathlib import Path

from fillercut import review as V

FIXTURE = Path(__file__).parent / "fixtures" / "multicam.fcpxml"
RATE = 48000
TONES = [(0.5, 0.8), (1.2, 1.55), (2.2, 2.6), (3.4, 3.7), (4.5, 4.9)]  # I, um, went, (sound), home


def _audio(path):
    s = array("h", [0] * int(6 * RATE))
    for a, b in TONES:
        for i in range(int(a * RATE), int(b * RATE)):
            s[i] = int(8000 * math.sin(2 * math.pi * 180 * i / RATE))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(s.tobytes())


def _interview(tmp_path):
    d = tmp_path / "Test "
    (d / "report").mkdir(parents=True)
    shutil.copy(FIXTURE, d / "Test .fcpxml")
    wav = d / "Test .wav"
    _audio(wav)
    words = [{"text": t, "start": a, "end": b, "prob": 0.95}
             for t, (a, b) in zip(["I", "um,", "went", "home."], [TONES[0], TONES[1], TONES[2], TONES[4]])]
    (d / "report" / "words.json").write_text(json.dumps({"words": words, "media": str(wav)}))
    fillers = [
        {"index": 0, "text": "um,", "start": 1.2, "end": 1.55, "needs_review": False, "keep": False,
         "context": "I [um,] went home.", "prev_end": 0.8, "next_start": 2.2},
        {"index": 1, "text": "", "start": 3.4, "end": 3.7, "needs_review": True, "keep": False,
         "possible_miss": True, "context": "went [] home.", "prev_end": 2.6, "next_start": 4.5},
    ]
    (d / "report" / "fillers.json").write_text(json.dumps(
        {"fillers": fillers, "media": str(wav), "shift": 0.0, "words": str(d / "report" / "words.json")}))
    return d


def _clips(folder):
    return {p.name: p.read_bytes() for p in sorted((folder / "clips").iterdir())}


def _page_rows(page):
    text = page.read_text()
    a = text.index("const ROWS = ") + len("const ROWS = ")
    b = text.index(";\nconst GROUPS")
    return json.loads(text[a:b].replace("<\\/", "</"))


def test_build_rows_matches_page(tmp_path):
    d = _interview(tmp_path)
    fillers = d / "report" / "fillers.json"
    settings = lambda who: (2, True)  # noqa: E731
    page, rows = V.build(fillers, tmp_path / "page", Fraction(25), settings=settings,
                         names={None: "Sam"}, title="Test ")
    rows2, groups, title = V.build_rows(fillers, tmp_path / "data", Fraction(25), settings=settings,
                                        names={None: "Sam"}, title="Test ")
    assert _page_rows(page) == rows == rows2
    assert len(rows) == 2 and rows[0]["n"] == 1
    assert title == "Test "
    assert groups == [{"key": "", "label": "Sam", "saved": None, "n": 2, "likely": True}]
    assert _clips(tmp_path / "page") == _clips(tmp_path / "data")


def test_build_review_writes_rows_json(tmp_path, monkeypatch):
    from app import review_data as R
    d = _interview(tmp_path)
    out = R.build_review(d, "Sam", None)
    assert out == d / "review" / "rows.json"
    data = json.loads(out.read_text())
    rows, groups, title = V.build_rows(d / "report" / "fillers.json", tmp_path / "x", Fraction(25),
                                       settings=lambda who: (data["groups"][0]["n"], data["groups"][0]["likely"]),
                                       names={None: "Sam"}, title="Test ")
    assert data["rows"] == rows
    assert data["fps"] == 25 and data["title"] == "Test "
    assert data["groups"][0]["label"] == "Sam"
    assert data["max_likely"] > 0
    assert (d / "review" / "clips" / "001.wav").exists()


def test_rows_carry_cut_lengths(tmp_path):
    d = _interview(tmp_path)
    rows, groups, title = V.build_rows(d / "report" / "fillers.json", tmp_path / "x", Fraction(25),
                                       settings=lambda who: (2, True), names={None: "Sam"})
    for r in rows:
        assert "cut_len" in r and "forced_len" in r
        for k, f in (("cut_len", "cut"), ("forced_len", "forced")):
            assert (r[k] is None) == (r[f] is None)
            if r[k] is not None:
                assert 0 < r[k] < 3
    assert rows[0]["cut_len"] is not None  # the clean um


def test_rows_json_has_timeline_length(tmp_path):
    from app import review_data as R
    d = _interview(tmp_path)
    data = json.loads(R.build_review(d, "Sam", None).read_text())
    assert data["timeline_s"] == 30.0


def test_rows_json_has_a_build_id(tmp_path):
    from app import review_data as R
    d = _interview(tmp_path)
    a = json.loads(R.build_review(d, "Sam", None).read_text())["build"]
    b = json.loads(R.build_review(d, "Sam", None).read_text())["build"]
    assert a and b and a != b
