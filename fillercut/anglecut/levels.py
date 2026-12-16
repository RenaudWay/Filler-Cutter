"""Loudness of each person's mic, one value per timeline frame.

Audio is read straight from the multicam's source files with ffmpeg (so it
works on a timeline the filler cutter has already cut), or from a WAV that
lines up with the timeline (an FCP roles export).
"""
from __future__ import annotations

import math
import shutil
import subprocess
from fractions import Fraction

from .xmlmodel import FcpxmlError, Project

SILENT_DB = -120.0
RATE = 16000
HOP = Fraction(1, 100)          # 10 ms analysis hop
HOP_SAMPLES = RATE // 100

_cache: dict[tuple, list[float]] = {}


def _ffmpeg_cmd(path: str, stream: int, channel: int | None) -> list[str]:
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", path, "-map", f"0:a:{stream}"]
    if channel is not None:
        cmd += ["-af", f"pan=mono|c0=c{channel - 1}"]
    cmd += ["-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"]
    return cmd


def read_envelope(path: str, stream: int = 0, channel: int | None = None) -> list[float]:
    """Mean power (0..1) of each 10 ms hop of one audio channel of a file."""
    key = (path, stream, channel)
    if key in _cache:
        return _cache[key]
    if shutil.which("ffmpeg") is None:
        raise FcpxmlError("ffmpeg isn't installed. On the Mac: brew install ffmpeg")
    import numpy as np  # installed with faster-whisper

    proc = subprocess.Popen(_ffmpeg_cmd(path, stream, channel), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
    powers: list[float] = []
    leftover = b""
    chunk_bytes = HOP_SAMPLES * 2 * 1000  # 10 s per read
    while True:
        data = proc.stdout.read(chunk_bytes)
        if not data:
            break
        data = leftover + data
        usable = len(data) - len(data) % (HOP_SAMPLES * 2)
        leftover = data[usable:]
        if usable:
            s = np.frombuffer(data[:usable], dtype="<i2").astype(np.float64) / 32768.0
            powers.extend((s.reshape(-1, HOP_SAMPLES) ** 2).mean(axis=1).tolist())
    err = proc.stderr.read().decode(errors="replace")
    if proc.wait() != 0:
        raise FcpxmlError(f"ffmpeg couldn't read audio from {path}: {err.strip()[:300]}")
    _cache[key] = powers
    return powers


def _prefix(powers: list[float]) -> list[float]:
    out = [0.0]
    acc = 0.0
    for p in powers:
        acc += p
        out.append(acc)
    return out


def _db(mean_power: float) -> float:
    if mean_power <= 1e-12:
        return SILENT_DB
    return max(SILENT_DB, 10.0 * math.log10(mean_power))


class _Env:
    def __init__(self, powers: list[float]):
        self.n = len(powers)
        self.cum = _prefix(powers)

    def level(self, t0: Fraction, t1: Fraction) -> float:
        a = max(0, int(t0 / HOP))
        b = min(self.n, max(a + 1, int(math.ceil(t1 / HOP))))
        if a >= self.n or b <= a:
            return SILENT_DB
        return _db((self.cum[b] - self.cum[a]) / (b - a))


def frame_levels(project: Project, mic: dict, reader=read_envelope) -> list[float]:
    """dBFS of one mic for every timeline frame (SILENT_DB where it has no audio).

    mic: {"angle": "Zoom", "channel": 1, "stream": 0} reads the multicam source, or
         {"file": "/path/Wayne.wav", "channel": 1} reads a timeline-aligned WAV.
    """
    n = project.total_frames
    f = project.frame
    out = [SILENT_DB] * n
    stream = int(mic.get("stream", 0))
    channel = mic.get("channel")
    channel = int(channel) if channel not in (None, "", "mix") else None

    if mic.get("file"):
        env = _Env(reader(mic["file"], stream, channel))
        for k in range(n):
            out[k] = env.level(k * f, (k + 1) * f)
        return out

    angle_name = mic.get("angle")
    envs: dict[str, _Env] = {}
    missing = set()
    for p in project.mc_pieces():
        angle = p.multicam.angles.get(angle_name)
        if angle is None:
            missing.add(p.multicam.name)
            continue
        k0 = int(p.tl_start / f)
        k1 = min(n, int(p.tl_end / f))
        for k in range(k0, k1):
            mc_t = p.mc_time(k * f)
            item = angle.item_at(mc_t)
            if item is None or not item.has_audio or not item.path:
                continue
            env = envs.get(item.path)
            if env is None:
                env = envs[item.path] = _Env(reader(item.path, stream, channel))
            ft = item.file_time(mc_t)
            out[k] = env.level(ft, ft + f)
    if missing:
        project.warnings.append(
            f"Angle '{angle_name}' isn't in multicam {', '.join(sorted(missing))}; "
            "those parts count as silent for that mic.")
    return out
