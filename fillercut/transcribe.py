"""Local transcription with word-level timestamps (faster-whisper)."""
import json
import os
import subprocess
from pathlib import Path


def performance_cores(default=8):
    """Number of performance cores on Apple silicon (Whisper runs on the CPU
    only on a Mac: no GPU support in CTranslate2)."""
    try:
        n = int(subprocess.run(["sysctl", "-n", "hw.perflevel0.physicalcpu"],
                               capture_output=True, text=True, check=True).stdout)
        return n if n > 0 else default
    except (OSError, ValueError, subprocess.CalledProcessError):
        return default

# Priming prompt: Whisper tends to "clean up" disfluencies unless the prompt
# itself contains them, so we show it the style of transcript we want.
FILLER_PROMPT = "Um, let me think, like, hmm... Okay, uh, so, you know, I mean, er, ah."
# initial_prompt only primes the first 30 s window; hotwords are added to every window.
FILLER_HOTWORDS = "Um, uh, er, ah, hmm, mm"


def load_audio(media_path):
    """Decode with ffmpeg to 16 kHz mono float32 for Whisper. Avoids
    faster-whisper's own PyAV decoder (1.2.1 breaks with PyAV 19:
    "unexpected keyword argument 'metadata_errors'")."""
    if not Path(media_path).exists():
        return str(media_path)  # let faster-whisper report it
    import numpy as np
    from .refine import read_pcm
    samples, _rate = read_pcm(media_path, rate=16000)
    return np.frombuffer(samples.tobytes(), dtype=np.int16).astype(np.float32) / 32768.0


def whisper_model(model):
    """The Mac app ships large-v3 already shrunk to int8 (FILLERCUT_WHISPER = its folder):
    same words as large-v3 run with compute_type int8. Without it, the usual download."""
    return os.environ.get("FILLERCUT_WHISPER") or model if model == "large-v3" else model


def transcribe(media_path, model="large-v3", language=None, prompt=FILLER_PROMPT,
               hotwords=FILLER_HOTWORDS, cpu_threads=None):
    """Transcribe audio/video and return a list of word dicts:
    {"text", "start", "end", "prob"} with times in seconds."""
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:  # pragma: no cover - exercised on user machine
        raise SystemExit(
            "faster-whisper is not installed. Run:  pip install faster-whisper"
        ) from e

    wm = WhisperModel(whisper_model(model), device="auto", compute_type="int8",
                      cpu_threads=cpu_threads or performance_cores())
    segments, _info = wm.transcribe(
        load_audio(media_path),
        language=language,
        word_timestamps=True,
        initial_prompt=prompt,
        hotwords=hotwords,
        vad_filter=False,
        condition_on_previous_text=False,
    )
    words = []
    for seg in segments:
        for w in seg.words or []:
            words.append({
                "text": w.word.strip(),
                "start": float(w.start),
                "end": float(w.end),
                "prob": float(w.probability),
            })
    return words


def save_words(words, path, media=None):
    data = {"words": words}
    if media:
        data["media"] = os.path.abspath(media)
    Path(path).write_text(json.dumps(data, indent=1))


def load_words(path):
    return json.loads(Path(path).read_text())["words"]


def load_media(path):
    return json.loads(Path(path).read_text()).get("media")


# --- Filling holes -----------------------------------------------------------
# Whisper sometimes drops a stretch of speech: on test 3 it wrote one "-hmm."
# stretched over 30 s (5:12-5:42) while both people were talking English.
# After the main pass, each hole is transcribed again on its own and the words
# found are spliced in. Holes: a gap of HOLE_GAP s or more between words, or one
# word lasting HOLE_WORD s or more (a stretched word hides a hole).
HOLE_GAP = 3.0
HOLE_WORD = 3.0
HOLE_PAD = 1.0   # seconds of context either side when transcribing a hole again
EDGE = 0.1       # new words must start this far inside the hole


def find_holes(words, total=None, min_gap=HOLE_GAP, min_word=HOLE_WORD):
    """[(a, b, drop)]: time ranges to transcribe again. `drop` is the index of a
    stretched word to replace (else None). Includes the start and end of the
    audio when `total` is given."""
    holes = []
    prev_end = 0.0
    for i, w in enumerate(words):
        s, e = float(w["start"]), float(w["end"])
        if s - prev_end >= min_gap:
            holes.append((prev_end, s, None))
        if e - s >= min_word:
            nxt = float(words[i + 1]["start"]) if i + 1 < len(words) else e
            holes.append((s, min(e, nxt), i))
        prev_end = max(prev_end, e)
    if total is not None and total - prev_end >= min_gap:
        holes.append((prev_end, total, None))
    return holes


def splice(words, found):
    """Insert re-transcribed words. `found` is [(hole, new_words)], new words in
    absolute times. Stretched words that were transcribed again are dropped
    when words were found for them. Returns (words, number added)."""
    drop, add = set(), []
    for (a, b, d), new in found:
        keep = [dict(w, filled=True) for w in new
                if a + EDGE <= float(w["start"]) < b - EDGE * 0.5]
        if d is not None:
            # replace the stretched word; keep it only if nothing was found
            keep = [w for w in new if a - EDGE <= float(w["start"]) < b]
            keep = [dict(w, filled=True) for w in keep]
            if keep:
                drop.add(d)
        add += _trim_repeats(keep, words, a, b, d)
    out = [w for i, w in enumerate(words) if i not in drop] + add
    out.sort(key=lambda w: float(w["start"]))
    return out, len(add)


REPEAT_NEAR = 1.5  # s: a new word this close to the same word just outside the hole is a repeat


def _norm(t):
    return "".join(c for c in t.lower() if c.isalnum())


def _trim_repeats(keep, words, a, b, d):
    """Drop new words at either edge of a hole that repeat the words just
    outside it (the extra context Whisper heard again)."""
    if not keep:
        return keep
    before = [w for i, w in enumerate(words) if i != d and float(w["start"]) < a][-len(keep):]
    after = [w for i, w in enumerate(words) if i != d and float(w["start"]) >= b][:len(keep)]
    for k in range(min(len(keep), len(after)), 0, -1):
        tail, nxt = keep[-k:], after[:k]
        if ([_norm(w["text"]) for w in tail] == [_norm(w["text"]) for w in nxt]
                and float(nxt[0]["start"]) - float(tail[0]["start"]) <= REPEAT_NEAR):
            keep = keep[:-k]
            break
    for k in range(min(len(keep), len(before)), 0, -1):
        head, prv = keep[:k], before[-k:]
        if ([_norm(w["text"]) for w in head] == [_norm(w["text"]) for w in prv]
                and float(head[0]["start"]) - float(prv[0]["start"]) <= REPEAT_NEAR):
            keep = keep[k:]
            break
    return keep


def fill_holes(words, audio, model="large-v3", language=None, cpu_threads=None,
               rate=16000, progress=None):
    """Transcribe each hole again (16 kHz float32 `audio`) and splice in the
    words. Returns (words, holes, number of words added)."""
    holes = find_holes(words, total=len(audio) / rate)
    if not holes:
        return words, holes, 0
    from faster_whisper import WhisperModel
    wm = WhisperModel(whisper_model(model), device="auto", compute_type="int8",
                      cpu_threads=cpu_threads or performance_cores())
    found = []
    for k, (a, b, d) in enumerate(holes):
        x0 = max(0.0, a - HOLE_PAD)
        x1 = min(len(audio) / rate, b + HOLE_PAD)
        segs, _ = wm.transcribe(audio[int(x0 * rate): int(x1 * rate)], language=language,
                                word_timestamps=True, initial_prompt=FILLER_PROMPT,
                                hotwords=FILLER_HOTWORDS, vad_filter=False,
                                condition_on_previous_text=False)
        new = [{"text": w.word.strip(), "start": round(x0 + float(w.start), 3),
                "end": round(x0 + float(w.end), 3), "prob": float(w.probability)}
               for s in segs for w in (s.words or []) if w.word.strip()]
        found.append(((a, b, d), new))
        if progress:
            progress(k + 1, len(holes))
    out, n = splice(words, found)
    return out, holes, n
