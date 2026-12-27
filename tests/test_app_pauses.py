"""Long pauses (1.2): the server helper app/pauses.py.

Run: python -m pytest tests/test_app_pauses.py
"""
import json
import wave
from pathlib import Path

import numpy as np
import pytest

from app import pauses as PZ

RATE = 16000


def interview(tmp_path, two_mics=False, fps="100/2500s"):
    d = tmp_path / "Podcast 4"
    (d / "report").mkdir(parents=True)
    rng = np.random.default_rng(5)
    plan = [("w", "Host")] * 4 + [("p", 3.0)] + [("w", "Host")] * 4 + [("p", 4.5)] + [("w", "Guest")] * 4
    parts, words, t = [], [], 0.0
    for kind, x in plan:
        if kind == "p":
            parts.append(rng.standard_normal(int(x * RATE)) * 10 ** (-70 / 20)); t += x
        else:
            parts.append(rng.standard_normal(int(0.4 * RATE)) * 0.1)
            words.append({"text": "w", "start": round(t, 3), "end": round(t + 0.4, 3), "who": x}); t += 0.4
    sig = np.concatenate(parts)
    names = ["Podcast 4 Host (trimmed).wav", "Podcast 4 Guest (trimmed).wav"] if two_mics else ["Podcast 4 (trimmed).wav"]
    for n in names:
        with wave.open(str(d / n), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
            w.writeframes((np.clip(sig, -1, 1) * 32767).astype("<i2").tobytes())
    (d / "Podcast 4.wav").write_bytes((d / names[0]).read_bytes())  # the untrimmed export
    (d / "report" / "words.json").write_text(json.dumps({"words": words}))
    (d / "Podcast 4.fcpxml").write_text(
        f'<fcpxml version="1.11"><resources><format id="r1" frameDuration="{fps}"/></resources>'
        '<library><event><project name="P"><sequence format="r1" duration="10s"/></project></event></library></fcpxml>')
    (d / "Podcast 4 (fillers cut v1).fcpxml").write_text('<fcpxml version="1.11"/>')
    return d


def test_before_find_the_page_offers_find(tmp_path):
    d = interview(tmp_path)
    x = PZ.data(d)
    assert x["found"] is False and x["words"] is True
    assert x["audio"] == ["Podcast 4 (trimmed).wav"]       # trimmed copy preferred
    assert x["settings"]["preset"] == "natural" and x["settings"]["fps"] == 25.0


def test_find_lists_pauses_and_makes_clips(tmp_path):
    d = interview(tmp_path)
    x = PZ.find(d)
    assert x["found"] and len(x["candidates"]) == 2
    # Trim long pauses starts off: listed, but nothing trimmed until it's switched on
    assert x["settings"]["on"] is False
    assert x["summary"]["listed"] == 2 and x["summary"]["trimmed"] == 0 and x["summary"]["saves"] == 0
    for c in x["candidates"]:
        assert (d / "review" / "clips" / c["clip"]).is_file()
        assert c["clip"].startswith("pause p")
    assert PZ.cut_args(d) == []
    r = PZ.save(d, {"settings": {"preset": "natural", "on": True}, "choices": {}})
    assert r["settings"]["on"] is True and r["summary"]["trimmed"] == 2
    assert PZ.cut_args(d) == ["--pauses", str(d / "report" / "pauses.json")]
    assert PZ.find(d)["settings"]["on"] is True     # finding again keeps the switch
    PZ.save(d, {"settings": {"on": False}})
    assert PZ.cut_args(d) == []


def test_two_mics_use_both_files(tmp_path):
    d = interview(tmp_path, two_mics=True)
    assert [p.name for p in PZ.audio_for(d)] == ["Podcast 4 Guest (trimmed).wav", "Podcast 4 Host (trimmed).wav"]
    assert len(PZ.find(d)["candidates"]) == 2


def test_fps_from_the_project_not_the_made_files(tmp_path):
    d = interview(tmp_path, fps="1001/30000s")
    assert PZ.fps_for(d) == pytest.approx(29.97, abs=0.01)
    assert PZ.project_for(d).name == "Podcast 4.fcpxml"


def test_save_settings_and_keep_whole(tmp_path):
    d = interview(tmp_path)
    x = PZ.find(d)
    first = x["candidates"][0]["id"]
    r = PZ.save(d, {"settings": {"preset": "custom", "over": 3.5, "keep_frames": 12, "between": True},
                    "choices": {first: "keep", "nope": "keep"}})
    assert r["settings"]["over"] == 3.5 and r["settings"]["keep_frames"] == 12
    assert r["settings"]["preset"] == "custom"
    assert r["choices"] == {first: "keep"}   # kept even while not listed; unknown ids dropped
    r = PZ.save(d, {"settings": {"preset": "natural", "on": True}, "choices": {first: "keep"}})
    assert r["settings"]["over"] == 2.0 and r["choices"] == {first: "keep"}
    assert r["summary"] == {"listed": 2, "trimmed": 1, "kept": 1, "saves": r["summary"]["saves"]}
    PZ.save(d, {"settings": {"preset": "natural"}, "choices": {x["candidates"][1]["id"]: "keep", first: "keep"}})
    assert PZ.cut_args(d) == []          # nothing left to trim: the cut needs no --pauses


def test_find_again_keeps_choices(tmp_path):
    d = interview(tmp_path)
    x = PZ.find(d)
    first = x["candidates"][0]["id"]
    PZ.save(d, {"settings": {"preset": "tighter"}, "choices": {first: "keep"}})
    y = PZ.find(d)
    assert y["choices"] == {first: "keep"} and y["settings"]["preset"] == "tighter"


def test_bad_input_is_a_plain_error(tmp_path):
    d = interview(tmp_path)
    with pytest.raises(ValueError, match="Find the pauses first"):
        PZ.save(d, {"settings": {}})
    PZ.find(d)
    with pytest.raises(ValueError, match="number"):
        PZ.save(d, {"settings": {"preset": "custom", "over": "lots"}})
    (d / "report" / "words.json").unlink()
    with pytest.raises(ValueError, match="transcript"):
        PZ.find(d)


def test_find_uses_the_audio_it_is_given(tmp_path):
    # 1.2: the app passes the WAV(s) the interview was run with
    d = interview(tmp_path)
    x = PZ.find(d, [d / "Podcast 4.wav"])
    assert x["audio"] == ["Podcast 4.wav"] and len(x["candidates"]) == 2


def test_find_moves_word_times_by_the_reports_shift(tmp_path):
    # words 0.2 s late against the audio: the pauses land on the audio's own times
    d = interview(tmp_path)
    plain = PZ.find(d)["candidates"]
    (d / "report" / "pauses.json").unlink()
    words = json.loads((d / "report" / "words.json").read_text())
    for w in words["words"]:
        w["start"] = round(w["start"] + 0.2, 3); w["end"] = round(w["end"] + 0.2, 3)
    (d / "report" / "words.json").write_text(json.dumps(words))
    (d / "report" / "fillers.json").write_text(json.dumps({"fillers": [], "shift": 0.2}))
    moved = PZ.find(d)["candidates"]
    assert [round(c["start"], 3) for c in moved] == [round(c["start"], 3) for c in plain]
