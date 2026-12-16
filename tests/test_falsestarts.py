import json
import shutil
import wave
from array import array
from pathlib import Path

import pytest

from fillercut import cli, clearance as C, falsestarts as FS, fcpxml as X

RATE = 16000
FIX = Path(__file__).parent / "fixtures" / "multicam.fcpxml"


def sig(loud, length=8.0, amp=8000):
    s = array("h", [0]) * int(length * RATE)
    for i in range(len(s)):
        t = i / RATE
        a = amp if any(x <= t < y for x, y in loud) else 20
        s[i] = a if i % 2 else -a
    return s


# "aspect," | breath | "you know what is um" | pause | "what do you think"
SOUND = [(0.5, 1.5), (2.0, 3.2), (3.8, 5.5)]
WORDS = [
    {"text": "aspect,", "start": 0.6, "end": 1.5, "prob": 1.0},
    {"text": "you", "start": 2.1, "end": 2.3, "prob": 1.0},
    {"text": "know,", "start": 2.3, "end": 2.5, "prob": 1.0},
    {"text": "what", "start": 2.5, "end": 2.7, "prob": 1.0},
    {"text": "is,", "start": 2.7, "end": 2.9, "prob": 0.2},
    {"text": "um,", "start": 2.9, "end": 3.2, "prob": 0.1},
    {"text": "what", "start": 3.9, "end": 4.2, "prob": 1.0},
    {"text": "do", "start": 4.2, "end": 4.4, "prob": 1.0},
]
PICK = {"from": 1, "to": 5, "restart": 6, "why": "restarts the question"}


def report():
    return {"fillers": [{"index": 0, "text": "um,", "start": 2.9, "end": 3.2, "keep": False,
                         "needs_review": False}]}


def test_add_picks_builds_entries_and_keeps_approval():
    data = report()
    (fs,) = FS.add_picks(data, WORDS, [PICK])
    assert fs["text"] == "you know, what is, um," and fs["restart_text"] == "what"
    assert fs["approved"] is False and [f["index"] for f in data["fillers"]] == [0, 1]
    fs_entry = [f for f in data["fillers"] if f.get("type") == "false_start"][0]
    fs_entry["approved"] = True
    FS.add_picks(data, WORDS, [PICK])          # re-adding keeps Wayne's approval
    assert [f for f in data["fillers"] if f.get("type") == "false_start"][0]["approved"]
    with pytest.raises(ValueError):
        FS.add_picks(data, WORDS, [{"from": 3, "to": 2, "restart": 4}])


def test_cut_keeps_breath_and_ends_just_before_restart():
    a = C.Audio(sig(SOUND), RATE)
    (fs,) = FS.add_picks(report(), WORDS, [PICK])
    m = FS.measure(fs, a, 25, shift=0.1, words=WORDS)
    assert m["problem"] is None
    start, end = m["cut"]
    assert 1.5 < start < 2.0 and 2.0 - start <= 0.07      # just before "you", breath kept
    assert 3.2 < end < 3.8 and 3.8 - end <= 0.07          # just before "what"
    assert (start * 25) % 1 == 0 and (end * 25) % 1 == 0  # on frames


def test_no_pause_before_restart_is_not_cut():
    a = C.Audio(sig([(0.5, 1.5), (2.0, 5.5)]), RATE)    # fragment runs into the restart
    (fs,) = FS.add_picks(report(), WORDS, [PICK])
    m = FS.measure(fs, a, 25, shift=0.1, words=WORDS)
    assert m["cut"] is None and m["problem"]


def test_cut_never_takes_a_confident_word_outside_the_fragment():
    a = C.Audio(sig(SOUND), RATE)
    words = [dict(w) for w in WORDS]
    words.insert(6, {"text": "really", "start": 3.5, "end": 3.7, "prob": 0.95})  # in the pause?
    pick = {"from": 1, "to": 5, "restart": 7}
    (fs,) = FS.add_picks(report(), words, [pick])
    m = FS.measure(fs, a, 25, shift=0.1, words=words)
    assert m["cut"] is None and "really" in m["problem"]


def test_labels_are_disabled_titles_with_blue_markers_and_valid(tmp_path):
    tree, n = X.add_labels(X.load(FIX), [(12.48, 13.6, "False start (not cut): you know, what is")],
                           template=None)
    assert n == 1
    clip = X.find_spine(tree)[1]
    title = clip.find("title")
    assert title.get("enabled") == "0" and title.get("name").startswith("False start")
    assert title.get("offset") == "312/25s" and title.get("lane") == "1"
    marker = clip.find("marker")
    assert marker.get("completed") is None          # standard (blue), not a to-do
    effect = [e for e in tree.getroot().iter("effect") if e.get("id") == title.get("ref")][0]
    assert "Basic Title" in effect.get("uid")
    tags = [c.tag for c in clip]
    assert tags.index("title") < tags.index("marker")
    p = tmp_path / "o.fcpxml"
    X.save(X.apply_cuts(tree, []), p)
    ok, msg = X.validate(p, "1.11")
    assert ok in (True, None), msg


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_cli_false_start_needs_approval(tmp_path, capsys):
    wav = tmp_path / "t.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
        w.writeframes(sig(SOUND).tobytes())
    (tmp_path / "words.json").write_text(json.dumps({"words": WORDS}))
    rep = tmp_path / "f.json"
    rep.write_text(json.dumps({"media": str(wav), "shift": 0.1,
                               "words": str(tmp_path / "words.json"), "fillers": []}))
    (tmp_path / "picks.json").write_text(json.dumps({"picks": [PICK]}))
    cli.main(["false-starts", str(rep), str(tmp_path / "picks.json")])
    out = tmp_path / "o.fcpxml"
    cli.main(["cut", str(FIX), str(rep), "-o", str(out), "--min-clear", "3", "--no-validate"])
    assert "0 cuts" in capsys.readouterr().out
    t = X.load(out)
    assert [x.get("name") for x in t.iter("title") if x.get("enabled") == "0"][0].startswith("False start")
    cli.main(["approve", str(rep), "1"])
    cli.main(["cut", str(FIX), str(rep), "-o", str(out), "--min-clear", "3", "--no-validate"])
    assert "1 cuts" in capsys.readouterr().out
    assert not [x for x in X.load(out).iter("title") if x.get("enabled") == "0"]
    assert (tmp_path / "f (before last change).json").exists()


def test_labels_share_one_lane():
    tree, n = X.add_labels(X.load(FIX), [(11.0, 11.5, "a"), (13.0, 13.5, "b"), (15.0, 15.5, "c")],
                           template=None)
    lanes = {t.get("lane") for t in X.find_spine(tree)[1].iter("title") if t.get("enabled") == "0"}
    assert n == 3 and lanes == {"1"}
