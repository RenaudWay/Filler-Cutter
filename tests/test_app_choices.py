import json
import shutil
import wave
from pathlib import Path

import pytest

from app import choices as CH
from app.pipeline import run_tool

FIXTURE = Path(__file__).parent / "fixtures" / "multicam.fcpxml"


class Rec:
    def __init__(self, out="ok"):
        self.calls, self.out = [], out

    def __call__(self, argv, log):
        self.calls.append(list(argv))
        return 0, self.out


def _interview(tmp_path, name="Test "):
    d = tmp_path / name
    (d / "report").mkdir(parents=True)
    shutil.copy(FIXTURE, d / f"{name}.fcpxml")
    return d


FULL = {"settings": [{"who": "Host", "speaker": "Sam Host", "frames": 2, "likely": True},
                     {"who": "Guest", "speaker": "Guest 3", "frames": 3, "likely": False}],
        "who": {"12": "Guest", "40": "Host"}, "fs_cut": [55, 61], "dk_on": [76],
        "cut": [38, 40], "dont_cut": [9]}


def test_save_runs_the_commands_in_order(tmp_path):
    d = _interview(tmp_path)
    f = str(d / "report" / "fillers.json")
    tool = Rec()
    CH.save_choices(d, FULL, tool=tool)
    assert tool.calls == [
        ["speaker", "Sam Host", "2", "--likely-ums"],
        ["speaker", "Guest 3", "3", "--no-likely-ums"],
        ["who", f, "12=Guest", "40=Host"],
        ["approve", f, "55", "61", "76", "--only"],
        ["force", f, "38", "40", "--skip", "9", "--only"],
    ]
    saved = json.loads((d / "choices.json").read_text())
    assert saved["fs_cut"] == [55, 61] and "saved_at" in saved


def test_save_without_who_changes_and_empty_lists(tmp_path):
    d = _interview(tmp_path)
    f = str(d / "report" / "fillers.json")
    tool = Rec()
    CH.save_choices(d, {"settings": [{"who": "", "speaker": "Sam", "frames": 2, "likely": True}],
                        "who": {}, "fs_cut": [], "dk_on": [], "cut": [], "dont_cut": []}, tool=tool)
    assert tool.calls == [
        ["speaker", "Sam", "2", "--likely-ums"],
        ["approve", f, "--only"],          # un-approves every false start
        ["force", f, "--only"],            # clears every earlier Cut choice
    ]


def test_save_stops_on_a_failed_command(tmp_path):
    d = _interview(tmp_path)

    def bad(argv, log):
        return (1, "error: not false-start rows: [5]") if argv[0] == "approve" else (0, "")
    with pytest.raises(CH.ChoiceError, match="not false-start rows"):
        CH.save_choices(d, dict(FULL, fs_cut=[5]), tool=bad)
    assert not (d / "choices.json").exists()


def test_save_rejects_odd_input(tmp_path):
    d = _interview(tmp_path)
    with pytest.raises(CH.ChoiceError):
        CH.save_choices(d, dict(FULL, who={"12": "Somebody"}), tool=Rec())
    with pytest.raises(CH.ChoiceError):
        CH.save_choices(d, dict(FULL, cut=["1; rm"]), tool=Rec())


def test_next_version(tmp_path):
    d = _interview(tmp_path)
    assert CH.next_version(d) == 1
    (d / "Test  (fillers cut v1).fcpxml").write_text("x")
    (d / "Test  (fillers cut v3).fcpxml").write_text("x")
    assert CH.next_version(d) == 4


def test_make_never_overwrites(tmp_path):
    d = _interview(tmp_path)
    target = d / "Test  (fillers cut v1).fcpxml"
    orig = CH.next_version
    try:
        CH.next_version = lambda interview: 1  # as if the folder scan missed v1
        target.write_text("Wayne's earlier version")

        def tool(argv, log):
            out = Path(argv[argv.index("-o") + 1])
            shutil.copy(FIXTURE, out)
            return 0, f"1 cuts, removed 0.40s (10 frames), 2 markers, 0 labelled false starts -> {out}"
        got = CH.make_fcp(d, d / "Test .fcpxml", "Sam", None, tool=tool)
    finally:
        CH.next_version = orig
    assert got["version"] == 2
    assert target.read_text() == "Wayne's earlier version"


def test_make_argv(tmp_path):
    d = _interview(tmp_path)
    out = d / "Test  (fillers cut v1).fcpxml"
    line = f"3 cuts, removed 2.40s (60 frames), 12 markers, 1 labelled false starts -> {out}"

    def tool(argv, log):
        tool.argv = argv
        shutil.copy(FIXTURE, out)
        return 0, "DTD check passed\n" + line
    got = CH.make_fcp(d, d / "Test .fcpxml", "Sam Host", "Sam Guest", tool=tool)
    assert tool.argv == ["cut", str(d / "Test .fcpxml"), str(d / "report" / "fillers.json"),
                         "-o", str(out), "--name", "Test  (fillers cut v1)",
                         "--host-as", "Sam Host", "--guest-as", "Sam Guest"]
    assert (got["version"], got["cuts"], got["saved_s"], got["markers"], got["labels"]) == (1, 3, 2.4, 12, 1)
    assert got["file"] == str(out)

    def tool1(argv, log):
        tool1.argv = argv
        shutil.copy(FIXTURE, Path(argv[argv.index("-o") + 1]))
        return 0, line.replace("v1", "v2")
    CH.make_fcp(d, d / "Test .fcpxml", "Sam", None, tool=tool1)
    assert tool1.argv[-2:] == ["--speaker", "Sam"] and "v2" in tool1.argv[4]


def _silent(path, seconds=30):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 16000 * seconds)


def test_make_real_run(tmp_path):
    d = _interview(tmp_path, "Interview")
    wav = d / "Interview.wav"
    _silent(wav)
    words = [{"text": "So", "start": 1.0, "end": 1.2, "prob": 1},
             {"text": "um,", "start": 4.0, "end": 4.6, "prob": 1},
             {"text": "I", "start": 4.7, "end": 4.8, "prob": 1},
             {"text": "uh", "start": 12.0, "end": 12.5, "prob": 1}]
    rep = d / "report"
    (rep / "words.json").write_text(json.dumps({"words": words, "media": str(wav)}))
    code, out = run_tool(["detect", str(rep / "words.json"), "--fcpxml", str(d / "Interview.fcpxml"),
                          "-o", str(rep / "fillers.json"), "--csv", str(rep / "fillers.csv")], rep / "t.log")
    assert code == 0, out
    got = CH.make_fcp(d, d / "Interview.fcpxml", "Sam", None)
    assert Path(got["file"]).name == "Interview (fillers cut v1).fcpxml"
    assert got["valid"] is not False, got["message"]
    assert got["cuts"] == 0 and got["markers"] >= 2  # silence: nothing cuts cleanly, markers instead
    assert got["new_length_s"] == 30.0
    assert (d / "Interview.fcpxml").read_text() == FIXTURE.read_text()


def test_two_makes_at_once_never_share_a_version(tmp_path):
    # review finding 2: two review tabs pressing MAKE together
    import threading
    import time
    d = _interview(tmp_path)

    def slow(argv, log):
        out = Path(argv[argv.index("-o") + 1])
        time.sleep(0.3)
        shutil.copy(FIXTURE, out)
        return 0, f"1 cuts, removed 0.40s (10 frames), 2 markers, 0 labelled false starts -> {out}"
    got = []
    ts = [threading.Thread(target=lambda: got.append(CH.make_fcp(d, d / "Test .fcpxml", "Sam", None, tool=slow)))
          for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(g["version"] for g in got) == [1, 2]


def test_a_failed_make_leaves_no_version_file(tmp_path):
    d = _interview(tmp_path)
    with pytest.raises(CH.ChoiceError):
        CH.make_fcp(d, d / "Test .fcpxml", "Sam", None, tool=lambda argv, log: (1, "error: broke"))
    assert CH.next_version(d) == 1
