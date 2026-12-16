"""Find filler words in a word-level transcript."""
import csv
import json
import math
import re
from fractions import Fraction
from pathlib import Path

DEFAULT_FILLERS = ["um", "uh", "er", "ah", "hmm", "mm", "eh", "ehm", "erm", "uhm"]
DEFAULT_AMBIGUOUS = ["like", "you know", "basically", "so", "i mean",
                     "actually", "literally", "right"]

CONTEXT_WORDS = 5


def norm(text):
    """Lowercase, strip punctuation, collapse repeated letters ("Umm," -> "um")."""
    return re.sub(r"(.)\1+", r"\1", re.sub(r"[^\w']", "", text.lower()))


def _phrases(items):
    return [tuple(norm(t) for t in p.split()) for p in items if p.strip()]


def detect(words, fillers, ambiguous):
    """Return fillers found in `words`, longest phrase first at each position.
    Entries: text, start, end, needs_review, keep, index, context."""
    sure = _phrases(fillers)
    unsure = set(_phrases(ambiguous)) - set(sure)
    candidates = sorted(set(sure) | unsure, key=len, reverse=True)
    toks = [norm(w["text"]) for w in words]

    out, i = [], 0
    while i < len(words):
        hit = None
        for ph in candidates:
            n = len(ph)
            if tuple(toks[i:i + n]) == ph:
                hit = ph
                break
        if hit is None or not toks[i]:
            i += 1
            continue
        n = len(hit)
        seg = words[i:i + n]
        before = " ".join(w["text"] for w in words[max(0, i - CONTEXT_WORDS):i])
        after = " ".join(w["text"] for w in words[i + n:i + n + CONTEXT_WORDS])
        out.append({
            "index": len(out),
            "text": " ".join(w["text"] for w in seg),
            "start": seg[0]["start"],
            "end": seg[-1]["end"],
            "needs_review": hit in unsure,
            "keep": False,
            "context": f"{before} [{' '.join(w['text'] for w in seg)}] {after}".strip(),
            # neighbouring words: refinement and padding never cross these
            "prev_end": words[i - 1]["end"] if i > 0 else None,
            "next_start": words[i + n]["start"] if i + n < len(words) else None,
        })
        i += n
    return out


def timecode(seconds, fps, tc_start=0, drop_frame=False):
    """Timeline timecode as FCP displays it: HH:MM:SS:FF (or ;FF for drop-frame).
    `seconds` is project-relative; tc_start is the sequence's start timecode."""
    fps = Fraction(fps)
    t = Fraction(seconds).limit_denominator(1_000_000) + Fraction(tc_start)
    n = math.floor(t * fps + Fraction(1, 1000))  # tolerate float error at boundaries
    base = round(fps)
    sep = ":"
    if drop_frame and base in (30, 60):
        drop = 2 if base == 30 else 4
        per_10 = base * 600 - drop * 9
        per_1 = base * 60 - drop
        d, m = divmod(n, per_10)
        n += drop * 9 * d + (drop * ((m - drop) // per_1) if m > drop else 0)
        sep = ";"
    ff, s = n % base, n // base
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}{sep}{ff:02d}"


def write_report(fillers, csv_path, json_path, fps, tc_start=0, drop_frame=False, media=None,
                 extra=None):
    cols = ["index", "timecode_start", "timecode_end", "text",
            "needs_review", "keep", "context"]
    with open(csv_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for f in fillers:
            w.writerow({
                "index": f["index"],
                "timecode_start": timecode(f["start"], fps, tc_start, drop_frame),
                "timecode_end": timecode(f["end"], fps, tc_start, drop_frame),
                "text": f["text"],
                "needs_review": f["needs_review"],
                "keep": f["keep"],
                "context": f.get("context", ""),
            })
    data = {"fillers": fillers}
    if media:
        data["media"] = str(media)
    data.update(extra or {})
    Path(json_path).write_text(json.dumps(data, indent=1))


def load_fillers(path):
    return json.loads(Path(path).read_text())["fillers"]


def load_extra(path, key, default=None):
    return json.loads(Path(path).read_text()).get(key, default)


def load_media(path):
    """Timeline audio path recorded by transcribe -> detect, if any."""
    return json.loads(Path(path).read_text()).get("media")
