"""Loudness of the timeline audio in 10 ms steps (dBFS), and review clips.

Reads the timeline WAV(s) the pipeline already made (the ones it transcribed).
With two mics, pass both files: a gap only counts as quiet when both are.
Plain PCM WAVs are read with Python's wave module, a piece at a time, so an
hour of audio never sits in memory whole. Anything else (float WAV, AIFF, m4a)
goes through ffmpeg.
"""
from __future__ import annotations

import shutil
import subprocess
import wave
from pathlib import Path

from .core import PauseError

HOP = 0.01
CLIP_RATE = 32000
PAD = 0.8     # s played before a pause (matches the um clips)
AFTER = 1.6   # s played after it, so the next words are heard
FF_RATE = 16000
CHUNK_S = 30  # seconds read at a time


def _np():
    try:
        import numpy as np
    except ImportError:  # pragma: no cover
        raise PauseError("numpy is missing. Use the tool's own Python (~/.venvs/fillercut/bin/python).")
    return np


def _pcm(raw: bytes, sw: int, ch: int):
    np = _np()
    if sw == 1:
        x = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128) / 128
    elif sw == 2:
        x = np.frombuffer(raw, "<i2").astype(np.float32) / 32768
    elif sw == 3:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3)
        v = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16))
        v = np.where(v >= 1 << 23, v - (1 << 24), v)
        x = v.astype(np.float32) / (1 << 23)
    elif sw == 4:
        x = np.frombuffer(raw, "<i4").astype(np.float32) / 2147483648
    else:
        raise wave.Error("odd sample width")
    if ch > 1:
        x = x[: len(x) // ch * ch].reshape(-1, ch).mean(axis=1)
    return x


def _is_pcm_wav(path) -> bool:
    try:
        with wave.open(str(path), "rb") as w:
            return w.getsampwidth() in (1, 2, 3, 4)
    except (wave.Error, EOFError, OSError):
        return False


def _ffmpeg():
    if shutil.which("ffmpeg") is None:
        raise PauseError("This audio file needs ffmpeg to read. On the Mac: brew install ffmpeg")


def _chunks(path, t0: float = 0.0, t1: float | None = None):
    """Yield (mono float32 samples, rate) a piece at a time, from t0 to t1 s."""
    np = _np()
    if _is_pcm_wav(path):
        with wave.open(str(path), "rb") as w:
            ch, sw, rate, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            a = min(n, max(0, int(t0 * rate)))
            b = n if t1 is None else min(n, max(a, int(t1 * rate)))
            w.setpos(a)
            left, step = b - a, CHUNK_S * rate
            while left > 0:
                k = min(step, left)
                raw = w.readframes(k)
                if not raw:
                    break
                yield _pcm(raw, sw, ch), rate
                left -= k
        return
    _ffmpeg()
    args = ["ffmpeg", "-v", "error", "-nostdin"]
    if t0 > 0:
        args += ["-ss", f"{t0:.3f}"]
    args += ["-i", str(path)]
    if t1 is not None:
        args += ["-t", f"{max(0.0, t1 - t0):.3f}"]
    args += ["-ac", "1", "-ar", str(FF_RATE), "-f", "f32le", "-"]
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    size = CHUNK_S * FF_RATE * 4
    got = False
    while True:
        raw = p.stdout.read(size)
        if not raw:
            break
        got = True
        yield np.frombuffer(raw[: len(raw) // 4 * 4], "<f4").astype(np.float32), FF_RATE
    err = p.stderr.read().decode(errors="replace").strip()
    if p.wait() != 0 and not got:
        raise PauseError(f"Couldn't read {Path(path).name}: {err[:200]}")


def read_mono(path, t0: float = 0.0, t1: float | None = None):
    """(float samples -1..1, mono, sample rate) for t0..t1 s of one file."""
    np = _np()
    parts, rate = [], None
    for x, r in _chunks(path, t0, t1):
        parts.append(x)
        rate = r
    if rate is None:
        rate = FF_RATE
        try:
            with wave.open(str(path), "rb") as w:
                rate = w.getframerate()
        except (wave.Error, EOFError, OSError):
            pass
    return (np.concatenate(parts) if parts else np.zeros(0, np.float32)), rate


def _paths(paths):
    if isinstance(paths, (str, Path)):
        paths = [paths]
    paths = [Path(p) for p in paths]
    if not paths:
        raise PauseError("No audio file given.")
    for p in paths:
        if not p.is_file():
            raise PauseError(f"Can't find the audio file {p.name}.")
    return paths


def _envelope_one(path, hop: float):
    np = _np()
    out, carry, rate = [], None, None
    for x, r in _chunks(path):
        rate = r
        if carry is not None and len(carry):
            x = np.concatenate([carry, x])
        n = int(round(r * hop))
        m = len(x) // n
        if m:
            p = (x[: m * n].astype(np.float64) ** 2).reshape(m, n).mean(axis=1)
            out.append(10 * np.log10(np.maximum(p, 1e-12)))
        carry = x[m * n:]
    return np.concatenate(out) if out else np.zeros(0)


def envelope_db(paths, hop: float = HOP) -> list[float]:
    """Level of each 10 ms hop in dBFS (RMS). With several files (one per
    mic) each hop takes the loudest, so a gap is quiet only if every mic is."""
    np = _np()
    envs = [_envelope_one(p, hop) for p in _paths(paths)]
    n = max(len(e) for e in envs)
    full = [np.concatenate([e, np.full(n - len(e), -120.0)]) for e in envs]
    return np.max(np.vstack(full), axis=0).round(2).tolist()


def _resample(np, seg, rate):
    if rate == CLIP_RATE or not len(seg):
        return seg
    idx = np.arange(0, len(seg), rate / CLIP_RATE)
    return np.interp(idx, np.arange(len(seg)), seg)


def write_clips(rows: list[dict], audio, out_dir, prefix: str = "pause") -> dict:
    """One WAV per pause, from PAD before it to AFTER after it, 32 kHz 16-bit
    mono, like the um clips (several mic files are mixed). Returns
    {id: {"file", "clip_start"}}; the page plays "Before" as is and "After"
    with the cut skipped, live, so the faders change it straight away."""
    np = _np()
    paths = _paths(audio)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    made = {}
    for r in rows:
        t0 = max(0.0, r["start"] - PAD)
        t1 = r["end"] + AFTER
        segs = [_resample(np, *read_mono(p, t0, t1)) for p in paths]
        n = max(len(s) for s in segs)
        seg = sum(np.concatenate([s, np.zeros(n - len(s))]) for s in segs)
        if len(paths) > 1:
            seg = seg / len(paths) * 1.4  # mixed mics: keep it about as loud as one
        pcm = (np.clip(seg, -1, 1) * 32767).astype("<i2").tobytes()
        name = f"{prefix} {r['id']}.wav"
        tmp = out_dir / (name + ".tmp")
        with wave.open(str(tmp), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(CLIP_RATE)
            w.writeframes(pcm)
        tmp.replace(out_dir / name)
        made[r["id"]] = {"file": name, "clip_start": round(t0, 3)}
    return made
