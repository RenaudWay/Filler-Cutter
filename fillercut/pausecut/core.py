"""Find long pauses and work out how much of each to trim.

Times are seconds on the timeline, the same as report/words.json (0 = project
start). A pause is the gap between one word's end and the next word's start.

The rule, kept identical in app/web/pauses-core.js:

* A gap is a candidate when it is at least MIN_LISTED long and holds little
  sound (no more than ``max_sound`` of it, ignoring EDGE seconds next to each
  word). Gaps full of sound are speech the transcript missed, so they are left
  alone.
* Inside the gap, the longest silent stretch (from the audio) is where the cut
  goes. Sound outside it (a breath, a trailing word ending) is always kept.
* A listed pause is shortened so the whole gap becomes ``keep`` seconds: half
  of the kept silence stays after the last word and half before the next one.
  The cut never comes closer than MARGIN to sound, so if the breath and word
  tails already take up more than ``keep``, the result is a little longer.
* A pause is listed when the gap is longer than ``over`` and the trim would
  remove at least two frames. Pauses where the speaker changes are listed only
  when ``between`` is on.
"""
from __future__ import annotations

import json
import math
from fractions import Fraction
from pathlib import Path

MIN_LISTED = 1.0      # s, the lowest "long pause means over" value
EDGE = 0.15           # s next to each word ignored when measuring sound in a gap
MARGIN = 0.08         # s of silence always kept next to any sound
MIN_CUT_FRAMES = 2    # a trim shorter than this is not worth a cut
CONTEXT_WORDS = 7

PRESETS = {
    "natural": {"over": 2.0, "keep": 1.0},
    "tighter": {"over": 1.2, "keep": 0.5},
}

DEFAULTS = {
    "preset": "natural",
    "over": 2.0,          # s: only gaps longer than this are listed
    "keep_frames": 25,    # frames kept of each listed pause (1 s at 25 fps)
    "fps": 25.0,
    "between": True,      # list pauses where the speaker changes
    "on": False,          # the app's "Trim long pauses" switch: Export trims only when it is on
    "max_sound": 0.35,    # share of a gap that may be sound
}

OVER_RANGE = (1.0, 8.0)
KEEP_SECONDS_MAX = 5.0


class PauseError(Exception):
    """A problem to show Wayne in plain words."""


# ---------------------------------------------------------------- settings

def frames(seconds: float, fps: float) -> int:
    """Seconds to whole frames, a half frame rounding down (0.5 s at 25 fps =
    12 frames). pauses-core.js does the same, so the page and the cut agree."""
    return int(math.floor(seconds * fps + 0.5 - 1e-9))


def settings_from(base: dict | None = None, *, preset: str | None = None,
                  over: float | None = None, keep_frames: int | None = None,
                  keep_seconds: float | None = None, fps: float | None = None,
                  between: bool | None = None, on: bool | None = None) -> dict:
    """Merge settings. A preset sets over and keep; any explicit value after it
    switches the preset to "custom"."""
    s = dict(DEFAULTS)
    if base:
        s.update({k: v for k, v in base.items() if k in DEFAULTS})
    if fps is not None:
        s["fps"] = float(fps)
    if preset is not None:
        p = preset.lower()
        if p not in PRESETS and p != "custom":
            raise PauseError(f"Unknown preset {preset!r}. Use natural, tighter or custom.")
        s["preset"] = p
        if p in PRESETS:
            s["over"] = PRESETS[p]["over"]
            s["keep_frames"] = frames(PRESETS[p]["keep"], s["fps"])
    custom = False
    if over is not None:
        s["over"] = float(over); custom = True
    if keep_seconds is not None:
        s["keep_frames"] = frames(float(keep_seconds), s["fps"]); custom = True
    if keep_frames is not None:
        s["keep_frames"] = int(keep_frames); custom = True
    if between is not None:
        s["between"] = bool(between)
    if on is not None:
        s["on"] = bool(on)
    if custom:
        s["preset"] = _preset_name(s)
    lo, hi = OVER_RANGE
    s["over"] = round(min(max(s["over"], lo), hi), 2)
    s["keep_frames"] = int(min(max(s["keep_frames"], 0), frames(KEEP_SECONDS_MAX, s["fps"])))
    return s


def _preset_name(s: dict) -> str:
    for name, p in PRESETS.items():
        if abs(s["over"] - p["over"]) < 1e-6 and s["keep_frames"] == frames(p["keep"], s["fps"]):
            return name
    return "custom"


def keep_seconds(s: dict) -> float:
    return s["keep_frames"] / s["fps"]


# ---------------------------------------------------------------- audio

def silence_mask(env_db: list[float], open_db: float = 10.0, ceiling_db: float = -25.0):
    """True for each 10 ms hop that is silent. A hop is sound when it is
    ``open_db`` above the file's noise floor (10th percentile), and the
    threshold is never above ``ceiling_db``."""
    if not env_db:
        return [], None
    vals = sorted(env_db)
    floor = vals[int(0.10 * (len(vals) - 1))]
    thr = min(floor + open_db, ceiling_db)
    return [v < thr for v in env_db], thr


def _hop_range(a: float, b: float, hop: float, n: int) -> tuple[int, int]:
    i0 = max(0, int(math.floor(a / hop + 1e-9)))
    i1 = min(n, int(math.ceil(b / hop - 1e-9)))
    return i0, max(i0, i1)


def gap_audio(pe: float, ns: float, silent: list[bool] | None, hop: float):
    """(sound share of the gap, (s0, s1) longest silent stretch) for one gap."""
    if not silent:
        return None, (pe, ns)
    n = len(silent)
    a0, a1 = _hop_range(pe + EDGE, ns - EDGE, hop, n)
    if a1 > a0:
        sound = sum(1 for i in range(a0, a1) if not silent[i]) / (a1 - a0)
    else:
        sound = 0.0
    i0, i1 = _hop_range(pe, ns, hop, n)
    best, run_start, best_span = 0, None, None
    for i in range(i0, i1 + 1):
        if i < i1 and silent[i]:
            if run_start is None:
                run_start = i
        elif run_start is not None:
            if i - run_start > best:
                best, best_span = i - run_start, (run_start, i)
            run_start = None
    if best_span is None:
        return sound, None
    s0 = max(pe, best_span[0] * hop)
    s1 = min(ns, best_span[1] * hop)
    return sound, (s0, s1)


# ---------------------------------------------------------------- finding

def _context(words, i0, i1):
    return " ".join(str(w.get("text", "")).strip() for w in words[i0:i1]).strip()


def find_candidates(words: list[dict], env_db: list[float] | None = None,
                    hop: float = 0.01, max_sound: float = DEFAULTS["max_sound"]):
    """Every gap of MIN_LISTED or more between words.

    Returns (candidates, skipped). Each candidate holds the gap, its silent
    stretch and context; the settings decide later which are listed and how
    much is trimmed, so the faders can move without finding them again.
    """
    ws = sorted((w for w in words if w.get("start") is not None and w.get("end") is not None),
                key=lambda w: float(w["start"]))
    silent = silence_mask(env_db)[0] if env_db else None
    cands, skipped = [], []
    for i in range(1, len(ws)):
        pe = float(ws[i - 1]["end"])
        ns = float(ws[i]["start"])
        # a word that ends after the next starts (overlap) can hide a gap
        pe = max(pe, max(float(w["end"]) for w in ws[max(0, i - 3):i]))
        if ns - pe < MIN_LISTED:
            continue
        sound, span = gap_audio(pe, ns, silent, hop)
        who_a, who_b = ws[i - 1].get("who"), ws[i].get("who")
        row = {
            "id": f"p{round(pe * 1000)}",
            "start": round(pe, 3),
            "end": round(ns, 3),
            "len": round(ns - pe, 3),
            "who_before": who_a,
            "who_after": who_b,
            "between": bool(who_a and who_b and who_a != who_b),
            "before": _context(ws, max(0, i - CONTEXT_WORDS), i),
            "after": _context(ws, i, i + CONTEXT_WORDS),
            "sound": None if sound is None else round(sound, 3),
            "silent": None if span is None else [round(span[0], 3), round(span[1], 3)],
        }
        if sound is not None and sound > max_sound:
            row["why"] = "sound but no words (speech the transcript missed?)"
            skipped.append(row)
        elif span is None:
            row["why"] = "no silence in the gap"
            skipped.append(row)
        else:
            cands.append(row)
    return cands, skipped


def trim_for(c: dict, keep: float, frame: float):
    """(cut_start, cut_end, result_len) for one candidate, or None if the trim
    would remove less than MIN_CUT_FRAMES. Seconds, not yet frame-aligned."""
    pe, ns = c["start"], c["end"]
    s0, s1 = c["silent"] if c.get("silent") else (pe, ns)
    outside = (s0 - pe) + (ns - s1)
    r = max(keep - outside, 2 * MARGIN)
    a, b = s0 + r / 2, s1 - r / 2
    # frame-aligned inward
    fa = math.ceil(a / frame - 1e-9) * frame
    fb = math.floor(b / frame + 1e-9) * frame
    if fb - fa < MIN_CUT_FRAMES * frame - 1e-9:
        return None
    return round(fa, 6), round(fb, 6), round((ns - pe) - (fb - fa), 3)


def listed(doc: dict, settings: dict | None = None):
    """The pauses shown for these settings, each with its trim and choice."""
    s = settings or doc.get("settings") or DEFAULTS
    keep = keep_seconds(s)
    frame = 1.0 / s["fps"]
    choices = doc.get("choices", {})
    out = []
    for c in doc.get("candidates", []):
        if c["len"] <= s["over"] + 1e-9:
            continue
        if c.get("between") and not s.get("between", True):
            continue
        t = trim_for(c, keep, frame)
        if t is None:
            continue
        row = dict(c)
        row["cut"] = [t[0], t[1]]
        row["result"] = t[2]
        row["choice"] = choices.get(c["id"], "trim")
        out.append(row)
    for n, r in enumerate(out, 1):
        r["n"] = n
    return out


def set_choices(doc: dict, keep_ids=(), trim_ids=()):
    ch = doc.setdefault("choices", {})
    ids = {c["id"] for c in doc.get("candidates", [])}
    for i in list(keep_ids) + list(trim_ids):
        if i not in ids:
            raise PauseError(f"No pause with id {i}.")
    for i in keep_ids:
        ch[i] = "keep"
    for i in trim_ids:
        ch.pop(i, None)
    return doc


# ---------------------------------------------------------------- cutting

def _ceil(t: Fraction, frame: Fraction) -> Fraction:
    return math.ceil(t / frame) * frame


def _floor(t: Fraction, frame: Fraction) -> Fraction:
    return math.floor(t / frame) * frame


def pause_ranges(doc: dict, frame: Fraction, total: Fraction | None = None,
                 settings: dict | None = None) -> list[tuple[Fraction, Fraction]]:
    """Cut ranges (exact Fractions on the project's frame grid) for every
    listed pause Wayne didn't keep whole. ``frame`` is the project's real frame
    duration, so keep_frames always means frames of this project."""
    frame = Fraction(frame)
    s = dict(settings or doc.get("settings") or DEFAULTS)
    s["fps"] = float(1 / frame)
    out = []
    for row in listed(doc, s):
        if row["choice"] == "keep":
            continue
        a = _ceil(Fraction(row["cut"][0]).limit_denominator(1_000_000), frame)
        b = _floor(Fraction(row["cut"][1]).limit_denominator(1_000_000), frame)
        if total is not None:
            a, b = max(a, Fraction(0)), min(b, Fraction(total))
        if b - a >= MIN_CUT_FRAMES * frame:
            out.append((a, b))
    return out


def merge_ranges(ranges, merge_gap: Fraction = Fraction(0)):
    """Sort and join ranges that overlap or sit closer than merge_gap."""
    out: list[list[Fraction]] = []
    for a, b in sorted(ranges):
        if out and a - out[-1][1] < merge_gap:
            out[-1][1] = max(out[-1][1], b)
        elif out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def add_pause_cuts(cuts, pauses_path, frame, total, merge_gap_frames: int = 2):
    """Join the filler cuts with the pause trims from pauses.json. This is the
    one call cmd_cut needs for --pauses."""
    doc = load_doc(pauses_path)
    frame = Fraction(frame)
    extra = pause_ranges(doc, frame, total)
    return merge_ranges(list(cuts) + extra, merge_gap_frames * frame)


# ---------------------------------------------------------------- files

def load_doc(path) -> dict:
    p = Path(path)
    if not p.exists():
        raise PauseError(f"{p.name} isn't there yet. Run the pause finder first.")
    return json.loads(p.read_text())


def save_doc(doc: dict, path) -> None:
    p = Path(path)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, indent=1))
    tmp.replace(p)
