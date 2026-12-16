"""False starts: a phrase the speaker abandons and then restarts.

    ...the mental aspect, [breath] you know, what is, um, [pause] what do you think...

Whether a fragment is unnecessary is a judgement about meaning, so Claude reads
the transcript and picks them (word numbers in words.json: from, to, restart).
The audio then sets the cut, the way Wayne edits by hand:
  * start just before the fragment's first word, keeping the breath before it;
  * end just before the restart word, removing the pause in between.
Nothing is cut until Wayne approves it. Fragments that aren't approved, or can't
be cut cleanly, stay in with a blue marker and a labelled clip over them in
Final Cut Pro.
"""
import math

from . import clearance as C

EDGE_MARGIN = 0.02  # a cut must sit at least this far before the word's sound


def add_picks(data, words, picks):
    """Add Claude's picks to a report (its dict), replacing earlier false starts.
    picks: [{"from": i, "to": j, "restart": k, "why": "..."}] (word numbers)."""
    picks_ = lambda f: f.get("type") == "false_start" and f.get("kind") != "foreign"  # noqa: E731
    keep = [f for f in data["fillers"] if not picks_(f)]
    old = {(f["from"], f["to"]): f for f in data["fillers"] if picks_(f)}
    new = []
    for p in picks:
        i, j, k = int(p["from"]), int(p["to"]), int(p["restart"])
        if not (0 <= i <= j < k < len(words)):
            raise ValueError(f"bad pick {p}: need from <= to < restart within the transcript")
        frag = " ".join(w["text"] for w in words[i:j + 1])
        before = " ".join(w["text"] for w in words[max(0, i - 5):i])
        after = " ".join(w["text"] for w in words[k:k + 6])
        prev = old.get((i, j), {})
        new.append({
            "type": "false_start",
            "from": i, "to": j, "restart": k,
            "text": frag,
            "restart_text": words[k]["text"],
            "start": float(words[i]["start"]),
            "end": float(words[j]["end"]),
            "restart_start": float(words[k]["start"]),
            "why": p.get("why", ""),
            "approved": bool(prev.get("approved", False)),
            "needs_review": False,
            "keep": False,
            "context": f"{before} [{frag}] {after}".strip(),
        })
        if "who" in words[i]:
            new[-1]["who"] = words[i]["who"]
    allf = sorted(keep + new, key=lambda f: float(f["start"]))
    for n, f in enumerate(allf):
        f["index"] = n
    data["fillers"] = allf
    return new


def _cut_before(audio, onset, fps):
    """Latest frame boundary just before `onset` that lies inside the pause
    ending there, or None if there's no such pause or frame."""
    p = audio.pause_ending_at(onset)
    if p is None:
        return None
    lo, hi = p[0] + EDGE_MARGIN, onset - EDGE_MARGIN
    k = math.floor(hi * fps + 1e-9)
    if k / fps < lo:
        return None
    return round(k / fps, 6)


MIN_GAP = 0.12     # a pause at least this long can bound a fragment
SEARCH = 1.2       # Whisper can be this far out, either way, in halting speech


def _pause_pairs(fs, audio):
    """Candidate (pause before fragment, pause before restart) pairs, best first.
    The spacing between the two pause ends should match Whisper's spacing from
    fragment start to restart start: that holds even when Whisper's times are
    all shifted, as they are in halting speech."""
    s, r = float(fs["start"]), float(fs["restart_start"])
    want = r - s
    gaps = [p for p in audio.pauses if p[1] - p[0] >= MIN_GAP]
    p1s = [p for p in gaps if abs(p[1] - s) <= SEARCH]
    p2s = [p for p in gaps if abs(p[1] - r) <= SEARCH]
    out = []
    for p1 in p1s:
        for p2 in p2s:
            if p2[1] <= p1[1]:
                continue
            got = p2[1] - p1[1]
            off1, off2 = s - p1[1], r - p2[1]
            score = abs(got - want) + 0.3 * abs(off1 - off2)
            if abs(got - want) <= max(0.35, 0.25 * want):
                out.append((score, p1, p2, (off1 + off2) / 2))
    return sorted(out)


def _speech(audio, a, b):
    return sum(max(0.0, min(b, y) - max(a, x)) for x, y in audio.sound)


def measure(fs, audio, fps, shift=0.0, words=None):
    """A copy of false start `fs` with: onset (fragment's first sound),
    restart_onset, cut ([start, end] on frames, or None), offset (how far
    Whisper is out here) and problem (why it can't be cut cleanly, or None)."""
    g = dict(fs)
    g["cut"], g["problem"], g["onset"], g["restart_onset"], g["offset"] = None, None, None, None, None
    if words and not fs.get("gap"):
        # aligned words: cut exactly between words (keeps one natural pause)
        wc = C.word_cut(words, int(fs["from"]), int(fs["to"]), audio, fps)
        if wc:
            g["cut"] = list(wc)
            g["onset"], g["restart_onset"], g["offset"] = wc[0], wc[1], 0.0
            return g
    pairs = _pause_pairs(fs, audio)
    if not pairs:
        g["problem"] = "no clear pause before the phrase and before the restart"
        return g
    _, p1, p2, off = pairs[0]
    g["onset"], g["restart_onset"], g["offset"] = p1[1], p2[1], round(off, 3)
    a = _cut_before(audio, p1[1], fps)
    b = _cut_before(audio, p2[1], fps)
    if a is None or b is None or b <= a:
        g["problem"] = "pause too short to cut on a frame"
        return g
    # the stretch cut must hold about as much speech as the phrase
    frag = float(fs["end"]) - float(fs["start"])
    speech = _speech(audio, a, b)
    if not (0.4 * frag <= speech <= 2.5 * frag):
        g["problem"] = "audio doesn't match the phrase"
        return g
    clash = _clash(fs, a, b, words, off)
    if clash:
        g["problem"] = f"would also cut '{clash}'"
        return g
    g["cut"] = [a, b]
    return g


def _clash(fs, a, b, words, shift):
    """A confident word outside the fragment whose (corrected) start falls well
    inside the cut: the audio and the transcript disagree, so don't cut."""
    if not words:
        return None
    for n, w in enumerate(words):
        if fs["from"] <= n <= fs["to"]:
            continue
        if float(w.get("prob", 1.0)) < C.MIN_PROB:
            continue
        ws = float(w["start"]) - shift
        if a + 0.1 < ws < b - 0.1:
            return w["text"].strip(",.?!")
    return None


def label(m):
    if m.get("kind") == "foreign":
        return f"Danish (not cut): {m['text'].strip(',.?')}"
    return f"False start (not cut): {m['text'].strip(',.?')}"


def span(m, shift):
    """Where the labelled clip goes: the fragment, up to the restart."""
    a = m["onset"] if m.get("onset") is not None else float(m["start"]) - shift
    b = m["restart_onset"] if m.get("restart_onset") is not None else float(m["end"])
    return a, max(b, a + 0.2)


def forced_cut(fs, audio, fps, shift=0.0, reach=0.5):
    """Wayne's "Cut" on a false start (or Danish stretch) with no clean pair of
    pauses: cut from the pause nearest the phrase's start to the pause nearest
    the restart word (just before its sound), using Whisper's offset-corrected
    times. None if that gives nothing to cut."""
    def edge(t):
        near = [p for p in audio.pauses if abs(p[1] - t) <= reach]
        if near:
            p = min(near, key=lambda p: abs(p[1] - t))
            c = _cut_before(audio, p[1], fps)
            return c if c is not None else round((p[0] + p[1]) / 2, 4)
        return round(t, 4)
    a = edge(float(fs["start"]) - (0 if fs.get("gap") else shift))
    b = edge(float(fs["restart_start"]) - shift)
    return (a, b) if b - a > 0.05 else None
