"""The self-contained Mac app points the code at its own copies with environment
settings; with none set, everything is as before (the Dock app on this Mac)."""
import importlib
import sys


def _fresh(name, monkeypatch, **env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    sys.modules.pop(name, None)
    return importlib.import_module(name)


def test_whisper_model_from_the_app(monkeypatch):
    from fillercut import transcribe as T
    monkeypatch.delenv("FILLERCUT_WHISPER", raising=False)
    assert T.whisper_model("large-v3") == "large-v3"
    monkeypatch.setenv("FILLERCUT_WHISPER", "/App/models/whisper")
    assert T.whisper_model("large-v3") == "/App/models/whisper"
    assert T.whisper_model("small") == "small"          # an explicit other model is kept


def test_python_and_settings_folder_from_the_app(monkeypatch, tmp_path):
    P = _fresh("app.pipeline", monkeypatch, FILLERCUT_PY="/App/python/bin/python3")
    assert P.PY == "/App/python/bin/python3"
    S = _fresh("fillercut.speakers", monkeypatch, FILLERCUT_DATA=str(tmp_path))
    assert S.FILE == tmp_path / "speakers.json"
    monkeypatch.delenv("FILLERCUT_PY"); monkeypatch.delenv("FILLERCUT_DATA")
    P = _fresh("app.pipeline", monkeypatch); S = _fresh("fillercut.speakers", monkeypatch)
    assert P.PY.endswith(".venvs/fillercut/bin/python")
    assert S.FILE.name == "speakers.json" and S.FILE.parent == P.SKILL_DIR
