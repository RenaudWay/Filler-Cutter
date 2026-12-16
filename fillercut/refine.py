"""Boundary refinement: move each cut edge to the quietest point near it.

Whisper word times run about 150 ms early (FA-Bench 2026), so a fixed pad is
not safe. For each edge we look within +/- REACH seconds of Whisper's time for
the lowest-RMS point in the timeline audio, never crossing into the
neighbouring word. Frame snapping happens later, in timing.cut_ranges.
"""
import math
import shutil
import subprocess
from array import array

RATE = 16000
REACH = 0.080   # seconds either side of Whisper's edge
WINDOW = 0.010  # RMS window length
STEP = 0.001    # candidate spacing


def read_pcm(path, rate=RATE):
    """Decode any audio/video to mono 16-bit PCM at `rate` via ffmpeg."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise SystemExit("ffmpeg not found; it's needed to refine cut edges "
                         "(or pass --no-refine).")
    out = subprocess.run(
        [ffmpeg, "-v", "error", "-nostdin", "-i", str(path),
         "-ac", "1", "-ar", str(rate), "-f", "s16le", "-acodec", "pcm_s16le", "-"],
        check=True, capture_output=True).stdout
    samples = array("h")
    samples.frombytes(out[: len(out) // 2 * 2])
    return samples, rate


def _energy(samples, rate, t, half):
    a = max(0, int(round((t - half) * rate)))
    b = min(len(samples), int(round((t + half) * rate)))
    if b <= a:
        return math.inf
    return sum(s * s for s in samples[a:b]) / (b - a)


def quietest(samples, rate, t, lo, hi, window=WINDOW, step=STEP):
    """Lowest-RMS point in [lo, hi]; ties go to the point nearest t."""
    if hi < lo:
        return t
    best, best_e = t, math.inf
    n = int(math.floor((hi - lo) / step + 1e-9))
    for k in range(n + 1):
        c = lo + k * step
        e = _energy(samples, rate, c, window / 2)
        if e < best_e or (e == best_e and abs(c - t) < abs(best - t)):
            best, best_e = c, e
    return best


def refine_fillers(fillers, samples, rate, reach=REACH):
    """Return copies of `fillers` with start/end moved to nearby quiet points.
    Uses prev_end/next_start (from detect) so an edge never enters a neighbour."""
    length = len(samples) / rate
    out = []
    for f in fillers:
        g = dict(f)
        if not f.get("keep"):
            s, e = float(f["start"]), float(f["end"])
            prev_end = f.get("prev_end")
            next_start = f.get("next_start")
            lo = max(s - reach, 0.0, prev_end if prev_end is not None else -math.inf)
            hi = min(s + reach, e)
            ns = quietest(samples, rate, s, lo, hi)
            lo = max(e - reach, ns)
            hi = min(e + reach, length, next_start if next_start is not None else math.inf)
            ne = quietest(samples, rate, e, lo, hi)
            if ne > ns:
                g["whisper_start"], g["whisper_end"] = s, e
                g["start"], g["end"] = round(ns, 4), round(ne, 4)
        out.append(g)
    return out
