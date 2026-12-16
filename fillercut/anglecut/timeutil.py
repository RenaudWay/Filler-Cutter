"""Exact FCPXML time values (rational seconds)."""
from __future__ import annotations

from fractions import Fraction


def parse_time(s: str | None, default: Fraction = Fraction(0)) -> Fraction:
    """Parse "1001/30000s", "5s", "0s" into a Fraction of seconds."""
    if s is None or s == "":
        return default
    s = s.strip()
    if s.endswith("s"):
        s = s[:-1]
    if "/" in s:
        n, d = s.split("/", 1)
        return Fraction(int(n), int(d))
    return Fraction(s)


def format_time(t: Fraction) -> str:
    t = Fraction(t)
    if t.denominator == 1:
        return f"{t.numerator}s"
    return f"{t.numerator}/{t.denominator}s"


def timecode(seconds: Fraction | float, fps: Fraction) -> str:
    """HH:MM:SS:FF for display (fps rounded for NTSC rates)."""
    nominal = round(float(fps))
    total_frames = int(round(float(seconds) * float(fps)))
    ff = total_frames % nominal
    s = total_frames // nominal
    return f"{s // 3600:02d}:{(s // 60) % 60:02d}:{s % 60:02d}:{ff:02d}"
