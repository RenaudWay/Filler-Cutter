import json
import shutil
from fractions import Fraction as F
from pathlib import Path

import pytest

from fillercut import cli, fcpxml as X

FIX = Path(__file__).parent / "fixtures" / "multicam.fcpxml"


def words_file(tmp_path):
    words = [
        {"text": "So", "start": 1.0, "end": 1.2, "prob": 1},
        {"text": "um,", "start": 4.0, "end": 4.6, "prob": 1},
        {"text": "I", "start": 4.7, "end": 4.8, "prob": 1},
        {"text": "like", "start": 5.0, "end": 5.3, "prob": 1},
        {"text": "uh", "start": 12.0, "end": 12.5, "prob": 1},
    ]
    p = tmp_path / "words.json"
    p.write_text(json.dumps({"words": words}))
    return p


def test_cli_detect_then_cut(tmp_path, capsys):
    proj = tmp_path / "proj.fcpxml"
    shutil.copy(FIX, proj)
    original = proj.read_text()
    w = words_file(tmp_path)
    cli.main(["detect", str(w), "--fcpxml", str(proj),
              "-o", str(tmp_path / "f.json"), "--csv", str(tmp_path / "f.csv")])
    fillers = json.loads((tmp_path / "f.json").read_text())["fillers"]
    assert [f["text"] for f in fillers] == ["So", "um,", "like", "uh"]
    assert [f["needs_review"] for f in fillers] == [True, False, True, False]
    assert "00:00:04:00" in (tmp_path / "f.csv").read_text()

    out = tmp_path / "out.fcpxml"
    cli.main(["cut", str(proj), str(tmp_path / "f.json"), "-o", str(out),
              "--pre", "0", "--post", "0", "--no-refine", "--min-clear", "0"])
    msg = capsys.readouterr().out
    assert "2 cuts" in msg  # ambiguous words are not cut until reviewed
    t = X.load(out)
    assert X.sequence_info(t)["duration"] == F(30) - F(15, 25) - F(12, 25)  # uh end 12.5s snaps in to frame 312
    assert proj.read_text() == original


def test_cut_includes_reviewed_ambiguous(tmp_path, capsys):
    w = words_file(tmp_path)
    cli.main(["detect", str(w), "--fps", "25", "-o", str(tmp_path / "f.json"),
              "--csv", str(tmp_path / "f.csv")])
    data = json.loads((tmp_path / "f.json").read_text())
    for f in data["fillers"]:
        if f["text"] == "like":
            f["needs_review"] = False  # Claude/Wayne reviewed: cut it
    (tmp_path / "f.json").write_text(json.dumps(data))
    cli.main(["cut", str(FIX), str(tmp_path / "f.json"), "-o", str(tmp_path / "o.fcpxml"),
              "--pre", "0", "--post", "0", "--no-refine", "--min-clear", "0"])
    assert "3 cuts" in capsys.readouterr().out


def test_cut_refuses_overwrite(tmp_path):
    proj = tmp_path / "p.fcpxml"
    shutil.copy(FIX, proj)
    (tmp_path / "f.json").write_text(json.dumps({"fillers": []}))
    with pytest.raises(SystemExit):
        cli.main(["cut", str(proj), str(tmp_path / "f.json"), "-o", str(proj)])


def test_report_uses_sequence_tcstart(tmp_path):
    proj = tmp_path / "p.fcpxml"
    proj.write_text(FIX.read_text().replace('tcStart="0s" tcFormat', 'tcStart="3600s" tcFormat'))
    cli.main(["detect", str(words_file(tmp_path)), "--fcpxml", str(proj),
              "-o", str(tmp_path / "f.json"), "--csv", str(tmp_path / "f.csv")])
    assert "01:00:04:00" in (tmp_path / "f.csv").read_text()


def test_cut_needs_audio_when_refining(tmp_path):
    (tmp_path / "f.json").write_text(json.dumps({"fillers": []}))
    with pytest.raises(SystemExit, match="--audio"):
        cli.main(["cut", str(FIX), str(tmp_path / "f.json"), "-o", str(tmp_path / "o.fcpxml")])


def test_detect_records_prev_and_next(tmp_path):
    cli.main(["detect", str(words_file(tmp_path)), "--fps", "25",
              "-o", str(tmp_path / "f.json"), "--csv", str(tmp_path / "f.csv")])
    um = [f for f in json.loads((tmp_path / "f.json").read_text())["fillers"] if f["text"] == "um,"][0]
    assert (um["prev_end"], um["next_start"]) == (1.2, 4.7)


def test_cut_also_trims_long_pauses(tmp_path, capsys):
    # 1.2 (27 Dec): --pauses adds the long pauses kept in pauses.json to the cut
    proj = tmp_path / "proj.fcpxml"
    shutil.copy(FIX, proj)
    w = words_file(tmp_path)
    cli.main(["detect", str(w), "--fcpxml", str(proj),
              "-o", str(tmp_path / "f.json"), "--csv", str(tmp_path / "f.csv")])
    pz = tmp_path / "pauses.json"
    pz.write_text(json.dumps({"version": 1, "choices": {}, "skipped": [],
        "settings": {"preset": "natural", "over": 2.0, "keep_frames": 25, "fps": 25.0, "between": True},
        "candidates": [{"id": "p5300", "start": 5.3, "end": 12.0, "len": 6.7, "silent": [5.3, 12.0],
                        "between": False, "before": "like", "after": "uh"}]}))
    base = ["cut", str(proj), str(tmp_path / "f.json"), "--pre", "0", "--post", "0",
            "--no-refine", "--min-clear", "0"]
    cli.main(base + ["-o", str(tmp_path / "plain.fcpxml")])
    plain = X.sequence_info(X.load(tmp_path / "plain.fcpxml"))["duration"]
    capsys.readouterr()
    cli.main(base + ["-o", str(tmp_path / "out.fcpxml"), "--pauses", str(pz)])
    assert "1 long pause trimmed" in capsys.readouterr().out
    # the 6.7 s pause becomes about 1 s: cut 5.8 -> 11.5 s, frame-aligned inward (frames 145 to 287)
    assert plain - X.sequence_info(X.load(tmp_path / "out.fcpxml"))["duration"] == F(142, 25)
