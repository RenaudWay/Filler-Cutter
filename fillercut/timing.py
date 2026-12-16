"""Exact rational time handling and filler -> cut-range conversion."""
import math
from fractions import Fraction


def to_frac(x):
    """Float seconds (from Whisper/JSON) to an exact Fraction."""
    if isinstance(x, Fraction):
        return x
    return Fraction(x).limit_denominator(1_000_000)


def parse_time(s):
    """FCPXML time ('1001/30000s', '5s', '0s') -> Fraction. None/'' -> 0."""
    if not s:
        return Fraction(0)
    s = s.strip()
    if s.endswith("s"):
        s = s[:-1]
    return Fraction(s)


def format_time(t):
    t = Fraction(t)
    if t.denominator == 1:
        return f"{t.numerator}s"
    return f"{t.numerator}/{t.denominator}s"


def _ceil_frame(t, frame):
    return math.ceil(t / frame) * frame


def _floor_frame(t, frame):
    return math.floor(t / frame) * frame


def cut_ranges(fillers, frame, pre, post, merge_gap, total):
    """Ranges to remove, in project-relative seconds, frame-aligned.

    pre/post: frames of the filler to keep at its start/end (negative widens).
    merge_gap: cuts separated by fewer than this many frames are merged.
    """
    frame = Fraction(frame)
    total = Fraction(total)
    ranges = []
    for f in fillers:
        if f.get("keep"):
            continue
        a = _ceil_frame(to_frac(f["start"]) + f.get("pre", pre) * frame, frame)
        b = _floor_frame(to_frac(f["end"]) - f.get("post", post) * frame, frame)
        a, b = max(a, Fraction(0)), min(b, total)
        # never cut into the neighbouring words
        if f.get("prev_end") is not None:
            a = max(a, _ceil_frame(to_frac(f["prev_end"]), frame))
        if f.get("next_start") is not None:
            b = min(b, _floor_frame(to_frac(f["next_start"]), frame))
        if b - a >= frame:
            ranges.append((a, b))
    ranges.sort()
    merged = []
    for a, b in ranges:
        if merged and a - merged[-1][1] < merge_gap * frame:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    # a sliver shorter than the merge gap left at the start or end of the timeline
    # would show as a flash frame: run the cut to the edge instead
    if merged and merged[0][0] < merge_gap * frame:
        merged[0] = (Fraction(0), merged[0][1])
    if merged and total - merged[-1][1] < merge_gap * frame:
        merged[-1] = (merged[-1][0], total)
    return merged
