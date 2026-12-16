"""Forced alignment: put each transcribed word exactly where it is in the audio.

Whisper is good at *what* was said but rough at *where* each word starts and
ends (on test 2 it put an "um" on the word "has", and an "uh" on "before").
Here a second speech model (wav2vec2-base-960h, Apache-2.0, runs on the Mac)
listens letter by letter, and a CTC alignment fits the words Whisper wrote to
that, giving edges to about 20 ms. Approved by Wayne on 27 Nov ("Yes, install it").

Not used: Meta's MMS aligner (its licence is non-commercial).
"""
import math
import re

import numpy as np

MODEL = "facebook/wav2vec2-base-960h"
RATE = 16000
FRAME = 0.02          # wav2vec2 gives one prediction per 20 ms
MAX_CHUNK = 25.0      # seconds of speech aligned at a time
BREAK_GAP = 0.8       # Whisper gap that may start a new chunk
MARGIN = 0.6          # seconds of audio added either side of a chunk

_model = None


def _load():
    global _model
    if _model is None and __import__("os").environ.get("FILLERCUT_W2V"):
        # the self-contained Mac app: same model run with numpy (no PyTorch), see w2v_numpy.py
        import json, os
        from . import w2v_numpy
        npz = os.environ["FILLERCUT_W2V"]
        vocab = json.loads(open(os.path.join(os.path.dirname(npz), "vocab.json")).read())
        _model = (None, w2v_numpy.Wav2Vec2(npz), vocab)
    if _model is None:
        import torch
        from transformers import Wav2Vec2ForCTC, Wav2Vec2Processor
        torch.set_num_threads(max(1, __import__("os").cpu_count() or 4))
        proc = Wav2Vec2Processor.from_pretrained(MODEL)
        model = Wav2Vec2ForCTC.from_pretrained(MODEL).eval()
        vocab = proc.tokenizer.get_vocab()
        _model = (proc, model, vocab)
    return _model


TRANSLIT = {"æ": "AE", "ø": "O", "å": "AA", "é": "E", "è": "E", "ü": "U", "ö": "O", "ä": "A"}


def letters(text):
    """Word -> the model's letters (A-Z and '), or '' if none (numbers etc.)."""
    t = "".join(TRANSLIT.get(c, c) for c in text.lower()).upper()
    return re.sub(r"[^A-Z']", "", t)


def emissions(audio):
    """Log-probabilities per 20 ms frame for a float32 16 kHz clip."""
    proc, model, _ = _load()
    if proc is None:
        from . import w2v_numpy
        return w2v_numpy.log_probs(model, audio)
    import torch
    x = proc(audio, sampling_rate=RATE, return_tensors="pt").input_values
    with torch.inference_mode():
        logits = model(x).logits[0]
    return torch.log_softmax(logits, dim=-1).numpy()


def ctc_align(em, tokens, blank=0):
    """Viterbi CTC alignment of `tokens` to emissions `em` (T x V).
    Returns, for each token, (first_frame, last_frame), or None if it can't fit."""
    T, S = em.shape[0], len(tokens)
    if S == 0 or T < S:
        return None
    # states: blank, t0, blank, t1, ..., blank  (2S+1)
    ext = [blank]
    for t in tokens:
        ext += [t, blank]
    N = len(ext)
    NEG = -1e30
    dp = np.full((T, N), NEG)
    bp = np.zeros((T, N), dtype=np.int8)  # 0 stay, 1 from n-1, 2 from n-2
    dp[0, 0] = em[0, ext[0]]
    dp[0, 1] = em[0, ext[1]]
    for t in range(1, T):
        prev = dp[t - 1]
        stay = prev
        one = np.concatenate(([NEG], prev[:-1]))
        two = np.concatenate(([NEG, NEG], prev[:-2]))
        # skipping a blank is allowed only between different tokens
        ext_a = np.array(ext)
        can_skip = np.zeros(N, dtype=bool)
        can_skip[2:] = (ext_a[2:] != blank) & (ext_a[2:] != ext_a[:-2])
        two = np.where(can_skip, two, NEG)
        best = np.maximum(stay, np.maximum(one, two))
        bp[t] = np.where(best == stay, 0, np.where(best == one, 1, 2))
        dp[t] = best + em[t, ext_a]
    end = N - 1 if dp[T - 1, N - 1] >= dp[T - 1, N - 2] else N - 2
    if dp[T - 1, end] <= NEG / 2:
        return None
    path = [0] * T
    n = end
    for t in range(T - 1, -1, -1):
        path[t] = n
        n -= int(bp[t, n])
    spans = [[None, None] for _ in range(S)]
    for t, n in enumerate(path):
        if n % 2 == 1:
            k = n // 2
            if spans[k][0] is None:
                spans[k][0] = t
            spans[k][1] = t
    return [tuple(s) for s in spans]


def chunks(words):
    """Group words into runs of up to MAX_CHUNK s, breaking at Whisper gaps."""
    out, cur = [], []
    for i, w in enumerate(words):
        if cur:
            gap = float(w["start"]) - float(words[cur[-1]]["end"])
            length = float(w["end"]) - float(words[cur[0]]["start"])
            if (gap > BREAK_GAP and length > 8.0) or length > MAX_CHUNK or gap > 3.0:
                out.append(cur)
                cur = []
        cur.append(i)
    if cur:
        out.append(cur)
    return out


def align(words, audio, progress=None):
    """Return a copy of `words` with aligned start/end (Whisper's kept as
    whisper_start / whisper_end). Words with no letters (numbers) and chunks
    that can't be aligned keep Whisper's times, marked aligned=False."""
    _, _, vocab = _load()
    sep = vocab.get("|", 4)
    out = [dict(w, whisper_start=w["start"], whisper_end=w["end"], aligned=False) for w in words]
    total = len(audio) / RATE
    groups = chunks(words)
    for g_i, idx in enumerate(groups):
        a = max(0.0, float(words[idx[0]]["start"]) - MARGIN)
        b = min(total, float(words[idx[-1]]["end"]) + MARGIN)
        clip = audio[int(a * RATE): int(b * RATE)]
        if len(clip) < RATE * 0.2:
            continue
        em = emissions(clip)
        toks, owner = [], []
        for i in idx:
            L = letters(words[i]["text"])
            if not L:
                continue
            if toks:
                toks.append(sep)
                owner.append(None)
            for ch in L:
                if ch in vocab:
                    toks.append(vocab[ch])
                    owner.append(i)
        spans = ctc_align(em, toks, blank=vocab.get("<pad>", 0))
        if spans is None:
            continue
        frame = (b - a) / em.shape[0]
        first, last = {}, {}
        for (f0, f1), i in zip(spans, owner):
            if i is None or f0 is None:
                continue
            first.setdefault(i, f0)
            last[i] = f1
        for i in first:
            out[i]["start"] = round(a + first[i] * frame, 3)
            out[i]["a_end"] = round(a + (last[i] + 1) * frame, 3)
            out[i]["aligned"] = True
        if progress:
            progress(g_i + 1, len(groups))
    # The model marks where each word's letters are heard, so starts are good,
    # but its ends are too short. Give each word Whisper's length (at least the
    # aligned span), never running into the next word.
    for k, w in enumerate(out):
        if not w["aligned"]:
            continue
        dur = max(float(w["whisper_end"]) - float(w["whisper_start"]), w["a_end"] - w["start"])
        end = w["start"] + dur
        nxt = next((x for x in out[k + 1:] if x["aligned"]), None)
        if nxt is not None:
            end = min(end, max(w["a_end"], float(nxt["start"]) - 0.01))
        w["end"] = round(end, 3)
    return out
