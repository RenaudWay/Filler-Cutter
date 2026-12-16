"""Host and Guest: who is speaking at each word.

Two ways in, depending on how the audio was recorded:
- mixed mic (one WAV): Claude reads the transcript and writes the turns
  (word number where each person starts talking), and `apply_turns` labels
  every word from them;
- separate mics (one WAV each): `mix` makes one timeline WAV to transcribe and
  cut from, and `label_from_mics` labels each word by whichever mic is louder.

Every filler and false start then carries "who", so each person gets their own
clear-break setting and likely-um switch (speakers.json), and markers say who.
"""
import shutil
import subprocess
from pathlib import Path

ROLES = ("Host", "Guest")
SURE_DB = 3.0  # a mic must be this much louder than the other to be sure who spoke


def role(name):
    """'host' -> 'Host'; anything else is an error."""
    for r in ROLES:
        if str(name).strip().lower() == r.lower():
            return r
    raise ValueError(f"unknown speaker '{name}': use Host or Guest")


def apply_turns(words, turns):
    """Label words from turns [{"from": word_number, "who": "Host"|"Guest"}].
    Each turn runs until the next one; words before the first turn take its speaker."""
    if not turns:
        raise ValueError("no turns given")
    ts = sorted(((int(t["from"]), role(t["who"])) for t in turns), key=lambda t: t[0])
    for i, _ in ts:
        if not 0 <= i < len(words):
            raise ValueError(f"turn starts at word {i}, but the transcript has {len(words)} words")
    k = 0
    for n, w in enumerate(words):
        while k + 1 < len(ts) and ts[k + 1][0] <= n:
            k += 1
        w["who"] = ts[k][1]
        w["who_by"] = "transcript"
    return words


def _power(db, hop, a, b):
    """Mean loudness (linear power) of the dB frames covering [a, b]."""
    i, j = max(0, int(a / hop)), max(int(a / hop) + 1, int(b / hop + 0.999))
    seg = db[i:j]
    return sum(10 ** (v / 10) for v in seg) / len(seg) if seg else 0.0


def louder(host_db, guest_db, hop, a, b, sure_db=SURE_DB):
    """(who, sure) for the stretch [a, b] seconds."""
    import math
    h, g = _power(host_db, hop, a, b), _power(guest_db, hop, a, b)
    diff = 10 * math.log10((h + 1e-12) / (g + 1e-12))
    return ("Host" if diff >= 0 else "Guest"), abs(diff) >= sure_db


def label_from_mics(words, host_db, guest_db, hop, shift=0.0):
    """Label each word by the louder mic over its (offset-corrected) time."""
    for w in words:
        a, b = float(w["start"]) - shift, float(w["end"]) - shift
        w["who"], sure = louder(host_db, guest_db, hop, a, max(b, a + hop))
        w["who_by"] = "mics" if sure else "mics (unsure)"
    return words


def who_at(words, t):
    """Who is speaking at time t: the last word starting at or before t
    (Whisper's words can overlap, so the word that starts at t wins over the
    previous word still running), else the first labelled word."""
    best = None
    for w in words:
        if "who" not in w:
            continue
        if float(w["start"]) <= t + 1e-6:
            best = w
        else:
            break
    if best is None:
        best = next((w for w in words if "who" in w), None)
    return best["who"] if best else None


def tag(items, words, mics=None):
    """Set "who" on fillers / false starts. Sound-with-no-word rows use the
    mics when there are two, else whoever was talking just before."""
    if not any("who" in w for w in words):
        return items
    for f in items:
        if f.get("possible_miss") and mics:
            host_db, guest_db, hop = mics
            f["who"], sure = louder(host_db, guest_db, hop, float(f["start"]), float(f["end"]))
            if not sure:
                f["who_unsure"] = True
        else:
            f["who"] = who_at(words, float(f["start"]))
    return items


def mix(host, guest, out):
    """One timeline WAV from the two mic WAVs, for transcribing and cutting."""
    out = Path(out)
    if out.exists():
        raise ValueError(f"{out} already exists; choose another name")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise SystemExit("ffmpeg not found; it's needed to mix the two mics")
    subprocess.run(
        [ffmpeg, "-v", "error", "-nostdin", "-i", str(host), "-i", str(guest),
         "-filter_complex", "[0:a][1:a]amix=inputs=2:duration=longest:normalize=0",
         "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", str(out)],
        check=True)
    return out


def mic_levels(host, guest, rate=16000):
    """Per-frame loudness of each mic: (host_db, guest_db, hop)."""
    from .gaps import HOP, frame_db
    from .refine import read_pcm
    h, _ = read_pcm(host, rate=rate)
    g, _ = read_pcm(guest, rate=rate)
    return frame_db(h, rate, HOP), frame_db(g, rate, HOP), HOP
