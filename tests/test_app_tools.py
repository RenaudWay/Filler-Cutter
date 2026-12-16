"""The Dock app starts the app with PATH=/usr/bin:/bin:/usr/sbin:/sbin, where ffmpeg isn't (it's in
/opt/homebrew/bin). Every step must still find ffmpeg and ffprobe."""
import os
import stat

from app import folders as F
from app import pipeline as P
from app.tools import tool_path

DOCK_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"


def test_tool_path_adds_homebrew_once():
    assert tool_path(DOCK_PATH) == DOCK_PATH + ":/opt/homebrew/bin:/usr/local/bin"
    assert tool_path("/opt/homebrew/bin:/usr/bin") == "/opt/homebrew/bin:/usr/bin:/usr/local/bin"


def test_steps_started_from_the_dock_can_find_ffmpeg(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", DOCK_PATH)
    fake_py = tmp_path / "py"
    fake_py.write_text('#!/bin/sh\necho "$PATH"\n')
    fake_py.chmod(fake_py.stat().st_mode | stat.S_IEXEC)
    code, out = P.run_tool(["mix"], tmp_path / "step.log", py=str(fake_py), cwd=tmp_path)
    assert code == 0 and "/opt/homebrew/bin" in out.split(os.pathsep)


def test_folder_checks_look_for_ffmpeg_in_homebrew(monkeypatch):
    monkeypatch.setenv("PATH", DOCK_PATH)
    looked = []
    monkeypatch.setattr(F.shutil, "which", lambda name, path=None: looked.append(path) or None)
    F._which("ffmpeg")
    assert "/opt/homebrew/bin" in looked[0].split(os.pathsep)
