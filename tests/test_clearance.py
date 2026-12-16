import json
import shutil
import wave
from array import array
from fractions import Fraction as F
from pathlib import Path

import pytest

from fillercut import cli, clearance as C, fcpxml as X, speakers as S

RATE = 16000
FIX = Path(__file__).parent / "fixtures" / "multicam.fcpxml"


def sig(loud, length=6.0, amp=8000):
    s = array("h", [0]) * int(length * RATE)
    for i in range(len(s)):
        t = i / RATE
        a = amp if any(x <= t < y for x, y in loud) else 20
        s[i] = a if (i // 53) % 2 else -a  # ~150 Hz: voiced, like a real um (not hiss)
    return s


# "word ... um ... word": um at 2.0-2.4, pauses of 0.3 s and 0.4 s around it
CLEAR = [(0.5, 1.7), (2.0, 2.4), (2.8, 4.0)]
# um glued to the next word: only 20 ms gap after
TIGHT = [(0.5, 1.7), (2.0, 2.4), (2.42, 4.0)]


def um(start=2.1, end=2.5):  # Whisper's rough times (a bit late)
    return {"text": "um,", "start": start, "end": end, "keep": False}


def test_clear_um_cut_keeping_the_gap_before_and_up_to_the_next_word():
    a = C.Audio(sig(CLEAR), RATE)
    m = C.measure(um(), a, 25, shift=0.1)
    assert m["sound"] == pytest.approx([2.0, 2.4], abs=0.02)
    assert m["clear_before"] == pytest.approx(7.5, abs=0.5)   # 0.3 s at 25 fps
    assert m["clear_after"] == pytest.approx(10, abs=0.5)     # 0.4 s
    (c,), marks = C.split([m], min_clear=3, fps=25)
    assert marks == []
    # Wayne's way: the pause before (1.7-2.0) stays, the um and the pause after go
    assert c["start"] == pytest.approx(1.96, abs=0.01) and c["end"] == pytest.approx(2.76, abs=0.01)
    assert c["pre"] == c["post"] == 0


def test_tight_um_is_marked_not_cut():
    a = C.Audio(sig(TIGHT), RATE)
    m = C.measure(um(), a, 25, shift=0.1)
    assert m["clear_after"] < 1
    cuts, (marked,) = C.split([m], min_clear=1, fps=25)
    assert cuts == []


def test_sound_running_into_words_is_never_cut():
    # no pause at all for 3 s: the "sound" is far longer than the word
    a = C.Audio(sig([(0.5, 3.5)]), RATE)
    m = C.measure(um(), a, 25)
    assert m["sound"] is None and m["clear"] == 0
    cuts, _ = C.split([m], min_clear=0, fps=25)
    assert cuts == []


def test_kept_fillers_ignored():
    a = C.Audio(sig(CLEAR), RATE)
    m = C.measure(dict(um(), keep=True), a, 25)
    assert C.split([m], 0, 25) == ([], [])


def test_shift_estimated_from_words_after_pauses():
    loud = [(k, k + 0.6) for k in (0.5, 1.5, 2.5, 3.5, 4.5)] * 1
    a = C.Audio(sig(loud), RATE)
    words = [{"start": x + 0.15, "end": y} for x, y in loud] * 3
    assert C.estimate_shift(words, a) == pytest.approx(0.15, abs=0.02)


def test_markers_placed_in_source_time_and_dtd_order():
    tree, n = X.add_markers(X.load(FIX), [(12.52, "Filler not cut: um")])
    assert n == 1
    second = X.find_spine(tree)[1]               # mc-clip at 10s, start 10s
    m = second.find("marker")
    assert m.get("start") == "313/25s" and m.get("completed") == "0"
    tags = [c.tag for c in second]
    assert tags.index("marker") > max(i for i, t in enumerate(tags) if t == "mc-source")


def test_markers_survive_cuts_and_validate(tmp_path):
    tree, _ = X.add_markers(X.load(FIX), [(12.52, "Filler not cut: um")])
    out = X.apply_cuts(tree, [(F(4), F(5))])
    found = [(c.get("offset"), m.get("start")) for c in X.find_spine(out) for m in c.findall("marker")]
    assert found == [("9s", "313/25s")]   # clip rippled 1 s earlier, marker kept in source time
    p = tmp_path / "o.fcpxml"
    X.save(out, p)
    ok, msg = X.validate(p, "1.11")
    assert ok in (True, None), msg


def test_speaker_settings_roundtrip(tmp_path):
    f = tmp_path / "speakers.json"
    assert S.min_clear("Sam", f) == S.DEFAULT_MIN_CLEAR
    S.save("Sam", 4, "talks fast", f)
    assert S.min_clear("sam", f) == 4
    S.save("SAM", 2, path=f)
    # re-saving keeps the note and switch unless they're given again
    assert json.loads(f.read_text()) == {"SAM": {"min_clear": 2.0, "note": "talks fast"}}
    S.save("Sam", 2, path=f, likely_ums=False)
    assert S.likely_ums("sam", f) is False and S.likely_ums("Other", f) is True


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_cli_cut_clear_vs_marked(tmp_path, capsys):
    wav = tmp_path / "t.wav"
    # um at 2.0-2.4 (clear), uh at 4.4-4.8 glued to the next word at 4.82
    s = sig([(0.5, 1.7), (2.0, 2.4), (2.8, 4.1), (4.4, 4.8), (4.82, 5.8)], length=6.0)
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE); w.writeframes(s.tobytes())
    data = {"media": str(wav), "shift": 0.1, "fillers": [
        {"index": 0, "text": "um,", "start": 2.1, "end": 2.5, "needs_review": False, "keep": False},
        {"index": 1, "text": "uh,", "start": 4.5, "end": 4.9, "needs_review": False, "keep": False}]}
    (tmp_path / "f.json").write_text(json.dumps(data))
    out = tmp_path / "o.fcpxml"
    cli.main(["cut", str(FIX), str(tmp_path / "f.json"), "-o", str(out), "--min-clear", "3"])
    msg = capsys.readouterr()
    assert "1 cuts" in msg.out and "1 markers" in msg.out
    marks = [m.get("value") for m in X.load(out).iter("marker")]
    assert len(marks) == 1 and marks[0].startswith("Filler not cut: uh")


def test_possible_miss_times_not_shifted():
    # sound found by the gap check at 2.0-2.4 is exact; shifting it would land in the pause
    a = C.Audio(sig(CLEAR), RATE)
    m = C.measure({"text": "(sound, no word)", "start": 2.0, "end": 2.4, "possible_miss": True},
                  a, 25, shift=0.25)
    assert m["sound"] == pytest.approx([2.0, 2.4], abs=0.02)


def test_join_always_on_a_frame_inside_the_pause():
    # pause after the um is 2.41-2.445: 35 ms, with no 25 fps frame boundary inside
    a = C.Audio(sig([(0.5, 1.7), (2.0, 2.41), (2.445, 4.0)]), RATE)
    m = C.measure(um(), a, 25, shift=0.1)
    assert C.cut_edges(m, 25) is None
    cuts, (marked,) = C.split([m], min_clear=0, fps=25)
    assert cuts == []
    # a clear one: both joins are whole frames inside their pauses
    m = C.measure(um(), C.Audio(sig(CLEAR), RATE), 25, shift=0.1)
    a_, b_ = C.cut_edges(m, 25)
    assert (a_ * 25) % 1 == 0 and (b_ * 25) % 1 == 0
    assert m["pause_before"][0] < a_ < m["pause_before"][1]
    assert m["pause_after"][0] < b_ < m["pause_after"][1]


def test_likely_um_rule():
    a = C.Audio(sig(CLEAR), RATE)
    row = {"text": "(sound, no word)", "start": 2.0, "end": 2.4, "possible_miss": True,
           "needs_review": True, "keep": False, "index": 7}
    m = C.measure(row, a, 25)
    assert C.likely_um(m, 3, 25)
    cuts, marks = C.split([m], 3, 25, likely=True)
    assert len(cuts) == 1 and cuts[0]["likely_um"] and marks == []
    assert C.split([m], 3, 25, likely=False) == ([], [])     # switch off: left for Wayne
    assert C.split([m], 12, 25, likely=True) == ([], [])     # not enough quiet
    long = C.measure(dict(row, start=0.5, end=1.7), a, 25)    # 1.2 s: too long for an um
    assert not C.likely_um(long, 3, 25)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_cli_likely_um_cut_and_switch(tmp_path, capsys):
    wav = tmp_path / "t.wav"
    s = sig(CLEAR, length=6.0)
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE); w.writeframes(s.tobytes())
    data = {"media": str(wav), "shift": 0.0, "fillers": [
        {"index": 0, "text": "(sound, no word)", "start": 2.0, "end": 2.4,
         "needs_review": True, "keep": False, "possible_miss": True,
         "prev_end": 1.95, "next_start": 2.45}]}  # rough Whisper edges must not clip the cut
    (tmp_path / "f.json").write_text(json.dumps(data))
    out = tmp_path / "o.fcpxml"
    cli.main(["cut", str(FIX), str(tmp_path / "f.json"), "-o", str(out), "--min-clear", "3"])
    assert "1 cuts" in capsys.readouterr().out
    assert not list(X.load(out).iter("marker"))
    # the whole um and half of each pause went: 30 s - (2.6 - 1.84) = 29.24 s
    assert float(X.sequence_info(X.load(out))["duration"]) == pytest.approx(29.24, abs=0.05)
    cli.main(["cut", str(FIX), str(tmp_path / "f.json"), "-o", str(out), "--min-clear", "3",
              "--no-likely-ums"])
    assert "0 cuts" in capsys.readouterr().out
    assert [m.get("value") for m in X.load(out).iter("marker")] == ["Check: sound, no word"]


def test_sound_overlapping_a_confident_word_is_never_cut():
    # the "um" sound at 2.0-2.4 is really where Whisper puts a confident "the"
    a = C.Audio(sig(CLEAR), RATE)
    words = [{"text": "um,", "start": 2.1, "end": 2.5, "prob": 0.9},
             {"text": "the", "start": 2.15, "end": 2.45, "prob": 0.98}]
    m = C.measure(um(), a, 25, shift=0.1, words=words)
    assert m["clash"] == "the"
    assert C.split([m], 0, 25) == ([], [m])
    # a doubtful word there (Whisper 46% sure of "and") doesn't block the cut
    words[1]["prob"] = 0.46
    m = C.measure(um(), a, 25, shift=0.1, words=words)
    assert m["clash"] is None and len(C.split([m], 3, 25)[0]) == 1
    # the filler's own word never counts against it
    m = C.measure(um(), a, 25, shift=0.1, words=words[:1])
    assert m["clash"] is None


def test_likely_um_blocked_by_confident_word():
    a = C.Audio(sig(CLEAR), RATE)
    row = {"text": "(sound, no word)", "start": 2.0, "end": 2.4, "possible_miss": True,
           "needs_review": True, "keep": False}
    # Whisper puts "the" at 2.45: after the sound, until its 0.1 s offset is corrected
    words = [{"text": "the", "start": 2.45, "end": 2.7, "prob": 1.0}]
    m = C.measure(row, a, 25, shift=0.1, words=words)
    assert m["clash"] == "the" and not C.likely_um(m, 3, 25)


def test_hissy_sound_is_never_cut_as_an_um():
    # same clear pauses as CLEAR, but the "um" is hiss (like the f in "before")
    s = sig(CLEAR)
    for i in range(int(2.0 * RATE), int(2.4 * RATE)):
        s[i] = 8000 if i % 2 else -8000
    a = C.Audio(s, RATE)
    m = C.measure(um(), a, 25, shift=0.1)
    assert m["hiss"] > C.MAX_HISS and C.too_hissy(m)
    cuts, marks = C.split([m], min_clear=3, fps=25)
    assert cuts == [] and len(marks) == 1
    # "you know" isn't a single vowel, so it isn't hiss-checked
    assert C.measure(dict(um(), text="you know,"), a, 25, shift=0.1)["hiss"] is None


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_cut_anyway_cuts_a_tight_filler_without_a_marker(tmp_path, capsys):
    wav = tmp_path / "t.wav"
    s = sig([(0.5, 1.7), (2.0, 2.4), (2.8, 4.1), (4.4, 4.8), (4.82, 5.8)], length=6.0)
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE); w.writeframes(s.tobytes())
    data = {"media": str(wav), "shift": 0.1, "fillers": [
        {"index": 0, "text": "um,", "start": 2.1, "end": 2.5, "needs_review": False, "keep": False},
        {"index": 1, "text": "uh,", "start": 4.5, "end": 4.9, "needs_review": False, "keep": False}]}
    f = tmp_path / "f.json"
    f.write_text(json.dumps(data))
    cli.main(["force", str(f), "2"])
    assert json.loads(f.read_text())["fillers"][1]["force"] is True
    out = tmp_path / "o.fcpxml"
    cli.main(["cut", str(FIX), str(f), "-o", str(out), "--min-clear", "3", "--no-validate"])
    msg = capsys.readouterr()
    assert "1 cut by your choice" in msg.err and "0 markers" in msg.out
    cli.main(["force", str(f), "2", "--undo"])
    cli.main(["cut", str(FIX), str(f), "-o", str(out), "--min-clear", "3", "--no-validate"])
    assert "1 markers" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["force", str(f), "9"])


def test_forced_edges_use_whisper_times_when_the_sound_is_not_trusted():
    a = C.Audio(sig(TIGHT), RATE)
    m = C.measure(dict(um(), clash=None), a, 25, shift=0.1)
    m["clash"] = "word"  # pretend the guard fired
    fa, fb = C.forced_edges(m, sig(TIGHT), RATE, 25, shift=0.1)
    assert 1.9 <= fa <= 2.1 and 2.3 <= fb <= 2.5



@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_switching_off_an_auto_cut_leaves_it_in_with_a_marker(tmp_path, capsys):
    wav = tmp_path / "t.wav"
    s = sig(CLEAR, length=6.0)
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE); w.writeframes(s.tobytes())
    data = {"media": str(wav), "shift": 0.1, "fillers": [
        {"index": 0, "text": "um,", "start": 2.1, "end": 2.5, "needs_review": False, "keep": False}]}
    f = tmp_path / "f.json"
    f.write_text(json.dumps(data))
    out = tmp_path / "o.fcpxml"
    cli.main(["force", str(f), "--skip", "1"])
    cli.main(["cut", str(FIX), str(f), "-o", str(out), "--min-clear", "3", "--no-validate"])
    assert "0 cuts" in capsys.readouterr().out
    marks = [m.get("value") for m in X.load(out).iter("marker")]
    assert marks == ["Filler not cut: um (you chose not to cut)"]
    cli.main(["force", str(f), "1", "--undo"])  # back to automatic
    cli.main(["cut", str(FIX), str(f), "-o", str(out), "--min-clear", "3", "--no-validate"])
    assert "1 cuts" in capsys.readouterr().out


def test_hand_cut_finds_the_um_before_the_next_word_when_whisper_is_early():
    # speech 0.5-1.9 runs into a hissy bit 1.9-2.2, then a smooth um 2.2-2.8,
    # pause, next word at 3.3. Whisper put the um at 1.2-1.6 (a second early).
    s = sig([(0.5, 2.8), (3.3, 4.5)])
    for i in range(int(1.9 * RATE), int(2.2 * RATE)):
        s[i] = 8000 if i % 2 else -8000
    a = C.Audio(s, RATE)
    m = {"text": "Um,", "start": 1.2, "end": 1.6, "next_start": 3.3, "keep": False,
         "sound": None, "clash": None, "hiss": None, "pause_before": None, "pause_after": None}
    fa, fb = C.forced_edges(m, s, RATE, 25, 0.0, audio=a)
    assert 2.15 <= fa <= 2.25 and 2.8 < fb < 3.3



def test_um_glued_to_the_next_word_is_cut_up_to_where_that_word_starts():
    # "not ... [er]mental": pause 1.7-2.0, then er 2.0-2.5 runs into "mental" 2.5-3.2
    s_ = sig([(0.5, 1.7), (2.0, 3.2)])
    for i in range(int(2.45 * RATE), int(2.55 * RATE)):
        s_[i] = 300 if (i // 53) % 2 else -300  # the small dip between er and mental
    a = C.Audio(s_, RATE)
    words = [{"text": "not", "start": 0.5, "end": 1.6, "whisper_start": 0.5, "aligned": True, "prob": 1},
             {"text": "er", "start": 2.05, "end": 2.4, "whisper_start": 2.0, "aligned": True, "prob": 1},
             {"text": "mental", "start": 2.56, "end": 3.1, "whisper_start": 2.6, "aligned": True, "prob": 1}]
    f = {"text": "er", "start": 2.05, "end": 2.4, "whisper_start": 2.0, "keep": False}
    m = C.measure(f, a, 25, 0.0, words)
    assert m["oneside_end"] is not None and m["clash"] is None
    (c,), _ = C.split([m], 2, 25)
    assert c["start"] == pytest.approx(1.96, abs=0.01)
    assert 2.4 <= c["end"] <= 2.56  # ends where "mental" begins, never after


def test_cut_starts_before_a_soft_start_not_at_the_loud_part():
    # pause 1.7-2.0 near silence; the um starts softly at 1.95 (below the sound
    # level) and gets loud at 2.0: the cut must begin before 1.95
    s_ = sig(CLEAR)
    for i in range(int(1.95 * RATE), int(2.0 * RATE)):
        s_[i] = 120 if (i // 53) % 2 else -120
    a = C.Audio(s_, RATE)
    m = C.measure(um(), a, 25, shift=0.1)
    assert m["sound"][0] == pytest.approx(2.0, abs=0.02)
    (c,), _ = C.split([m], 3, 25)
    assert c["start"] <= 1.95


def _aw(t, s, e):
    return {"text": t, "start": s, "end": e, "a_end": e, "aligned": True, "prob": 0.9}


class _FakeAudio:
    """Loud everywhere except the given pauses (10 ms frames)."""
    def __init__(self, pauses, total=5.0):
        self.hop = 0.01
        self.pauses = pauses
        self.db = [(-70 if any(a <= k * 0.01 < b for a, b in pauses) else -20)
                   for k in range(int(total / 0.01))]


def test_word_cut_glued_both_sides_cuts_only_the_word():
    # "we didn't [live] get": no pauses at all; only "live" goes
    from fractions import Fraction
    words = [_aw("didn't", 1.0, 1.30), _aw("live", 1.36, 1.56), _aw("get", 1.62, 1.8)]
    a, b = C.word_cut(words, 1, 1, _FakeAudio([]), Fraction(25))
    assert isinstance(a, float) and 1.30 <= a <= 1.36 and 1.56 <= b <= 1.62
    assert abs(a * 25 - round(a * 25)) < 1e-6 and abs(b * 25 - round(b * 25)) < 1e-6


def test_word_cut_glued_before_keeps_pause_after():
    # "right. [Um,] <pause> you know": cut at the join, keep the pause
    words = [_aw("right.", 1.0, 1.2), _aw("Um,", 1.24, 1.5), _aw("you", 2.2, 2.3)]
    a, b = C.word_cut(words, 1, 1, _FakeAudio([(1.6, 2.18)]), 25)
    assert 1.2 <= a <= 1.24 and 1.6 <= b <= 1.68   # the pause after stays


def test_word_cut_pause_before_is_kept_and_pause_after_goes():
    words = [_aw("so", 1.0, 1.2), _aw("um", 1.6, 1.9), _aw("then", 2.4, 2.6)]
    a, b = C.word_cut(words, 1, 1, _FakeAudio([(1.25, 1.58), (1.95, 2.38)]), 25)
    assert 1.4 <= a <= 1.58 and 2.2 <= b <= 2.38


def test_word_cut_needs_aligned_words():
    words = [_aw("a", 0, 0.2), dict(_aw("b", 0.3, 0.5), aligned=False), _aw("c", 0.6, 0.8)]
    assert C.word_cut(words, 1, 1, _FakeAudio([]), 25) is None


def test_word_cut_takes_untranscribed_talk_with_it():
    # test 2, 3:43: "... to | <pause> <17 s of Danish, no words> | restart": all of it goes
    words = [_aw("some", 1.0, 1.3), _aw("to", 1.4, 1.6), _aw("Yeah", 20.0, 20.3)]
    a, b = C.word_cut(words, 1, 1, _FakeAudio([(1.65, 2.0)], total=25), 25)
    assert b > 19.7
