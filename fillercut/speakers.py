"""Per-speaker clear-break settings, kept in speakers.json in the skill folder."""
import json
import os
from pathlib import Path

# the Mac app keeps it in a writable settings folder (FILLERCUT_DATA), not inside the app
FILE = (Path(os.environ["FILLERCUT_DATA"]) if os.environ.get("FILLERCUT_DATA")
        else Path(__file__).resolve().parent.parent) / "speakers.json"
DEFAULT_MIN_CLEAR = 2  # frames of quiet needed both sides of a filler to cut it
DEFAULT_LIKELY_UMS = True  # also cut isolated short sounds Whisper didn't hear as words


def load(path=None):
    try:
        return json.loads(Path(path or FILE).read_text())
    except (OSError, ValueError):
        return {}


def min_clear(name, path=None):
    """Saved setting for `name` (case ignored), else the default."""
    if not name:
        return DEFAULT_MIN_CLEAR
    for k, v in load(path).items():
        if k.lower() == name.lower():
            return float(v["min_clear"])
    return DEFAULT_MIN_CLEAR


def likely_ums(name, path=None):
    """Saved likely-um switch for `name`, else the default (on)."""
    for k, v in load(path).items():
        if name and k.lower() == name.lower():
            return bool(v.get("likely_ums", DEFAULT_LIKELY_UMS))
    return DEFAULT_LIKELY_UMS


def save(name, frames, note="", path=None, likely_ums=None):
    data = load(path)
    old = {}
    for k in list(data):
        if k.lower() == name.lower():
            old = data.pop(k)
    data[name] = {"min_clear": float(frames)}
    lk = likely_ums if likely_ums is not None else old.get("likely_ums")
    if lk is not None:
        data[name]["likely_ums"] = bool(lk)
    note = note or old.get("note", "")
    if note:
        data[name]["note"] = note
    Path(path or FILE).write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    return data[name]
