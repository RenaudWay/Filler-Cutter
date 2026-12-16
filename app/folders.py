"""Step 1 of a job: check an interview folder, and Trim audio that runs past the
timeline. Wayne's exports are only read, never changed."""
import re
import shutil
import subprocess
import wave
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from pathlib import Path

from fillercut import fcpxml as X
from fillercut.timing import parse_time

from .tools import tool_path

OURS = re.compile(r"\(fillers cut v\d+\)|\(angles( \d+)?\)", re.I)  # files this app made
TRIMMED = " (trimmed)"
MIXED = "(mixed"
TOLERANCE_S = 0.5  # audio this much longer than the timeline is fine


@dataclass
class Problem:
    kind: str     # no_project, mp3, no_wav, mic_mismatch, no_host_guest_names, audio_long, gaps_only
    message: str  # one plain sentence, under the display
    key: str | None = None  # "trim" for audio_long
    display: str = ""       # the display's orange capitals


@dataclass
class Check:
    folder: Path
    mic: str | None
    project: Path | None = None
    wavs: list = field(default_factory=list)
    host_wav: Path | None = None
    guest_wav: Path | None = None
    host_name: str | None = None   # the person's name as the WAV was exported ("All Host" -> Host)
    guest_name: str | None = None
    fps: Fraction | None = None
    timeline_s: float | None = None
    audio_s: float | None = None
    version: str | None = None
    problems: list = field(default_factory=list)


def _problem(kind, message, display, key=None):
    return Problem(kind, message, key, display)


def storyline_s(tree) -> float:
    """Where the primary storyline ends, in seconds. Not the project's length:
    a connected clip above it (test 3's logo) can make the project, and FCP's
    WAV export, run far past it."""
    spine = X.find_spine(tree)
    ends = [parse_time(c.get("offset")) + parse_time(c.get("duration"))
            for c in (spine if spine is not None else []) if c.get("duration")]
    return float(max(ends)) if ends else float(X.sequence_info(tree)["duration"])


def _which(name):
    """A program, looked for in Homebrew's folders too (the Dock app's PATH leaves them out)."""
    return shutil.which(name, path=tool_path())


def find_project(folder: Path):
    """Wayne's exported project: a .fcpxmld bundle or .fcpxml, not one we made."""
    found = [p for p in sorted(folder.iterdir())
             if p.suffix.lower() in (".fcpxml", ".fcpxmld") and not OURS.search(p.name)
             and not p.name.startswith(".")]
    return found


def wav_seconds(path: Path):
    try:
        with wave.open(str(path)) as w:
            return w.getnframes() / w.getframerate()
    except (wave.Error, EOFError, OSError):
        pass
    ffprobe = _which("ffprobe")
    if not ffprobe:
        return None
    r = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=nw=1:nk=1", str(path)], capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


def _originals(folder: Path):
    """Wayne's WAVs (not our mixes or trimmed copies); each replaced by its
    trimmed copy once one exists."""
    out = []
    for p in sorted(folder.iterdir()):
        if p.suffix.lower() != ".wav" or p.name.startswith("."):
            continue
        if TRIMMED in p.stem or MIXED in p.stem.lower():  # "(mixed)", "(mixed 2)"…
            continue
        t = p.with_name(p.stem + TRIMMED + p.suffix)
        out.append(t if t.exists() else p)
    return out


def wav_person(path: Path) -> str:
    """The person a WAV belongs to, from its export name: the part after the last " - ",
    without FCP's "All " ("Way 2 - 3-4 - All Host.wav" -> "Host")."""
    name = path.stem.rsplit(" - ", 1)[-1].strip()
    if name.lower().startswith("all "):
        name = name[4:].strip()
    return name or path.stem


def _named(wavs, word):
    return [p for p in wavs if word in p.name.lower()]


def check_folder(folder, mic) -> Check:
    """mic: "mixed", "two" or None (not answered yet: lengths only)."""
    folder = Path(folder)
    c = Check(folder=folder, mic=mic)
    P = c.problems
    if any(p.suffix.lower() == ".mp3" for p in folder.iterdir()):
        P.append(_problem("mp3", "MP3 isn't used: its timing isn't exact. Export the audio as WAV from Final Cut Pro, then pick the folder again.",
                          "⚠ MP3 FOUND: EXPORT WAV"))
    projects = find_project(folder)
    if len(projects) == 1:
        c.project = projects[0]
        try:
            tree = X.load(c.project)
            info = X.sequence_info(tree)
            c.fps = 1 / info["frame"]
            c.timeline_s = storyline_s(tree)
            c.version = tree.getroot().get("version")
            try:
                X.check_spine(tree)
            except ValueError as e:
                P.append(_problem("gaps_only", str(e), "⚠ STORYLINE HOLDS ONLY GAPS"))
        except (ValueError, OSError, Exception) as e:  # unreadable XML
            if not any(p.kind == "gaps_only" for p in P):
                P.append(_problem("no_project", f"The project file can't be read ({e}). Export it from Final Cut Pro again.",
                                  "⚠ PROJECT FILE UNREADABLE"))
    elif not projects:
        P.append(_problem("no_project", "No Final Cut Pro project in this folder. Export it with File > Export XML into this folder, then pick it again.",
                          "⚠ NO FCP PROJECT"))
    else:
        P.append(_problem("no_project", f"There are {len(projects)} Final Cut Pro projects in this folder. Keep only the one to cut, then pick it again.",
                          "⚠ MORE THAN ONE PROJECT"))

    wavs = _originals(folder)
    c.wavs = wavs
    if not wavs:
        P.append(_problem("no_wav", "No WAV audio in this folder. Export it with File > Share > Export File (Audio Only, WAV), then pick the folder again.",
                          "⚠ NO WAV AUDIO"))
    elif mic == "mixed" and len(wavs) > 1:
        P.append(_problem("mic_mismatch", f"You chose Mixed mic, but there are {len(wavs)} WAVs here. Keep one, or choose Two mics.",
                          "⚠ MIXED MIC NEEDS ONE WAV"))
    elif mic == "two":
        if len(wavs) == 1:
            P.append(_problem("mic_mismatch", "You chose Two mics, but there's only one WAV here. Export each mic as its own file, or choose Mixed mic.",
                              "⚠ TWO MICS NEED TWO WAVS"))
        else:
            h, g = _named(wavs, "host"), _named(wavs, "guest")
            if len(h) == 1 and len(g) == 1 and h != g:
                c.host_wav, c.guest_wav = h[0], g[0]
                c.host_name, c.guest_name = wav_person(h[0]), wav_person(g[0])
            else:
                P.append(_problem("no_host_guest_names", "With two mics, one WAV must have Host in its name and the other Guest. Rename them, then pick the folder again.",
                                  "⚠ NAME THE WAVS HOST AND GUEST"))

    used = [p for p in (c.host_wav, c.guest_wav) if p] or (wavs if mic != "two" else [])
    lengths = [s for s in (wav_seconds(p) for p in used) if s is not None]
    if lengths:
        c.audio_s = max(lengths)
    if c.audio_s is not None and c.timeline_s is not None and c.audio_s > c.timeline_s + TOLERANCE_S:
        P.append(_problem("audio_long", "A connected clip may run past the end. Press Trim to make trimmed copies of the audio (your exports stay as they are).",
                          "⚠ AUDIO RUNS PAST THE TIMELINE", key="trim"))
    return c


def _trim_one(src: Path, seconds: float):
    dest = src.with_name(src.stem + TRIMMED + src.suffix)
    if dest.exists():
        return None
    try:
        with wave.open(str(src)) as r:
            n = int(round(seconds * r.getframerate()))
            with wave.open(str(dest), "wb") as w:
                w.setparams(r.getparams())
                left = n
                while left > 0:
                    chunk = r.readframes(min(left, 1 << 18))
                    if not chunk:
                        break
                    w.writeframes(chunk)
                    left -= len(chunk) // (r.getsampwidth() * r.getnchannels())
        return dest
    except wave.Error:
        if dest.exists() and dest.stat().st_size == 0:
            dest.rename(dest.with_name(dest.stem + " (failed).wav"))
    # formats `wave` can't read: ffmpeg, keeping the codec
    ffprobe, ffmpeg = _which("ffprobe"), _which("ffmpeg")
    codec = subprocess.run([ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries",
                            "stream=codec_name,sample_rate", "-of", "csv=p=0", str(src)],
                           capture_output=True, text=True).stdout.strip().split(",")
    rate = int(codec[1])
    subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-n", "-i", str(src), "-af",
                    f"atrim=end_sample={int(round(seconds * rate))}", "-c:a", codec[0], str(dest)],
                   check=True)
    return dest


def trim(check: Check) -> list:
    """Trimmed copies of the WAVs in use, cut to the timeline's length. Returns
    the new files (none if they already exist). Originals are never touched."""
    if check.timeline_s is None:
        return []
    src = [p for p in (check.host_wav, check.guest_wav) if p] or list(check.wavs)
    made = []
    for p in src:
        if TRIMMED in p.stem:
            continue
        s = wav_seconds(p)
        if s is not None and s > check.timeline_s + TOLERANCE_S:
            d = _trim_one(p, check.timeline_s)
            if d:
                made.append(d)
    return made


def as_dict(check: Check) -> dict:
    d = asdict(check)
    for k in ("folder", "project", "host_wav", "guest_wav"):
        d[k] = str(d[k]) if d[k] is not None else None
    d["wavs"] = [str(p) for p in check.wavs]
    d["fps"] = float(check.fps) if check.fps is not None else None
    d["name"] = check.folder.name
    return d
