"""Possible missed fillers: sound between two words with no word attached.

Whisper often leaves hesitations ("um", "uh") out of its transcript, so they
never reach the word list. Here we look at the timeline audio in the gaps
between transcribed words. A stretch of sound well above the noise floor
becomes a "possible missed filler" row for Wayne to check by ear. These rows
are never cut unless someone marks them as reviewed.
"""
import math

HOP = 0.010        # 10 ms analysis frames
MIN_GAP = 0.25     # only look in gaps at least this long
MIN_SOUND = 0.15   # report sound runs at least this long
EDGE = 0.03        # ignore the first/last 30 ms of a gap (word tails)
LABEL = "(sound, no word)"


def frame_db(samples, rate, hop=HOP):
    """Per-frame loudness in dB, one value per `hop` seconds."""
    n = int(rate * hop)
    try:
        import numpy as np
        x = np.frombuffer(samples.tobytes(), dtype=np.int16).astype(np.float64) / 32768
        x = x[: len(x) // n * n].reshape(-1, n)
        return list(10 * np.log10((x ** 2).mean(1) + 1e-10))
    except ImportError:
        out = []
        for i in range(0, len(samples) - n + 1, n):
            e = sum((v / 32768) ** 2 for v in samples[i:i + n]) / n
            out.append(10 * math.log10(e + 1e-10))
        return out


def _percentile(vals, q):
    v = sorted(vals)
    return v[min(len(v) - 1, int(q / 100 * len(v)))] if v else 0.0


def threshold(db):
    """Halfway between the noise floor (10th pct) and typical speech (60th pct)."""
    floor, speech = _percentile(db, 10), _percentile(db, 60)
    return floor + 0.5 * (speech - floor)


def find_gaps(words, samples, rate, min_gap=MIN_GAP, min_sound=MIN_SOUND, hop=HOP, shift=0.0):
    """Return possible-miss entries (same shape as detect's) for each gap
    between words holding at least `min_sound` of continuous sound.
    `shift`: how late Whisper's word starts run in this file."""
    db = frame_db(samples, rate, hop)
    thr = threshold(db)
    need = int(round(min_sound / hop))
    out = []
    for i, (a, b) in enumerate(zip(words, words[1:])):
        # Whisper's word starts run late (by `shift`); its word ends don't, so
        # only the next word's start is corrected
        g0, g1 = float(a["end"]), float(b["start"]) - shift
        if g1 - g0 < min_gap:
            continue
        lo, hi = int((g0 + EDGE) / hop), int((g1 - EDGE) / hop)
        best, run_start, run = (0, 0), 0, 0
        for k in range(lo, min(hi, len(db))):
            if db[k] > thr:
                if run == 0:
                    run_start = k
                run += 1
                if run > best[0]:
                    best = (run, run_start)
            else:
                run = 0
        if best[0] >= need:
            s = best[1] * hop
            e = s + best[0] * hop
            before = " ".join(w["text"] for w in words[max(0, i - 4):i + 1])
            after = " ".join(w["text"] for w in words[i + 1:i + 6])
            out.append({
                "text": LABEL,
                "start": round(s, 3),
                "end": round(e, 3),
                "needs_review": True,
                "keep": False,
                "possible_miss": True,
                "context": f"{before} [ … ] {after}",
                "prev_end": g0,
                "next_start": g1,
            })
    return out


def drop_known(misses, sounds):
    """Drop possible misses that are really a transcribed filler's own sound
    (Whisper put the word late, leaving its sound in the gap before it)."""
    keep = []
    for m in misses:
        a, b = m["start"], m["end"]
        if any(min(b, y) - max(a, x) >= 0.5 * (b - a) for x, y in sounds):
            continue
        keep.append(m)
    return keep


def merge(fillers, misses):
    """Fillers plus possible misses, in time order, re-indexed."""
    allf = sorted(fillers + misses, key=lambda f: float(f["start"]))
    for i, f in enumerate(allf):
        f["index"] = i
    return allf
