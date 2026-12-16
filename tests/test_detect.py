import csv
import json
from fractions import Fraction

from fillercut.detect import detect, write_report, timecode


def W(text, s, e):
    return {"text": text, "start": s, "end": e, "prob": 1.0}


def test_normalizes_case_and_punct():
    words = [W("Um,", 0.0, 0.3), W("hello", 0.4, 0.6), W("UH...", 0.7, 0.9)]
    out = detect(words, ["um", "uh"], [])
    assert [f["text"] for f in out] == ["Um,", "UH..."]
    assert [f["index"] for f in out] == [0, 1]


def test_multiword():
    words = [W("so", 0.0, 0.2), W("you", 0.3, 0.4), W("know,", 0.4, 0.6), W("it", 0.7, 0.8)]
    out = detect(words, ["you know"], [])
    assert len(out) == 1
    assert out[0]["text"] == "you know,"
    assert (out[0]["start"], out[0]["end"]) == (0.3, 0.6)


def test_ambiguous_flagged():
    words = [W("like", 0.0, 0.2), W("um", 0.3, 0.5)]
    out = detect(words, ["um"], ["like"])
    assert {f["text"]: f["needs_review"] for f in out} == {"like": True, "um": False}
    assert all(f["keep"] is False for f in out)


def test_word_not_in_list_ignored():
    assert detect([W("umbrella", 0, 1)], ["um"], []) == []


def test_longest_match_wins():
    words = [W("I", 0, 0.1), W("mean", 0.1, 0.3)]
    out = detect(words, ["i mean"], ["i"])
    assert len(out) == 1 and out[0]["needs_review"] is False


def test_report_timecode(tmp_path):
    assert timecode(61.5, Fraction(25)) == "00:01:01:12"
    fillers = detect([W("um", 61.5, 61.8)], ["um"], [])
    write_report(fillers, tmp_path / "f.csv", tmp_path / "f.json", Fraction(25))
    rows = list(csv.DictReader(open(tmp_path / "f.csv")))
    assert rows[0]["timecode_start"] == "00:01:01:12"
    assert rows[0]["text"] == "um"
    assert json.loads((tmp_path / "f.json").read_text())["fillers"][0]["start"] == 61.5


def test_spelling_variants():
    words = [W("Umm,", 0, 0.2), W("Uhh", 0.3, 0.5), W("Hmmm.", 0.6, 0.8), W("summer", 0.9, 1.0)]
    out = detect(words, ["um", "uh", "hmm"], [])
    assert [f["text"] for f in out] == ["Umm,", "Uhh", "Hmmm."]


def test_timecode_tcstart_and_dropframe():
    assert timecode(1.0, Fraction(25), tc_start=3600) == "01:00:01:00"
    fps = Fraction(30000, 1001)
    # frame 1800 at 29.97 DF displays as 00:01:00;02
    assert timecode(Fraction(1800) / fps, fps, drop_frame=True) == "00:01:00;02"
    assert timecode(Fraction(17982) / fps, fps, drop_frame=True) == "00:10:00;00"


def test_hesitation_spellings_in_default_list():
    from fillercut.detect import DEFAULT_FILLERS
    words = [{"text": t, "start": i, "end": i + 0.5} for i, t in enumerate(["Eh,", "erm", "Uhm.", "ehm"])]
    assert len(detect(words, DEFAULT_FILLERS, [])) == 4
