"""Find the pauses for one interview and write pauses.json (and clips)."""
from __future__ import annotations

import json
from pathlib import Path

from . import core as P


def find_pauses(words_path, audio=None, output=None, clips=None, settings=None, shift=0.0) -> dict:
    """Read words.json (+ the timeline audio, one file per mic), find every gap
    of a second or more, keep Wayne's earlier choices and settings, write
    pauses.json and the review clips. Returns the saved document.
    shift: the report's offset between word times and the audio (fillers.json
    "shift"; audio time = word time - shift), so pauses are in timeline time."""
    words = json.loads(Path(words_path).read_text())
    words = words["words"] if isinstance(words, dict) else words
    shift = float(shift or 0.0)
    if shift:
        words = [dict(w, start=float(w["start"]) - shift, end=float(w["end"]) - shift) for w in words]
    if isinstance(audio, (str, Path)):
        audio = [audio]
    audio = [str(a) for a in (audio or [])]
    env = None
    if audio:
        from .audio import envelope_db
        env = envelope_db(audio)
    cands, skipped = P.find_candidates(words, env)
    out = Path(output)
    old = json.loads(out.read_text()) if out.exists() else {}
    base = P.settings_from(old.get("settings"))
    s = P.settings_from(base, **(settings or {}))
    ids = {c["id"] for c in cands}
    choices = {k: v for k, v in old.get("choices", {}).items() if k in ids}
    doc = {"version": 1, "words": str(words_path), "audio": audio or None, "shift": shift,
           "settings": s, "choices": choices, "candidates": cands, "skipped": skipped}
    if clips:
        if not audio:
            raise P.PauseError("Review clips need the audio file.")
        from .audio import write_clips
        made = write_clips(cands, audio, clips)
        for c in cands:
            c.update({"clip": made[c["id"]]["file"], "clip_start": made[c["id"]]["clip_start"]})
    P.save_doc(doc, out)
    return doc
