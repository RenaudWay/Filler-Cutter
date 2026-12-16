"""Clear breaks: is there real quiet before and after a filler?

Some speakers leave a pause either side of an "um", and those cut cleanly.
Others run it straight into their words, and cutting those sounds choppy.

Whisper's word times are rough (on the first real test its word starts ran a
median 160 ms late, with a wide spread). So for each filler we:
1. estimate this file's offset once, from words that start right after a pause;
2. find the filler's own burst of sound: the loud stretch the corrected start
   falls in (for "you know" and other phrases, through to the corrected end);
3. measure the pauses directly before and after that sound.

A filler counts as clear when both pauses are at least `min_clear` frames.
Clear fillers are cut from the middle of the pause before to the middle of the
pause after, so the join lands in silence and a natural gap remains. The rest
are left in, with a to-do marker. If the sound found is much longer than the
word (so it probably runs into real words), the filler is never cut.
"""
import bisect
import math
import statistics

from .gaps import HOP, frame_db, _percentile

QUIET_FRAC = 0.45   # quiet = below floor + 45% of the way to typical speech
MIN_PAUSE = 0.02    # dips shorter than this are inside a word, not a pause
MIN_BURST = 0.03    # sounds shorter than this between pauses are clicks, not speech
LATCH = 0.15        # if the corrected start is in a pause, take sound starting this soon after
MAX_EXTRA = 0.5     # sound longer than the word by more than this: unsure, never cut
MAX_PAUSE = 2.0     # longer pauses are measured as this
MAX_SHIFT = 0.3     # cap on the per-file offset correction


def _zcr_rms(samples, rate, hop):
    """Per-frame zero-crossing rate and RMS (16-bit units), or (None, None)."""
    try:
        import numpy as np
    except ImportError:
        return None, None
    n = int(rate * hop)
    x = np.frombuffer(samples.tobytes(), dtype=np.int16).astype(np.float64)
    x = x[: len(x) // n * n].reshape(-1, n)
    if not len(x):
        return [], []
    zcr = ((x[:, :-1] * x[:, 1:]) < 0).mean(1)
    rms = np.sqrt((x ** 2).mean(1))
    return list(zcr), list(rms)


class Audio:
    """Loudness frames, pauses and sound stretches of one timeline's audio."""

    def __init__(self, samples, rate, hop=HOP, quiet_frac=QUIET_FRAC):
        self.hop = hop
        self.db = frame_db(samples, rate, hop)
        self.zcr, self.rms = _zcr_rms(samples, rate, hop)
        floor, speech = _percentile(self.db, 10), _percentile(self.db, 60)
        self.thr = floor + quiet_frac * (speech - floor)
        self.pauses = self._pauses()
        self.sound = self._sound()
        self._pause_starts = [p[0] for p in self.pauses]
        self._pause_ends = [p[1] for p in self.pauses]
        self._sound_starts = [r[0] for r in self.sound]

    def _pauses(self):
        runs, start = [], None
        for k, v in enumerate(list(self.db) + [float("inf")]):
            if v <= self.thr and start is None:
                start = k
            elif v > self.thr and start is not None:
                if (k - start) * self.hop >= MIN_PAUSE:
                    runs.append((round(start * self.hop, 3), round(k * self.hop, 3)))
                start = None
        # a click or lip noise under MIN_BURST between two pauses is part of the pause
        merged = []
        for p in runs:
            if merged and p[0] - merged[-1][1] < MIN_BURST:
                merged[-1] = (merged[-1][0], p[1])
            else:
                merged.append(p)
        return merged

    def _sound(self):
        runs, prev = [], 0.0
        for a, b in self.pauses:
            if a > prev:
                runs.append((prev, a))
            prev = b
        end = round(len(self.db) * self.hop, 3)
        if end > prev:
            runs.append((prev, end))
        return runs

    def sound_at(self, t):
        """The sound stretch containing t, else one starting within LATCH after t."""
        i = bisect.bisect_right(self._sound_starts, t) - 1
        if i >= 0 and self.sound[i][0] <= t < self.sound[i][1]:
            return i
        j = i + 1
        if j < len(self.sound) and self.sound[j][0] - t <= LATCH:
            return j
        return None

    def pause_ending_at(self, t):
        i = bisect.bisect_left(self._pause_ends, t - self.hop / 2)
        if i < len(self.pauses) and abs(self.pauses[i][1] - t) < self.hop / 2:
            return self.pauses[i]
        return None

    def pause_starting_at(self, t):
        i = bisect.bisect_left(self._pause_starts, t - self.hop / 2)
        if i < len(self.pauses) and abs(self.pauses[i][0] - t) < self.hop / 2:
            return self.pauses[i]
        return None


def estimate_shift(words, audio, min_pause=0.25):
    """How late Whisper's word starts run in this file (seconds; + = late).
    Uses words starting within 0.5 s of a sound onset that follows a clear pause."""
    onsets = [p[1] for p in audio.pauses if p[1] - p[0] >= min_pause]
    if not onsets:
        return 0.0
    d = []
    for w in words:
        t = float(w["start"])
        i = bisect.bisect_left(onsets, t)
        near = [onsets[k] for k in (i - 1, i) if 0 <= k < len(onsets)]
        o = min(near, key=lambda x: abs(x - t))
        if abs(t - o) < 0.5:
            d.append(t - o)
    if len(d) < 10:
        return 0.0
    return max(-MAX_SHIFT, min(MAX_SHIFT, statistics.median(d)))


def find_sound(filler, audio, shift=0.0):
    """(start, end) of the filler's own sound, or None if unsure."""
    s, e = float(filler["start"]) - shift, float(filler["end"]) - shift
    i = audio.sound_at(s)
    if i is None:
        return None
    j = i
    if " " in filler["text"].strip():  # a phrase: run on to its corrected end
        while j + 1 < len(audio.sound) and audio.sound[j + 1][0] < e:
            j += 1
    a, b = audio.sound[i][0], audio.sound[j][1]
    if b - a > (e - s) + MAX_EXTRA:
        return None  # runs into real words: don't trust it
    return a, b


EDGE_SLACK = 0.03  # seconds: an aligned word this close to an edge is at the edge, not inside
FILLER_SOUNDS = {"um", "uh", "er", "ah", "eh", "ehm", "erm", "uhm", "hm", "mm", "m"}
MIN_PROB = 0.6  # Whisper confidence above which a word is treated as real speech


def word_clash(filler, sound, words, shift=0.0, min_prob=MIN_PROB):
    """A confident real word that the filler's sound overlaps, or None.

    In halting speech the sounds and Whisper's words can be matched up wrongly,
    so before cutting we check the sound against every confident word (its
    start corrected by `shift`) that isn't part of the filler itself. A clash is
    a word starting inside the sound, or overlapping it by 0.15 s or half the word."""
    if not sound or not words:
        return None
    from .detect import norm
    a, b = sound
    own = ((float(filler["start"]) - 0.01, float(filler["end"]) + 0.01)
           if not filler.get("possible_miss") else (0.0, -1.0))
    own_text = {norm(t) for t in filler["text"].split()}
    for w in words:
        ws_raw, we = float(w["start"]), float(w["end"])
        if own[0] <= ws_raw and we <= own[1] and norm(w["text"]) in own_text:
            continue  # one of the filler's own words
        ws = ws_raw - shift
        if (w.get("aligned") and norm(w["text"]) not in FILLER_SOUNDS
                and a + EDGE_SLACK <= ws_raw < b - EDGE_SLACK):
            # aligned starts are reliable: any real word starting inside the sound
            # blocks the cut, however unsure Whisper was of it
            return w["text"].strip(",.?!")
        if float(w.get("prob", 1.0)) < min_prob:
            continue
        ov = min(b, we) - max(a, ws)
        if a <= ws < b or (ov > 0 and (ov >= 0.15 or ov >= 0.5 * max(we - ws, 1e-6))):
            return w["text"].strip(",.?!")
    return None


HISS_ZCR = 0.2     # zero-crossing rate above which a 10 ms frame is hissy (s, f, sh, t)
HISS_LOUD = 300    # frames quieter than this (16-bit RMS) are ignored
MAX_HISS = 0.10    # an um/uh/er sound hissy for more than this share is probably a word
VOWEL_FILLERS = {"um", "uh", "er", "ah", "eh", "ehm", "erm", "uhm", "hm", "mm", "m", "a", "e", "u"}


def hiss_share(audio, a, b):
    """Share of the loud 10 ms frames in [a, b] that are hissy. An um or uh is
    one smooth voiced vowel; words like "before" or "Swedish" have hissy
    consonants. None if the audio has no hiss data or nothing loud."""
    if audio.zcr is None:
        return None
    i, j = int(a / audio.hop), max(int(a / audio.hop) + 1, int(b / audio.hop))
    loud = [z for z, r in zip(audio.zcr[i:j], audio.rms[i:j]) if r >= HISS_LOUD]
    return sum(z > HISS_ZCR for z in loud) / len(loud) if loud else None


def is_vowel_filler(filler):
    from .detect import norm
    if filler.get("possible_miss"):
        return True
    toks = [norm(t) for t in filler["text"].split()]
    return bool(toks) and all(t in VOWEL_FILLERS for t in toks)


GLUE_MIN = 0.15   # seconds of um needed before the next word starts
GLUE_LOOK = 0.12  # look this far before the next word's aligned start for the dip between them


def glued_sound(filler, audio, words, shift=0.0):
    """An um that starts after a pause but runs straight into the next word
    ("er mental"): (um start, boundary) where the boundary is the quietest
    10 ms just before the next word's aligned start. Needs aligned words.
    None if the um isn't at the start of its sound or the next word isn't in it."""
    own = filler.get("whisper_start", filler["start"])
    k = next((i for i, w in enumerate(words)
              if w.get("aligned") and w.get("whisper_start") == own), None)
    if k is None:
        return None
    s = float(words[k]["start"]) - shift
    i = audio.sound_at(s)
    if i is None:
        return None
    ra, rb = audio.sound[i]
    if audio.pause_ending_at(ra) is None or s - ra > 0.3:
        return None
    nxt = next((w for w in words[k + 1:] if w.get("aligned")), None)
    if nxt is None:
        return None
    t = float(nxt["start"])
    if not (ra + GLUE_MIN < t < rb):
        return None
    i0, i1 = max(0, int((t - GLUE_LOOK) / audio.hop)), int((t + 0.02) / audio.hop)
    if i1 <= i0 or i1 >= len(audio.db):
        return None
    j = min(range(i0, i1 + 1), key=lambda q: audio.db[q])
    bnd = round(j * audio.hop, 3)
    return (ra, bnd) if bnd - ra >= GLUE_MIN else None


def norm_(t):
    from .detect import norm
    return norm(t)


def measure(filler, audio, fps, shift=0.0, words=None):
    """A copy of `filler` with: sound [start, end] (or None), pause_before and
    pause_after ([start, end] or None), clear_before / clear_after (frames of
    quiet), clear (the smaller of the two) and clash: a confident word the
    sound overlaps (such fillers are never cut), if `words` is given."""
    g = dict(filler)
    # "sound, no word" rows take their times from the audio itself, so only
    # Whisper's own times (the filler's and the words') get the offset
    snd = find_sound(filler, audio, 0.0 if filler.get("possible_miss") else shift)
    oneside = None
    if words and is_vowel_filler(filler) and not filler.get("possible_miss"):
        glued = glued_sound(filler, audio, words, shift)
        if glued and (snd is None or audio.pause_starting_at(snd[1]) is None
                      or glued[1] < snd[1] - 0.05):
            snd, oneside = glued, glued[1]
    before = audio.pause_ending_at(snd[0]) if snd else None
    after = audio.pause_starting_at(snd[1]) if snd and oneside is None else None

    def frames(p):
        return 0.0 if p is None else round(min(p[1] - p[0], MAX_PAUSE) * fps, 1)

    g["_audio"] = audio
    g["sound"] = list(snd) if snd else None
    g["pause_before"] = list(before) if before else None
    g["pause_after"] = list(after) if after else None
    g["clear_before"], g["clear_after"] = frames(before), frames(after)
    g["clear"] = min(g["clear_before"], g["clear_after"])
    g["oneside_end"] = oneside
    if oneside is not None:
        # no pause after: the cut ends where the next word begins, so only the
        # pause before has to meet the setting
        g["clear"] = g["clear_before"]
    g["clash"] = word_clash(filler, snd, words, shift) if snd else None
    if snd and not g["clash"] and words:
        # a quiet word can sit inside the "pause" next to the filler ("The, er,"):
        # no aligned real word may start anywhere in the stretch that gets cut
        edges = cut_edges(g, fps)
        if edges:
            own_start = filler.get("whisper_start", filler["start"])
            own_words = {norm_(t) for t in filler["text"].split()}
            for w in words:
                if not w.get("aligned") or w.get("whisper_start") == own_start:
                    continue
                t = norm_(w["text"])
                if t in FILLER_SOUNDS or t in own_words:
                    continue
                # aligned positions are used as they are (no offset), with a small margin
                if edges[0] + EDGE_SLACK <= float(w["start"]) < edges[1] - EDGE_SLACK:
                    g["clash"] = w["text"].strip(",.?!")
                    break
    g["hiss"] = None
    if snd and is_vowel_filler(filler):
        h = hiss_share(audio, *snd)
        g["hiss"] = None if h is None else round(float(h), 2)
    return g


EDGE_MARGIN = 0.01  # a join must sit at least this far inside its pause


def _frame_in(pause, fps):
    """The frame boundary inside `pause` nearest its middle, or None.
    Cuts can only fall on frames, and a frame outside the pause would cut
    into a word."""
    a, b = pause[0] + EDGE_MARGIN, pause[1] - EDGE_MARGIN
    mid = (pause[0] + pause[1]) / 2
    lo, hi = math.ceil(a * fps - 1e-9), math.floor(b * fps + 1e-9)
    if hi < lo:
        return None
    k = min(max(round(mid * fps), lo), hi)
    return round(k / fps, 6)


SOFT_DB = 8.0  # a sound has really begun once it is this far above the quiet of its pause


def soft_onset(audio, t, pause):
    """Where the sound starting at t (the end of `pause`) really begins: ums and
    words often start softly, below the "sound" level, and cutting there leaves a
    blip (Wayne, test 2 at 0:32: 20 ms of the er left after "not"). Walk back from
    t while the level is still SOFT_DB above the pause's own quiet."""
    i0, k = int(pause[0] / audio.hop), int(round(t / audio.hop))
    quiet = sorted(audio.db[i0:k]) if k > i0 else []
    if not quiet:
        return t
    floor = quiet[len(quiet) // 5]
    while k - 1 > i0 and audio.db[k - 1] > floor + SOFT_DB:
        k -= 1
    return round(k * audio.hop, 3)


def _frame_before(t, lo, fps):
    """Latest frame boundary at least EDGE_MARGIN before t and after lo + EDGE_MARGIN."""
    v = math.floor((t - EDGE_MARGIN) * fps + 1e-9) / fps
    return round(v, 6) if v >= lo + EDGE_MARGIN - 1e-9 else None


def cut_edges(m, fps):
    """Frame-aligned cut, Wayne's way (27 Nov): keep the natural gap before the
    filler, cut from just before the filler to just before the next word (the
    pause after the filler goes with it). For an um glued to the next word the
    cut ends at the dip where that word begins. None if there's no frame
    boundary that fits."""
    pb, pa, snd = m["pause_before"], m["pause_after"], m.get("sound")
    if not (pb and snd):
        return None
    audio = m.get("_audio")
    start = soft_onset(audio, snd[0], pb) if audio is not None else snd[0]
    a = _frame_before(start, pb[0], fps)
    if pa:
        nxt = soft_onset(audio, pa[1], pa) if audio is not None else pa[1]
        b = _frame_before(nxt, pa[0], fps)
    elif m.get("oneside_end") is not None:
        b = round(math.floor(float(m["oneside_end"]) * fps + 1e-9) / fps, 6)
    else:
        return None
    if a is None or b is None or b <= a:
        return None
    return a, b


def too_hissy(m):
    return bool(m.get("hiss") is not None and m["hiss"] > MAX_HISS)


def is_clear(m, min_clear, fps):
    return (m["clear"] >= min_clear and m["pause_before"] is not None
            and not m.get("clash") and not too_hissy(m) and cut_edges(m, fps) is not None)


MAX_LIKELY_UM = 0.8  # seconds: longest isolated sound treated as a likely um


def likely_um(m, min_clear, fps):
    """An unheard "sound, no word" row that is short and stands alone, with
    clear breaks both sides: almost always an um Whisper missed or misheard
    (common with non-native speakers). Confident short words like "yes" are
    transcribed, so they never become these rows."""
    return (bool(m.get("possible_miss")) and m["sound"] is not None
            and m["sound"][1] - m["sound"][0] <= MAX_LIKELY_UM
            and is_clear(m, min_clear, fps))


def split(measured, min_clear, fps, likely=False):
    """Measured fillers -> (to_cut, to_mark). Kept fillers are in neither.
    Unheard "sound, no word" rows go in to_cut only if `likely` is on and
    they pass likely_um(); otherwise they're left out of both lists.
    Cuts start/end at the pause middles and are not padded further."""
    to_cut, to_mark = [], []
    for m in measured:
        if m.get("keep"):
            continue
        if m.get("possible_miss") and m.get("needs_review"):
            if likely and likely_um(m, min_clear, fps):
                c = dict(m, likely_um=True)
                c["start"], c["end"] = cut_edges(m, fps)
                c["pre"] = c["post"] = 0
                for k in ("prev_end", "next_start"):  # Whisper's rough edges; the pauses are better
                    c.pop(k, None)
                to_cut.append(c)
            continue
        if is_clear(m, min_clear, fps):
            c = dict(m)
            c["whisper_start"], c["whisper_end"] = m["start"], m["end"]
            c["start"], c["end"] = cut_edges(m, fps)
            c["pre"] = c["post"] = 0
            for k in ("prev_end", "next_start"):  # Whisper's rough edges; the pauses are better
                c.pop(k, None)
            to_cut.append(c)
        else:
            to_mark.append(m)
    return to_cut, to_mark


FORCE_REACH = 0.08  # seconds either side of an edge to look for the quietest point


MAX_FORCED_RUN = 1.5  # seconds: longest sound taken as the filler for a hand cut


def sound_before_next(m, audio, shift=0.0, words=None):
    """For a filler with no sound of its own: the sound just before the next
    word, if it looks like the filler. Whisper can be a second out in overlapping
    or halting speech (test 2, 0:17: it put the um on "I know"), but the um is
    usually the last short, smooth sound before the next word starts.
    Returns (start, end) or None."""
    nxt = m.get("next_start")
    if nxt is None or audio is None or not is_vowel_filler(m):
        return None  # only um/uh/er: a "you know" isn't one smooth sound
    t = float(nxt) - shift
    runs = [x for x in audio.sound if x[1] <= t + 0.02]
    if not runs:
        return None
    ra, rb = runs[-1]
    s0, e0 = float(m["start"]) - shift, float(m["end"]) - shift
    ra = smooth_tail(audio, ra, rb)
    if ra is None:
        return None
    if rb - ra > MAX_FORCED_RUN or t - rb > MAX_FORCED_RUN:
        return None
    if ra > e0 + 1.2 or rb < s0 - 0.5:
        return None  # nowhere near where Whisper put the filler
    if words and word_clash(m, (ra, rb), words, shift):
        return None
    return ra, rb


MIN_TAIL = 0.2  # seconds: shortest smooth vowel taken as an um


def smooth_tail(audio, a, b):
    """Start of the smooth (unhissy) end of the sound [a, b]: an um often follows
    straight on from the end of a word or a breath. None if under MIN_TAIL."""
    if audio.zcr is None:
        return a
    i, j = int(a / audio.hop), int(b / audio.hop)
    k, run = j, 0
    while k > i:  # walk back until 30 ms of hiss in a row (single hissy frames are noise)
        hissy = audio.zcr[k - 1] > HISS_ZCR and audio.rms[k - 1] >= HISS_LOUD
        run = run + 1 if hissy else 0
        if run >= 3:
            k += 2  # back to just after the hiss
            break
        k -= 1
    start = max(a, k * audio.hop)
    return start if b - start >= MIN_TAIL else None


def forced_edges(m, samples, rate, fps, shift=0.0, reach=FORCE_REACH, audio=None, words=None):
    """Edges for a filler Wayne has chosen to cut (it has no clean break).
    Clean pause middles if it has them; else the filler's own sound if that's
    trusted (no word overlap, no hiss); else, if the filler has no sound of its
    own, the short smooth sound just before the next word; else Whisper's
    offset-corrected times. Each edge then moves to the quietest point within
    `reach` (or to the middle of the pause it sits in)."""
    from .refine import quietest
    span = filler_words(m, words) if audio is not None else None
    if span:
        wc = word_cut(words, span[0], span[1], audio, fps)
        if wc:
            return wc
    trusted = m.get("sound") and not m.get("clash") and not too_hissy(m)
    if trusted and cut_edges(m, fps):
        return cut_edges(m, fps)
    found = None
    if trusted:
        a, b = m["sound"]
    elif m.get("possible_miss"):
        a, b = float(m["start"]), float(m["end"])
    else:
        found = None if m.get("sound") else sound_before_next(m, audio, shift, words)
        a, b = found or (float(m["start"]) - shift, float(m["end"]) - shift)
    if found:
        pb, pa = audio.pause_ending_at(a), audio.pause_starting_at(b)
        a2 = (pb[0] + pb[1]) / 2 if pb else quietest(samples, rate, a, a - 0.04, a + 0.04)
        b2 = (pa[0] + min(pa[1], pa[0] + 0.6)) / 2 if pa else b
        return round(a2, 4), round(b2, 4)
    mid = (a + b) / 2
    a2 = quietest(samples, rate, a, max(0.0, a - reach), min(a + reach, mid))
    b2 = quietest(samples, rate, b, max(b - reach, mid), b + reach)
    return round(a2, 4), round(b2, 4)


HELD_WORDS = {"a"}   # words Whisper writes for a held "er" (e.g. "is not a... mental")
MIN_HELD = 0.45      # seconds: a real "a" is about a tenth of that


def held_words(words, audio, shift=0.0, min_held=MIN_HELD):
    """Words like "a" said as a long, smooth "er": Whisper writes the word, but
    the sound is a filler. Needs aligned words: the word's sound must stand on
    its own (no other word starts in it), last min_held s or more, and not hiss.
    Returns filler rows (not yet numbered)."""
    from .detect import norm, CONTEXT_WORDS
    out = []
    for k, w in enumerate(words):
        if not w.get("aligned") or norm(w["text"]) not in HELD_WORDS:
            continue
        i = audio.sound_at(float(w["start"]) - shift)
        if i is None:
            continue
        a, b = audio.sound[i]
        nxt = next((x for x in words[k + 1:] if x.get("aligned")), None)
        if nxt is not None and a < float(nxt["start"]) - EDGE_SLACK < b:
            b = float(nxt["start"]) - EDGE_SLACK  # glued on: only the part before it
        prv = words[k - 1] if k else None
        if prv is not None and prv.get("aligned") and a < float(prv["start"]) < b:
            continue  # the sound belongs to the word before
        if b - a < min_held:
            continue
        h = hiss_share(audio, a, b)
        if h is not None and h > MAX_HISS:
            continue
        before = " ".join(x["text"] for x in words[max(0, k - CONTEXT_WORDS):k])
        after = " ".join(x["text"] for x in words[k + 1:k + 1 + CONTEXT_WORDS])
        out.append({
            "text": w["text"], "held": round(b - a, 2),
            "start": float(w["start"]), "end": float(w["end"]),
            "whisper_start": w.get("whisper_start", w["start"]),
            "whisper_end": w.get("whisper_end", w["end"]),
            "needs_review": False, "keep": False,
            "context": f"{before} [{w['text']} (held {b - a:.1f} s: er?)] {after}".strip(),
            "prev_end": float(prv["end"]) if prv else None,
            "next_start": float(nxt["start"]) if nxt else None,
            **({"who": w["who"]} if "who" in w else {}),
        })
    return out


# --- Cuts on word boundaries (aligned words) ---------------------------------
# With aligned words we know where each word starts to about 20 ms, so a cut can
# go exactly between two words even when they run together. Wayne's rule (27 Nov):
# keep one natural pause. If there's a pause before the removed words, keep it and
# cut to just before the next word; else, if there's a pause after, cut from the
# join with the word before and keep that pause; else cut join to join.
# Edges are returned on frame boundaries, so nothing is rounded away later.
ONSET_PAD = 0.02  # a word's sound can begin this much before its first aligned letter
GAP_MIN = 0.1     # shortest pause that counts as a natural pause to keep
TOUCH = 0.25      # a kept pause must end within this of the next word's start
NEAR = 0.3        # a join is looked for at most this far from the word it borders


def _db_at(audio, t):
    i = int(t / audio.hop)
    seg = audio.db[max(0, i - 1): i + 2]
    return min(seg) if len(seg) else 0.0


def _quiet_frame(audio, lo, hi, fps, fallback):
    """The frame boundary in [lo, hi] where the audio is quietest; if there is
    none, the boundary just before `fallback`."""
    k0, k1 = math.ceil(lo * fps - 1e-9), math.floor(hi * fps + 1e-9)
    if k1 < k0:
        return round(math.floor(fallback * fps + 1e-9) / fps, 6)
    best = min(range(k0, k1 + 1), key=lambda k: (_db_at(audio, k / fps), -k))
    return round(best / fps, 6)


def _gap(audio, lo, hi):
    """The longest pause lying between lo and hi (50 ms slack), or None."""
    ps = [p for p in audio.pauses
          if p[0] >= lo - 0.05 and p[1] <= hi + 0.05 and p[1] - p[0] >= GAP_MIN]
    return max(ps, key=lambda p: p[1] - p[0]) if ps else None


def _aend(w):
    return float(w.get("a_end", w["end"]))


def word_cut(words, first, last, audio, fps):
    """Frame-aligned (a, b) removing words[first..last], keeping one natural
    pause; None if the words aren't aligned or nothing would be cut."""
    fps = float(fps)
    if first < 0 or last >= len(words) - 1 or not all(
            words[i].get("aligned") for i in range(max(0, first - 1), last + 2)):
        return None
    w0, wl, nxt = words[first], words[last], words[last + 1]
    prev = words[first - 1] if first > 0 else None
    onset = float(w0["start"]) - ONSET_PAD
    nxt_on = float(nxt["start"]) - ONSET_PAD
    p_end = _aend(prev) if prev else max(0.0, onset - 0.5)
    before = _gap(audio, p_end, float(w0["start"]))
    after = _gap(audio, _aend(wl), float(nxt["start"]))
    # a pause only counts if it touches the word it sits next to; otherwise there is
    # sound in between (talking Whisper didn't write: test 2's Danish at 3:43), and
    # that goes with the cut
    if before and before[1] < float(w0["start"]) - TOUCH:
        before = None
    if after and after[1] < float(nxt["start"]) - TOUCH:
        after = None
    if before:
        # keep the pause before: cut from its last quiet frame, to just before the next word
        a = _quiet_frame(audio, max(before[0], onset - 0.2), onset, fps, onset)
        lo = after[0] if after else _aend(wl)
        b = _quiet_frame(audio, max(lo, nxt_on - 0.2), nxt_on, fps, nxt_on)
    elif after:
        # glued to the word before, pause after: cut at the join, keep the pause
        a = _quiet_frame(audio, max(p_end, onset - NEAR), onset + ONSET_PAD, fps, onset)
        b = round(math.ceil((after[0] + 0.01) * fps - 1e-9) / fps, 6)
        if b >= nxt_on:
            b = _quiet_frame(audio, after[0], nxt_on, fps, nxt_on)
    else:
        # look for each join only close to the word it borders, so talking nobody
        # transcribed (between the phrase and the restart) goes with the cut
        a = _quiet_frame(audio, max(p_end, onset - NEAR), onset + ONSET_PAD, fps, onset)
        b = _quiet_frame(audio, max(_aend(wl), nxt_on - NEAR), nxt_on, fps, nxt_on)
    return (a, b) if b - a >= 1 / fps - 1e-9 else None


def filler_words(f, words):
    """(first, last) word numbers of a filler row in the aligned words, or None."""
    if not words or f.get("possible_miss"):
        return None
    n = max(1, len(str(f["text"]).split()))
    t = float(f["start"])
    for i, w in enumerate(words):
        if abs(float(w["start"]) - t) < 0.002 and w.get("aligned"):
            return i, min(i + n - 1, len(words) - 1)
    return None
