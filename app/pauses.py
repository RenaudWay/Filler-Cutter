"""Long pauses (Filler Cutter 1.2, 27 Dec 2026): what the server needs for one interview.

The server (app/server.py) calls these with the interview's folder (the one
App.interview(name) returns). Plain functions, standard library plus
fillercut.pausecut, so they can be tested on their own.

  data(d)            GET  /api/pauses/<name>        the page's data
  find(d)            POST /api/pauses/<name>/find   find the pauses (+ clips)
  save(d, body)      POST /api/pauses/<name>        settings and Trim choices
  cut_args(d)        extra arguments for the cut command: ["--pauses", path]

Files: <interview>/report/pauses.json, clips in <interview>/review/clips/
("pause p<ms>.wav"), served by the existing /files/<name>/review/clips/ route.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

from fillercut.pausecut import core as P

MADE = re.compile(r"\((fillers cut|angles)", re.I)


def pauses_path(d: Path) -> Path:
    return Path(d) / "report" / "pauses.json"


def words_path(d: Path) -> Path:
    return Path(d) / "report" / "words.json"


def audio_for(d: Path) -> list[Path]:
    """The timeline audio the transcript came from: the WAVs in the interview
    folder, the "(trimmed)" copies when there are any. Two files = two mics.
    The last find's files win if they are still there."""
    d = Path(d)
    p = pauses_path(d)
    if p.exists():
        try:
            old = P.load_doc(p).get("audio") or []
            old = [Path(x) for x in ([old] if isinstance(old, str) else old)]
            if old and all(x.is_file() and Path(d).resolve() in x.resolve().parents for x in old):
                return old
        except (ValueError, OSError):
            pass
    wavs = sorted(x for x in d.iterdir() if x.is_file() and x.suffix.lower() in (".wav", ".aif", ".aiff")
                  and not x.name.startswith("."))
    trimmed = [x for x in wavs if "(trimmed)" in x.name.lower()]
    return trimmed or wavs


def project_for(d: Path) -> Path | None:
    """Wayne's own FCPXML export (not one the tool made)."""
    d = Path(d)
    for x in sorted(d.iterdir()):
        if x.suffix.lower() == ".fcpxml" and not MADE.search(x.name) and not x.name.startswith("."):
            return x
        if x.suffix.lower() == ".fcpxmld" and x.is_dir() and not MADE.search(x.name):
            inner = x / "Info.fcpxml"
            if inner.is_file():
                return inner
    return None


def fps_for(d: Path) -> float:
    """Frames per second of the project's sequence; 25 if it can't be read."""
    p = project_for(d)
    if not p:
        return 25.0
    try:
        root = ET.parse(p).getroot()
        formats = {f.get("id"): f for f in root.iter("format")}
        seq = next(root.iter("sequence"), None)
        f = formats.get(seq.get("format")) if seq is not None else None
        fd = f.get("frameDuration") if f is not None else None
        if fd:
            fr = Fraction(fd.rstrip("s"))
            if fr > 0:
                return round(float(1 / fr), 3)
    except (ET.ParseError, OSError, ValueError, ZeroDivisionError):
        pass
    return 25.0


def shift_for(d: Path) -> float:
    """The offset the filler report measured between word times and the audio."""
    f = Path(d) / "report" / "fillers.json"
    try:
        import json
        return float(json.loads(f.read_text()).get("shift") or 0.0)
    except (OSError, ValueError, TypeError):
        return 0.0


def data(d: Path) -> dict:
    d = Path(d)
    p = pauses_path(d)
    out = {"found": False, "presets": P.PRESETS, "ranges": {"over": P.OVER_RANGE, "keep_s": P.KEEP_SECONDS_MAX},
           "words": words_path(d).exists(), "audio": [x.name for x in audio_for(d)]}
    if not p.exists():
        out["settings"] = P.settings_from(None, fps=fps_for(d))
        return out
    doc = P.load_doc(p)
    s = P.settings_from(doc.get("settings"))
    out.update({"found": True, "settings": s, "choices": doc.get("choices", {}),
                "candidates": doc.get("candidates", []), "skipped": len(doc.get("skipped", [])),
                "summary": summary(doc)})
    return out


def summary(doc: dict) -> dict:
    rows = P.listed(doc)
    on = (doc.get("settings") or {}).get("on") is True  # the Trim long pauses switch, off until it's turned on
    trim = [r for r in rows if on and r["choice"] != "keep"]
    return {"listed": len(rows), "trimmed": len(trim), "kept": len(rows) - len(trim),
            "saves": round(sum(r["len"] - r["result"] for r in trim), 2)}


def find(d: Path, audio=None) -> dict:
    """Find every gap of a second or more. Keeps earlier settings and choices.
    audio: the WAV(s) the interview was run with (both mics, or the mixed mic);
    None: the WAVs in its folder (audio_for)."""
    from fillercut.pausecut.find import find_pauses
    d = Path(d)
    if not words_path(d).exists():
        raise ValueError("The transcript isn't ready yet. Run the interview first (Home).")
    audio = [Path(x) for x in audio] if audio else audio_for(d)
    if not audio:
        raise ValueError("No timeline audio (WAV) in this interview's folder.")
    try:
        find_pauses(words_path(d), audio, pauses_path(d), Path(d) / "review" / "clips",
                    {"fps": fps_for(d)}, shift=shift_for(d))
    except P.PauseError as e:
        raise ValueError(str(e))
    return data(d)


def save(d: Path, body: dict) -> dict:
    """body: {"settings": {preset, over, keep_frames, between, on}, "choices": {id: "keep"}}"""
    d = Path(d)
    p = pauses_path(d)
    if not p.exists():
        raise ValueError("Find the pauses first.")
    if not isinstance(body, dict):
        raise ValueError("expected an object")
    doc = P.load_doc(p)
    s_in = body.get("settings") or {}
    if not isinstance(s_in, dict):
        raise ValueError("settings must be an object")
    try:
        base = P.settings_from(doc.get("settings"))
        preset = s_in.get("preset")
        s = P.settings_from(base, preset=preset if preset in P.PRESETS else None)
        if preset not in P.PRESETS:
            s = P.settings_from(s, over=_num(s_in, "over", float), keep_frames=_num(s_in, "keep_frames", int),
                                between=_bool(s_in, "between"), on=_bool(s_in, "on"))
        else:
            s = P.settings_from(s, between=_bool(s_in, "between"), on=_bool(s_in, "on"))
    except P.PauseError as e:
        raise ValueError(str(e))
    ch_in = body.get("choices")
    if ch_in is not None:
        if not isinstance(ch_in, dict):
            raise ValueError("choices must be an object")
        ids = {c["id"] for c in doc.get("candidates", [])}
        doc["choices"] = {k: "keep" for k, v in ch_in.items() if k in ids and v == "keep"}
    doc["settings"] = s
    P.save_doc(doc, p)
    return {"ok": True, "settings": s, "choices": doc["choices"], "summary": summary(doc)}


def _num(s, k, kind):
    if s.get(k) is None:
        return None
    try:
        v = kind(s[k])
    except (TypeError, ValueError):
        raise ValueError(f"{k} must be a number")
    return v


def _bool(s, k):
    v = s.get(k)
    return None if v is None else bool(v)


def cut_args(d: Path) -> list[str]:
    """["--pauses", "<interview>/report/pauses.json"] when Trim long pauses is
    switched on and any pause is set to be trimmed, else []. Export adds these
    to its cut command."""
    p = pauses_path(d)
    if not p.exists():
        return []
    try:
        doc = P.load_doc(p)
    except (ValueError, OSError):
        return []
    return ["--pauses", str(p)] if summary(doc)["trimmed"] else []
