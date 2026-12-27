"""Tests for fillercut.pausecut (long-pause trimming).

Run: python -m pytest tests/test_pausecut.py
Uses a made-up timeline WAV: speech is loud noise, pauses are quiet room tone.
"""
import json
import math
import shutil
import subprocess
import wave
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from fillercut import pausecut as P
from fillercut.pausecut import core as C
from fillercut.pausecut.audio import envelope_db, read_mono
from fillercut.pausecut.cli import main as cli

RATE = 16000
FRAME = Fraction(1, 25)


def tone(seconds, db, rng):
    n = int(round(seconds * RATE))
    return rng.standard_normal(n).astype(np.float32) * (10 ** (db / 20))


def build(tmp_path, plan, width=2):
    """plan: list of (kind, seconds, word_or_who). kind 'w' = word (speech),
    'p' = pause (room tone), 's' = untranscribed speech, 'b' = breath."""
    rng = np.random.default_rng(1)
    parts, words, t = [], [], 0.0
    for kind, sec, extra in plan:
        if kind == "w":
            parts.append(tone(sec, -20, rng))
            text, who = extra if isinstance(extra, tuple) else (extra, "Host")
            words.append({"text": text, "start": round(t, 3), "end": round(t + sec, 3), "who": who})
        elif kind in ("s",):
            parts.append(tone(sec, -22, rng))
        elif kind == "b":
            parts.append(tone(sec, -42, rng))
        else:
            parts.append(tone(sec, -70, rng))
        t += sec
    x = np.concatenate(parts)
    path = tmp_path / "timeline.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(width); w.setframerate(RATE)
        if width == 2:
            w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
        else:  # 24-bit
            v = (np.clip(x, -1, 1) * (2 ** 23 - 1)).astype(np.int32)
            b = np.stack([(v & 0xFF), (v >> 8) & 0xFF, (v >> 16) & 0xFF], axis=1).astype(np.uint8)
            w.writeframes(b.tobytes())
    wp = tmp_path / "words.json"
    wp.write_text(json.dumps({"words": words}))
    return path, wp, words


def words_run(n, who="Host", sec=0.4, gap=0.15):
    out = []
    for i in range(n):
        out.append(("w", sec, (f"w{i}", who)))
        out.append(("p", gap, None))
    return out[:-1]


PLAN = (words_run(4) + [("p", 4.0, None)] + words_run(4)          # 4 s pause
        + [("p", 1.5, None)] + words_run(3)                        # 1.5 s pause
        + [("p", 3.0, None)] + [("s", 2.0, None)] + [("p", 0.5, None)] + words_run(3)  # untranscribed
        + [("p", 2.7, None), ("b", 0.3, None)] + words_run(3)      # pause then breath
        + [("p", 3.0, None)] + words_run(3, who="Guest"))          # between speakers


def doc_for(tmp_path, plan=PLAN, **settings):
    audio, wp, words = build(tmp_path, plan)
    env = envelope_db(audio)
    cands, skipped = P.find_candidates(words, env)
    s = P.settings_from(**settings) if settings else P.settings_from()
    return {"settings": s, "choices": {}, "candidates": cands, "skipped": skipped}, words


def test_finds_the_long_pauses_and_skips_untranscribed_speech(tmp_path):
    doc, _ = doc_for(tmp_path)
    lens = [round(c["len"], 1) for c in doc["candidates"]]
    assert lens == [4.0, 1.5, 3.0, 3.0]
    assert len(doc["skipped"]) == 1 and "sound" in doc["skipped"][0]["why"]
    assert doc["candidates"][-1]["between"] is True
    assert doc["candidates"][0]["before"].endswith("w3") and doc["candidates"][0]["after"].startswith("w0")


def test_natural_lists_over_two_seconds_and_keeps_one_second(tmp_path):
    doc, _ = doc_for(tmp_path)
    rows = P.listed(doc)
    assert [round(r["len"], 1) for r in rows] == [4.0, 3.0, 3.0]
    first = rows[0]
    # whole silent gap: half a second kept each side, on frames
    assert abs((first["cut"][0] - first["start"]) - 0.5) <= 0.05
    assert abs((first["end"] - first["cut"][1]) - 0.5) <= 0.05
    assert abs(first["result"] - 1.0) <= 0.08
    for r in rows:
        for t in r["cut"]:
            assert abs(t * 25 - round(t * 25)) < 1e-6


def test_tighter_lists_shorter_pauses_and_keeps_half_a_second(tmp_path):
    doc, _ = doc_for(tmp_path, preset="tighter")
    assert doc["settings"]["over"] == 1.2 and doc["settings"]["keep_frames"] == 12
    rows = P.listed(doc)
    assert [round(r["len"], 1) for r in rows] == [4.0, 1.5, 3.0, 3.0]
    plain = [r for r in rows if abs(r["silent"][1] - r["end"]) < 0.05]   # no breath in the gap
    assert plain and all(abs(r["result"] - 0.48) <= 0.08 for r in plain)


def test_breath_before_the_next_word_is_kept(tmp_path):
    doc, _ = doc_for(tmp_path, preset="tighter")
    row = [r for r in P.listed(doc) if r["len"] == pytest.approx(3.0, abs=0.05) and not r["between"]][0]
    breath_start = row["end"] - 0.3
    assert row["silent"][1] <= breath_start + 0.02          # silence stops at the breath
    assert row["cut"][1] <= breath_start - C.MARGIN + 0.02 + 1 / 25  # the cut stays clear of it


def test_keep_zero_frames_still_leaves_a_margin(tmp_path):
    doc, _ = doc_for(tmp_path, keep_frames=0)
    first = P.listed(doc)[0]
    assert first["result"] >= 2 * C.MARGIN - 0.001
    assert first["result"] < 0.3


def test_between_speakers_switch(tmp_path):
    doc, _ = doc_for(tmp_path, between=False)
    assert not any(r["between"] for r in P.listed(doc))
    doc["settings"]["between"] = True
    assert any(r["between"] for r in P.listed(doc))


def test_slider_moves_switch_preset_to_custom_and_clamp():
    s = P.settings_from(preset="natural")
    assert s["preset"] == "natural"
    s = P.settings_from(s, keep_frames=13)
    assert s["preset"] == "custom"
    s = P.settings_from(s, over=1.2, keep_frames=12)
    assert s["preset"] == "tighter"
    s = P.settings_from(over=20, keep_frames=999)
    assert s["over"] == 8.0 and s["keep_frames"] == 125
    s = P.settings_from(fps=30, preset="tighter")
    assert s["keep_frames"] == 15


def test_kept_pauses_are_not_cut_and_choices_survive_fader_moves(tmp_path):
    doc, _ = doc_for(tmp_path)
    rows = P.listed(doc)
    P.set_choices(doc, keep_ids=[rows[0]["id"]])
    assert len(P.pause_ranges(doc, FRAME)) == len(rows) - 1
    doc["settings"] = P.settings_from(doc["settings"], preset="tighter")
    again = P.listed(doc)
    assert again[0]["id"] == rows[0]["id"] and again[0]["choice"] == "keep"
    P.set_choices(doc, trim_ids=[rows[0]["id"]])
    assert P.listed(doc)[0]["choice"] == "trim"


def test_ranges_are_exact_frames_even_for_ntsc(tmp_path):
    doc, _ = doc_for(tmp_path)
    ntsc = Fraction(1001, 30000)
    for frame in (FRAME, ntsc):
        rs = P.pause_ranges(doc, frame, total=Fraction(60))
        assert rs
        for a, b in rs:
            assert isinstance(a, Fraction) and (a / frame).denominator == 1 and (b / frame).denominator == 1
            assert b - a >= 2 * frame


def test_merge_with_filler_cuts(tmp_path):
    f = FRAME
    fillers = [(Fraction(10), Fraction(11)), (Fraction(30), Fraction(31))]
    pauses = [(Fraction(10, 1) + f * 10, Fraction(12)), (Fraction(31) + f, Fraction(33))]
    m = P.merge_ranges(fillers + pauses, 2 * f)
    assert m == [(Fraction(10), Fraction(12)), (Fraction(30), Fraction(33))]


def test_add_pause_cuts_reads_the_file(tmp_path):
    doc, _ = doc_for(tmp_path)
    path = tmp_path / "pauses.json"
    P.save_doc(doc, path)
    cuts = P.add_pause_cuts([(Fraction(1), Fraction(2))], path, FRAME, Fraction(60))
    assert cuts[0] == (Fraction(1), Fraction(2)) and len(cuts) == 1 + len(P.listed(doc))
    assert cuts == sorted(cuts)


def test_word_timings_only_without_audio(tmp_path):
    _, _, words = build(tmp_path, PLAN)
    cands, skipped = P.find_candidates(words, None)
    assert len(cands) == 5 and not skipped   # can't tell the untranscribed speech without audio
    rows = P.listed({"settings": P.settings_from(), "candidates": cands})
    assert all(abs(r["result"] - 1.0) <= 0.08 for r in rows)


def test_reads_24_bit_wav(tmp_path):
    audio, _, _ = build(tmp_path, words_run(2) + [("p", 2.5, None)] + words_run(2), width=3)
    x, rate = read_mono(audio)
    assert rate == RATE and -1 <= x.min() and x.max() <= 1
    env = envelope_db(audio)
    assert max(env) > -30 and min(env) < -60


def test_cli_find_show_set_choose(tmp_path, capsys):
    audio, wp, _ = build(tmp_path, PLAN)
    out = tmp_path / "report" / "pauses.json"
    out.parent.mkdir()
    clips = tmp_path / "review" / "clips"
    assert cli(["find", str(wp), "--audio", str(audio), "-o", str(out), "--clips", str(clips),
                "--csv", str(tmp_path / "pauses.csv")]) == 0
    doc = json.loads(out.read_text())
    assert doc["settings"]["preset"] == "natural"
    c0 = doc["candidates"][0]
    with wave.open(str(clips / c0["clip"])) as w:
        assert w.getframerate() == 32000
        assert abs(w.getnframes() / 32000 - (c0["len"] + 0.8 + 1.6)) < 0.05
    assert c0["clip_start"] == pytest.approx(c0["start"] - 0.8, abs=0.01)
    assert cli(["choose", str(out), "--keep", "2"]) == 0
    kept = json.loads(out.read_text())["choices"]
    assert list(kept.values()) == ["keep"]
    assert cli(["set", str(out), "--preset", "tighter"]) == 0
    assert cli(["show", str(out)]) == 0
    text = capsys.readouterr().out
    assert "4 long pauses (tighter" in text and "1 kept whole" in text
    # finding again keeps Wayne's choices and settings
    assert cli(["find", str(wp), "--audio", str(audio), "-o", str(out)]) == 0
    doc = json.loads(out.read_text())
    assert doc["choices"] == kept and doc["settings"]["preset"] == "tighter"
    assert cli(["choose", str(out), "--keep", "99"]) == 2


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_review_page_rule_matches_python(tmp_path):
    """app/web/pauses-core.js must list and trim exactly like core.py."""
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    doc, _ = doc_for(tmp_path)
    js = Path(__file__).resolve().parent.parent / "app" / "web" / "pauses-core.js"
    for settings in (P.settings_from(), P.settings_from(preset="tighter"),
                     P.settings_from(keep_frames=0, between=False), P.settings_from(over=1.0, keep_frames=75)):
        doc["settings"] = settings
        want = [(r["id"], r["cut"], r["result"]) for r in P.listed(doc)]
        script = (f"const P=require({json.dumps(str(js))});"
                  f"const d={json.dumps(doc)};"
                  "console.log(JSON.stringify(P.listed(d.candidates,d.settings,d.choices).map(r=>[r.id,r.cut,r.result])))")
        got = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
        assert len(got) == len(want)
        for (i1, c1, r1), (i2, c2, r2) in zip(got, want):
            assert i1 == i2 and r1 == pytest.approx(r2, abs=1e-3)
            assert c1 == pytest.approx(c2, abs=1e-4)


def test_presets_give_the_same_frames_in_python_and_on_the_page():
    """Tighter at 25 fps is 12 frames (half a frame rounds down) on both sides."""
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    js = Path(__file__).resolve().parent.parent / "app" / "web" / "pauses-core.js"
    for fps in (23.976, 24, 25, 29.97, 30, 50, 59.94):
        for name in ("natural", "tighter"):
            s = P.settings_from(fps=fps, preset=name)
            script = (f"const P=require({json.dumps(str(js))});"
                      f"const s=P.applyPreset({json.dumps(s)},{json.dumps(name)});"
                      "console.log(JSON.stringify([s.keep_frames,P.presetName(s)]))")
            got = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
            assert got == [s["keep_frames"], name], (fps, name)
    assert P.settings_from(fps=25, preset="tighter")["keep_frames"] == 12
