"""SAVE CHOICES and MAKE FCP FILE. Both run the tested commands (speaker, who,
approve, force, cut), so the result is the same as doing it in the chat."""
import json
import os
import re
import time
from pathlib import Path

from fillercut import fcpxml as X

from .pipeline import run_tool

VERSION = re.compile(r"\(fillers cut v(\d+)\)\.fcpxml$", re.I)
SUMMARY = re.compile(r"(\d+) cuts, removed ([\d.]+)s \((\d+) frames\), (\d+) markers, "
                     r"(\d+) labelled false starts -> (.*)")


PAUSES = re.compile(r"^(\d+) long pauses? trimmed", re.M)  # 1.2: printed by cut --pauses


class ChoiceError(Exception):
    pass


def _nums(v, what):
    if not isinstance(v, list) or not all(isinstance(x, int) and not isinstance(x, bool) and x > 0 for x in v):
        raise ChoiceError(f"{what} must be a list of row numbers")
    return [str(x) for x in v]


def _run(tool, argv, log):
    code, out = tool([str(a) for a in argv], log)
    if code != 0:
        lines = [x for x in out.strip().splitlines() if x.strip()]
        raise ChoiceError("\n".join(lines[-3:]) or f"exit code {code}")
    return out


def save_choices(interview, choices: dict, tool=run_tool) -> None:
    interview = Path(interview)
    fillers = interview / "report" / "fillers.json"
    log = interview / "report" / "save.log"
    settings = choices.get("settings", [])
    for s in settings:
        if not isinstance(s.get("speaker"), str) or not s["speaker"].strip():
            raise ChoiceError("each setting needs a speaker name")
        try:
            frames = int(s["frames"])
        except (KeyError, TypeError, ValueError):
            raise ChoiceError("frames must be a number")
        if not 0 <= frames <= 25:
            raise ChoiceError("frames must be 0 to 25")
        s["frames"] = frames
    who = choices.get("who", {}) or {}
    for n, w in who.items():
        if not str(n).isdigit() or w not in ("Host", "Guest"):
            raise ChoiceError(f"who changes are row=Host or row=Guest, not {n}={w}")
    approve = _nums(choices.get("fs_cut", []), "false starts") + _nums(choices.get("dk_on", []), "Danish rows")
    cut, skip = _nums(choices.get("cut", []), "cut"), _nums(choices.get("dont_cut", []), "don't cut")

    for s in settings:
        _run(tool, ["speaker", s["speaker"].strip(), str(s["frames"]),
                    "--likely-ums" if s.get("likely") else "--no-likely-ums"], log)
    if who:
        _run(tool, ["who", fillers, *[f"{n}={w}" for n, w in sorted(who.items(), key=lambda x: int(x[0]))]], log)
    _run(tool, ["approve", fillers, *approve, "--only"], log)
    _run(tool, ["force", fillers, *cut, *(["--skip", *skip] if skip else []), "--only"], log)
    out = dict(choices, saved_at=time.strftime("%Y-%m-%d %H:%M:%S"))
    (interview / "choices.json").write_text(json.dumps(out, indent=1))


def next_version(interview) -> int:
    found = [int(m.group(1)) for p in Path(interview).iterdir() if (m := VERSION.search(p.name))]
    return max(found, default=0) + 1


def _reserve(interview):
    """Claim the next free version name by creating it exclusively, so two MAKEs
    at once can never get (or overwrite) the same file."""
    v = next_version(interview)
    while True:
        out = Path(interview) / f"{Path(interview).name} (fillers cut v{v}).fcpxml"
        try:
            os.close(os.open(out, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
            return v, out
        except FileExistsError:
            v += 1


def _set_aside_failed(out: Path):
    """A failed MAKE's file is renamed (never deleted), so its number is free again."""
    if not out.exists():
        return
    n, dest = 1, out.with_name(out.stem + " (failed).fcpxml")
    while dest.exists():
        n += 1
        dest = out.with_name(out.stem + f" (failed {n}).fcpxml")
    out.rename(dest)


def make_fcp(interview, project, host_as, guest_as, tool=run_tool, extra=()) -> dict:
    """extra: more cut arguments (1.2: ["--pauses", report/pauses.json] for the long pauses)."""
    interview, project = Path(interview), Path(project)
    v, out = _reserve(interview)
    name = out.stem
    who = ["--speaker", host_as] if guest_as is None else ["--host-as", host_as, "--guest-as", guest_as]
    try:
        text = _run(tool, ["cut", project, interview / "report" / "fillers.json", "-o", out,
                           "--name", name, *who, *extra], interview / "report" / "make.log")
        m, pz = None, None
        for line in text.splitlines():
            m = SUMMARY.search(line) or m
            pz = PAUSES.search(line) or pz
        if not m or not out.exists() or out.stat().st_size == 0:
            raise ChoiceError("The cut didn't say what it did, so the file can't be trusted.")
    except BaseException:
        _set_aside_failed(out)
        raise
    version = X.load(project).getroot().get("version")
    ok, msg = X.validate(out, version)
    from .folders import storyline_s
    new_len = storyline_s(X.load(out))
    return {"file": str(out), "name": name, "version": v, "cuts": int(m.group(1)),
            "saved_s": float(m.group(2)), "markers": int(m.group(4)), "labels": int(m.group(5)),
            "new_length_s": new_len, "valid": ok, "message": msg, "pauses": int(pz.group(1)) if pz else 0}
