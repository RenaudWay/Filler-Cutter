import json
import shutil
import threading
import wave
from pathlib import Path

import pytest

from app import pipeline as P
from app.store import Store

FIXTURE = Path(__file__).parent / "fixtures" / "multicam.fcpxml"


def _wav(path, seconds=30, rate=8000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(seconds * rate))


class FakeTool:
    """Records argv and writes the files each command would make."""

    def __init__(self, fail_on=None, gate=None):
        self.calls, self.fail_on, self.gate = [], fail_on, gate

    def __call__(self, argv, log):
        if self.gate:
            self.gate.wait(5)
        self.calls.append(list(argv))
        Path(log).parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a") as fh:
            fh.write(" ".join(argv) + "\n")
        cmd = argv[0]
        if cmd == self.fail_on:
            return 1, "error: it broke"
        if cmd == "mix":
            _wav(Path(argv[argv.index("-o") + 1]))
        elif cmd == "transcribe":
            words = [{"text": f"w{i}", "start": i, "end": i + 0.5, "prob": 0.9} for i in range(10)]
            Path(argv[argv.index("-o") + 1]).write_text(json.dumps({"words": words}))
        elif cmd == "align":
            p = Path(argv[1])
            d = json.loads(p.read_text())
            for w in d["words"]:
                w["aligned"] = True
            p.write_text(json.dumps(d))
        elif cmd == "roles":
            p = Path(argv[1])
            d = json.loads(p.read_text())
            d["roles"] = {"mode": "x"}
            p.write_text(json.dumps(d))
        elif cmd == "detect":
            rows = [{"index": i, "text": "so", "start": i, "end": i + 0.2,
                     "needs_review": True, "keep": False, "context": "[so]"} for i in range(3)]
            Path(argv[argv.index("-o") + 1]).write_text(json.dumps({"fillers": rows}))
        return 0, f"{cmd} ok"


class FakeAsk:
    def __init__(self, answers):
        self.answers, self.jobs = answers, []

    def __call__(self, job, report_dir, claude, validate, timeout=900):
        self.jobs.append(job)
        a = self.answers.get(job)
        if a is not None:
            assert validate(a) is None, validate(a)
        return a


def _interview(root, name="Interview", two=False):
    d = root / name
    d.mkdir(parents=True)
    shutil.copy(FIXTURE, d / f"{name}.fcpxml")
    if two:
        _wav(d / f"{name} - All Host.wav")
        _wav(d / f"{name} - All Guest.wav")
    else:
        _wav(d / f"{name}.wav")
    return d


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "Filler cutter"
    root.mkdir()
    store = Store(root, tmp_path / "To delete")
    built = []

    def build(interview, host_as, guest_as):
        built.append((Path(interview).name, host_as, guest_as))
        (Path(interview) / "review").mkdir(exist_ok=True)
        return Path(interview) / "review" / "rows.json"
    return root, store, build, built


def _run(store, build, job, tool, ask, claude="/fake/claude"):
    r = P.Runner(store, tool=tool, claude_path=claude, ask=ask, build=build)
    assert r.start(job) is None
    r.wait(10)
    return r


def test_mixed_claude_on_argv(env):
    root, store, build, built = env
    d = _interview(root)
    tool = FakeTool()
    ask = FakeAsk({"turns": {"turns": [{"from": 0, "who": "Host"}, {"from": 4, "who": "Guest"}]},
                   "wordcheck": {"cut": [1], "keep": [2]},
                   "falsestarts": {"picks": [{"from": 1, "to": 2, "restart": 3, "why": "x"}]}})
    r = _run(store, build, P.Job(d, "mixed", "Sam Host", "Sam Guest", True), tool, ask)
    rep, wav = d / "report", d / "Interview.wav"
    assert tool.calls == [
        ["transcribe", str(wav), "-o", str(rep / "words.json"), "--language", "en"],
        ["align", str(rep / "words.json")],
        ["roles", str(rep / "words.json"), "--turns", str(rep / "turns.json")],
        ["detect", str(rep / "words.json"), "--fcpxml", str(d / "Interview.fcpxml"),
         "-o", str(rep / "fillers.json"), "--csv", str(rep / "fillers.csv")],
        ["held", str(rep / "fillers.json")],
        ["foreign", str(rep / "fillers.json")],
        ["false-starts", str(rep / "fillers.json"), str(rep / "picks.json")],
    ]
    assert ask.jobs == ["turns", "wordcheck", "falsestarts"]
    assert json.loads((rep / "turns.json").read_text())["turns"][1] == {"from": 4, "who": "Guest"}
    rows = json.loads((rep / "fillers.json").read_text())["fillers"]
    assert rows[0]["needs_review"] is False and rows[0]["keep"] is False   # cut
    assert rows[1]["keep"] is True                                          # keep
    assert rows[2]["needs_review"] is True and rows[2]["keep"] is False     # not listed: unchanged
    assert built == [("Interview", "Sam Host", "Sam Guest")]
    s = store.slot("Interview")
    assert s.status == "REVIEW" and s.step == 7
    assert s.people == "Sam Host + Sam Guest"
    assert not r.busy


def test_mixed_claude_off_everyone_guest(env):
    root, store, build, built = env
    d = _interview(root)
    tool, ask = FakeTool(), FakeAsk({})
    _run(store, build, P.Job(d, "mixed", "Sam Host", "Sam Guest", False), tool, ask)
    rep = d / "report"
    off = rep / "turns (Claude off).json"
    assert json.loads(off.read_text()) == {"turns": [{"from": 0, "who": "Guest"}]}
    assert ["roles", str(rep / "words.json"), "--turns", str(off)] in tool.calls
    assert not any(c[0] == "false-starts" for c in tool.calls)
    assert ask.jobs == []
    assert "CLAUDE OFF" in store.slot("Interview").message


def test_two_mics_mix_first(env):
    root, store, build, built = env
    d = _interview(root, two=True)
    tool, ask = FakeTool(), FakeAsk({"wordcheck": {"cut": [], "keep": []}, "falsestarts": {"picks": []}})
    _run(store, build, P.Job(d, "two", "Sam Host", "Guest 3", True), tool, ask)
    rep, mixed = d / "report", d / "Interview (mixed).wav"
    assert tool.calls[0] == ["mix", str(d / "Interview - All Host.wav"), str(d / "Interview - All Guest.wav"),
                             "-o", str(mixed)]
    assert tool.calls[1][:2] == ["transcribe", str(mixed)]
    assert ["roles", str(rep / "words.json"), "--host", str(d / "Interview - All Host.wav"),
            "--guest", str(d / "Interview - All Guest.wav")] in tool.calls
    assert "turns" not in ask.jobs


def test_one_speaker_skips_roles(env):
    root, store, build, built = env
    d = _interview(root)
    tool, ask = FakeTool(), FakeAsk({"wordcheck": {"cut": []}, "falsestarts": {"picks": []}})
    _run(store, build, P.Job(d, "mixed", "Sam", None, True), tool, ask)
    assert not any(c[0] == "roles" for c in tool.calls)
    assert "turns" not in ask.jobs
    assert built == [("Interview", "Sam", None)]
    assert store.slot("Interview").people == "Sam"


def test_second_start_while_busy_is_refused(env):
    root, store, build, built = env
    a, b = _interview(root, "A"), _interview(root, "B")
    gate = threading.Event()
    tool = FakeTool(gate=gate)
    r = P.Runner(store, tool=tool, claude_path=None, ask=FakeAsk({}), build=build)
    assert r.start(P.Job(a, "mixed", "Host", "Guest", False)) is None
    assert r.busy
    assert r.start(P.Job(b, "mixed", "Host", "Guest", False)) == "One interview at a time: wait for the one running to finish."
    assert r.start(P.Job(a, "mixed", "Host", "Guest", False)) is not None
    gate.set()
    r.wait(10)
    assert store.slot("B") is None
    assert {c[1] for c in tool.calls if c[0] == "transcribe"} == {str(a / "A.wav")}


def test_failing_step_sets_error_and_stops(env):
    root, store, build, built = env
    d = _interview(root)
    tool = FakeTool(fail_on="align")
    _run(store, build, P.Job(d, "mixed", "Host", "Guest", False), tool, FakeAsk({}))
    s = store.slot("Interview")
    assert s.status == "ERROR" and s.step == 3
    assert "it broke" in s.problem
    assert Path(s.log).exists() and "align" in Path(s.log).read_text()
    assert [c[0] for c in tool.calls] == ["transcribe", "align"]
    assert built == []


def test_folder_problem_waits(env):
    root, store, build, built = env
    d = _interview(root)
    tool = FakeTool()
    _run(store, build, P.Job(d, "two", "Host", "Guest", False), tool, FakeAsk({}))
    s = store.slot("Interview")
    assert s.status == "WAIT" and "only one WAV" in s.problem
    assert tool.calls == []


def test_restart_marks_running_slot_error_and_resume_skips_done_steps(env):
    root, store, build, built = env
    d = _interview(root)
    tool = FakeTool(fail_on="detect")
    _run(store, build, P.Job(d, "mixed", "Host", "Guest", False), tool, FakeAsk({}))
    store.update("Interview", status="5/7")  # as if the Mac restarted mid-job
    tool2 = FakeTool()
    r = P.Runner(Store(root, store.to_delete), tool=tool2, claude_path=None, ask=FakeAsk({}), build=build)
    s = r.store.slot("Interview")
    assert s.status == "ERROR" and "Try again" in s.problem
    assert r.resume("Interview") is None
    r.wait(10)
    assert [c[0] for c in tool2.calls] == ["detect", "held", "foreign"]
    assert r.store.slot("Interview").status == "REVIEW"


def test_folder_with_spaces_is_one_argv_item(env):
    root, store, build, built = env
    d = _interview(root, "Test ")
    tool = FakeTool()
    _run(store, build, P.Job(d, "mixed", "Host", "Guest", False), tool, FakeAsk({}))
    assert tool.calls[0][1] == str(d / "Test .wav")


def test_claude_no_answer_carries_on(env):
    root, store, build, built = env
    d = _interview(root)
    tool = FakeTool()
    ask = FakeAsk({"turns": {"turns": [{"from": 0, "who": "Host"}]}, "falsestarts": {"picks": []}})
    _run(store, build, P.Job(d, "mixed", "Host", "Guest", True), tool, ask)
    s = store.slot("Interview")
    assert s.status == "REVIEW"
    assert "Claude didn't answer: word check skipped" in s.message
    rows = json.loads((d / "report" / "fillers.json").read_text())["fillers"]
    assert all(f["needs_review"] for f in rows)  # nothing decided, so nothing cut


def test_claude_no_turns_means_everyone_guest(env):
    root, store, build, built = env
    d = _interview(root)
    tool = FakeTool()
    _run(store, build, P.Job(d, "mixed", "Host", "Guest", True), tool,
         FakeAsk({"wordcheck": {"cut": []}, "falsestarts": {"picks": []}}))
    rep = d / "report"
    assert ["roles", str(rep / "words.json"), "--turns", str(rep / "turns (Claude off).json")] in tool.calls
    assert "Claude didn't answer: everyone is Guest" in store.slot("Interview").message


def test_run_tool_passes_argv_as_list(tmp_path):
    log = tmp_path / "step.log"
    code, out = P.run_tool(["speaker"], log, py=P.PY)
    assert code == 0
    assert "Sam" in log.read_text() or out  # lists the saved speakers


def test_try_again_redoes_transcript_after_a_new_wav(env):
    # review finding 1: Wayne re-exports after an ERROR, then presses Try again
    root, store, build, built = env
    d = _interview(root)
    _run(store, build, P.Job(d, "mixed", "Host", "Guest", False), FakeTool(fail_on="detect"), FakeAsk({}))
    _wav(d / "Interview.wav", seconds=30.2)  # a new export (new size and time)
    tool = FakeTool()
    r = P.Runner(store, tool=tool, claude_path=None, ask=FakeAsk({}), build=build)
    assert r.resume("Interview") is None
    r.wait(10)
    assert [c[0] for c in tool.calls][:2] == ["transcribe", "align"]


def test_try_again_redoes_fillers_after_a_new_project(env):
    root, store, build, built = env
    d = _interview(root)
    answers = {"turns": {"turns": [{"from": 0, "who": "Host"}]}, "wordcheck": {"cut": []},
               "falsestarts": {"picks": []}}
    _run(store, build, P.Job(d, "mixed", "Host", "Guest", True), FakeTool(fail_on="false-starts"), FakeAsk(answers))
    p = d / "Interview.fcpxml"
    p.write_text(p.read_text() + "\n")  # a new export of the project
    tool = FakeTool()
    r = P.Runner(store, tool=tool, claude_path="/fake", ask=FakeAsk(answers), build=build)
    r.resume("Interview", claude_on=True)
    r.wait(10)
    assert [c[0] for c in tool.calls] == ["detect", "held", "foreign", "false-starts"]


def test_switching_to_one_speaker_clears_the_labels(env):
    root, store, build, built = env
    d = _interview(root)
    _run(store, build, P.Job(d, "mixed", "Host", "Guest", False), FakeTool(), FakeAsk({}))
    words = json.loads((d / "report" / "words.json").read_text())
    words["words"][0]["who"] = "Host"
    (d / "report" / "words.json").write_text(json.dumps(words))
    _run(store, build, P.Job(d, "mixed", "Sam", None, False), FakeTool(), FakeAsk({}))
    words = json.loads((d / "report" / "words.json").read_text())
    assert not any("who" in w for w in words["words"]) and "roles" not in words


def test_claude_notes_survive_try_again(env):
    # review finding 3: "everyone is Guest" must still show after a later step fails and is retried
    root, store, build, built = env
    d = _interview(root)
    _run(store, build, P.Job(d, "mixed", "Host", "Guest", True), FakeTool(fail_on="detect"),
         FakeAsk({"wordcheck": {"cut": []}, "falsestarts": {"picks": []}}))
    assert store.slot("Interview").status == "ERROR"
    r = P.Runner(store, tool=FakeTool(), claude_path="/fake", ask=FakeAsk({"wordcheck": {"cut": []}, "falsestarts": {"picks": []}}), build=build)
    r.resume("Interview")
    r.wait(10)
    assert "Claude didn't answer: everyone is Guest" in store.slot("Interview").message


def test_try_again_uses_the_current_claude_switch(env):
    root, store, build, built = env
    d = _interview(root)
    _run(store, build, P.Job(d, "mixed", "Host", "Guest", True), FakeTool(fail_on="detect"),
         FakeAsk({"turns": {"turns": [{"from": 0, "who": "Host"}]}}))
    ask = FakeAsk({})
    r = P.Runner(store, tool=FakeTool(), claude_path="/fake", ask=ask, build=build)
    r.resume("Interview", claude_on=False)
    r.wait(10)
    assert ask.jobs == []
    assert "CLAUDE OFF" in store.slot("Interview").message
