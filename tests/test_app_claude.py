import json
import os
import stat
from pathlib import Path

import pytest

from app import claude as C

FAKE = Path(__file__).parent / "fixtures" / "fake_claude.py"


def _binary(base, version, build="abc123"):
    p = base / version / build / "claude.app" / "Contents" / "MacOS" / "claude"
    p.parent.mkdir(parents=True)
    p.write_text("#!/bin/sh\n")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return p


def test_find_claude_picks_newest(tmp_path):
    _binary(tmp_path, "2.1.99")
    _binary(tmp_path, "2.1.300")
    newest = _binary(tmp_path, "2.1.331", "def456")
    assert C.find_claude(tmp_path) == newest


def test_find_claude_none(tmp_path):
    assert C.find_claude(tmp_path, fallbacks=()) is None
    assert C.find_claude(tmp_path / "missing", fallbacks=()) is None


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """Returns set_plan(outputs, **extra) -> calls file; FAKE is the claude path."""
    FAKE.chmod(FAKE.stat().st_mode | stat.S_IEXEC)
    calls = tmp_path / "calls.txt"

    def set_plan(outputs=None, **extra):
        plan = tmp_path / "plan.json"
        plan.write_text(json.dumps({"outputs": outputs or [], "calls": str(calls), **extra}))
        monkeypatch.setenv("FAKE_CLAUDE", str(plan))
        return calls
    return set_plan


def _report(tmp_path, n_words=20, rows=()):
    """A tiny report folder: words.json with n words, fillers.json with ambiguous rows."""
    rep = tmp_path / "Test interview" / "report"
    rep.mkdir(parents=True)
    words = [{"text": f"w{i}", "start": i * 0.5, "end": i * 0.5 + 0.3, "prob": 0.9,
              "who": "Host" if i < 10 else "Guest"} for i in range(n_words)]
    (rep / "words.json").write_text(json.dumps({"words": words}))
    fillers = [{"index": i, "text": "so", "start": 1.0, "end": 1.2, "needs_review": True,
                "keep": False, "context": f"a b [so] c {i}"} for i in rows]
    (rep / "fillers.json").write_text(json.dumps({"fillers": fillers}))
    return rep


def test_ask_valid(tmp_path, fake):
    rep = _report(tmp_path, rows=[0, 1, 2])
    calls = fake([{"file": "wordcheck.json", "content": json.dumps({"cut": [1], "keep": [2, 3]})}])
    got = C.ask("wordcheck", rep, FAKE, lambda d: C.check_wordcheck(d, [1, 2, 3]))
    assert got == {"cut": [1], "keep": [2, 3]}
    assert len(calls.read_text().splitlines()) == 1
    assert "seconds" in (rep / "claude-wordcheck.log").read_text()


def test_ask_retries_once_then_none(tmp_path, fake):
    rep = _report(tmp_path, rows=[0, 1])
    calls = fake([{"file": "wordcheck.json", "content": json.dumps({"cut": [999]})}])
    got = C.ask("wordcheck", rep, FAKE, lambda d: C.check_wordcheck(d, [1, 2]))
    assert got is None
    assert len(calls.read_text().splitlines()) == 2
    assert "out of range" in (rep / "claude-wordcheck.log").read_text()
    # the rejected answer is kept, never deleted
    assert any("before retry" in p.name for p in rep.iterdir())


def test_ask_not_json(tmp_path, fake):
    rep = _report(tmp_path)
    calls = fake([{"file": "picks.json", "content": "here are the picks: none"}])
    assert C.ask("falsestarts", rep, FAKE, lambda d: C.check_picks(d, 20)) is None
    assert len(calls.read_text().splitlines()) == 2
    assert "not JSON" in (rep / "claude-falsestarts.log").read_text()


def test_ask_second_try_good(tmp_path, fake):
    rep = _report(tmp_path)
    good = {"picks": [{"from": 3, "to": 5, "restart": 6, "why": "restarts"}]}
    calls = fake([{"none": True}, {"file": "picks.json", "content": json.dumps(good)}])
    assert C.ask("falsestarts", rep, FAKE, lambda d: C.check_picks(d, 20)) == good
    lines = calls.read_text().splitlines()
    assert len(lines) == 2
    assert "rejected" in json.loads(lines[1])[1]  # the retry prompt says why


def test_ask_argv_is_locked_down(tmp_path, fake):
    rep = _report(tmp_path)
    calls = fake([{"file": "turns.json", "content": json.dumps({"turns": [{"from": 0, "who": "Host"}]})}])
    C.ask("turns", rep, FAKE, lambda d: C.check_turns(d, 20))
    argv = json.loads(calls.read_text().splitlines()[0])
    assert argv[0] == "-p"
    for flag in ("--safe-mode", "--strict-mcp-config", "--no-session-persistence"):
        assert flag in argv
    assert argv[argv.index("--tools") + 1] == "Read,Write"
    assert argv[argv.index("--permission-mode") + 1] == "acceptEdits"
    assert argv[argv.index("--permission-prompts") + 1] == "none"
    # the prompt names the numbered transcript the app prepared, which exists
    assert "claude-transcript.txt" in argv[1]
    assert (rep / "claude-transcript.txt").exists()


def test_check_turns_first_turn_must_start_at_0():
    assert C.check_turns({"turns": [{"from": 0, "who": "Host"}, {"from": 5, "who": "Guest"}]}, 20) is None
    assert "start at word 0" in C.check_turns({"turns": [{"from": 3, "who": "Host"}]}, 20)
    assert "out of range" in C.check_turns({"turns": [{"from": 0, "who": "Host"}, {"from": 20, "who": "Guest"}]}, 20)
    assert C.check_turns({"turns": [{"from": 0, "who": "Someone"}]}, 20) is not None
    assert C.check_turns({"turns": []}, 20) is not None
    assert C.check_turns([1, 2], 20) is not None


def test_check_wordcheck():
    assert C.check_wordcheck({"cut": [1], "keep": []}, [1, 2]) is None
    assert C.check_wordcheck({"cut": [1]}, [1, 2]) is None
    assert "both" in C.check_wordcheck({"cut": [1], "keep": [1]}, [1, 2])
    assert C.check_wordcheck({"cuts": [1]}, [1, 2]) is not None
    assert C.check_wordcheck({"cut": ["1"]}, [1, 2]) is not None


def test_check_picks():
    assert C.check_picks({"picks": []}, 20) is None
    assert C.check_picks({"picks": [{"from": 2, "to": 4, "restart": 5, "why": ""}]}, 20) is None
    assert "out of range" in C.check_picks({"picks": [{"from": 2, "to": 4, "restart": 20}]}, 20)
    assert C.check_picks({"picks": [{"from": 4, "to": 2, "restart": 5}]}, 20) is not None
    assert C.check_picks({"picks": [{"from": 2, "to": 4}]}, 20) is not None


def test_ping(tmp_path, fake):
    fake(result="ready")
    assert C.ping(FAKE) is True
    fake(result="Not logged in · Please run /login", is_error=True)
    assert C.ping(FAKE) == "setup"          # signed out: the page says how to set it up
    fake(result="something else went wrong", is_error=True)
    assert C.ping(FAKE) is False
    assert C.ping(tmp_path / "no such claude") is False


def test_ask_timeout(tmp_path, fake):
    rep = _report(tmp_path)
    fake([{"file": "picks.json", "content": "{}"}], sleep=3)
    assert C.ask("falsestarts", rep, FAKE, lambda d: C.check_picks(d, 20), timeout=1) is None
    assert "timed out" in (rep / "claude-falsestarts.log").read_text()


def test_wordcheck_rows_file_lists_only_ambiguous_rows(tmp_path, fake):
    rep = _report(tmp_path, rows=[0, 4])
    data = json.loads((rep / "fillers.json").read_text())
    data["fillers"].append({"index": 7, "text": "", "possible_miss": True, "needs_review": True,
                            "context": "x"})
    (rep / "fillers.json").write_text(json.dumps(data))
    assert C.wordcheck_rows(data) == [1, 5]
    fake([{"file": "wordcheck.json", "content": json.dumps({"cut": [1], "keep": [5]})}])
    C.ask("wordcheck", rep, FAKE, lambda d: C.check_wordcheck(d, [1, 5]))
    text = (rep / "claude-wordcheck-rows.txt").read_text()
    assert "1:" in text and "5:" in text and "8:" not in text


def test_find_claude_falls_back_to_a_command_line_install(tmp_path):
    cli = tmp_path / "bin" / "claude"; cli.parent.mkdir(); cli.write_text("x")
    assert C.find_claude(tmp_path / "no desktop app", fallbacks=[tmp_path / "nope", cli]) == cli


def test_signed_out_output_is_spotted():
    assert C.signed_out("Invalid API key · Please run /login")
    assert C.signed_out("Not logged in · Please run /login")
    assert not C.signed_out("timed out after 60 s")
