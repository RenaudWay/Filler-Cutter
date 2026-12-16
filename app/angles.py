"""Angle switching for the app: the panel's choices -> the add-on's angles.json,
then plan (and, for MAKE, apply) on the interview's latest cut file.

Never overwrites: the new file is "<cut> (angles).fcpxml", then "(angles 2)", ...
Reads the mic files from the source media (the media drive must be plugged in)."""
import json
import os
import re
from pathlib import Path

from fillercut.anglecut import apply as AP
from fillercut.anglecut.cli import availability
from fillercut.anglecut.levels import frame_levels
from fillercut.anglecut.planner import DEFAULTS, Person, plan
from fillercut.anglecut.timeutil import timecode
from fillercut.anglecut.xmlmodel import FcpxmlError, find_jump_cuts, load

from .folders import find_project
from .tools import tool_path

ROLES = ["Host", "Guest", "Guest close-up", "Host close-up", "Two-shot", "Not used"]
CUT = re.compile(r"\(fillers cut v(\d+)\)\.fcpxml$", re.I)
PACING = {"min_shot": 2.0, "cutaway_min": 3.0, "cutaway_max": 5.0, "cutaway_after": 6.0, "lead_frames": 2}


class AnglesError(Exception):
    pass


def latest_cut(folder):
    found = [(int(m.group(1)), p) for p in Path(folder).iterdir() if (m := CUT.search(p.name))]
    return max(found)[1] if found else None


def describe(cut) -> dict:
    project = load(str(cut))
    seen, angles = set(), []
    for mc in project.multicams.values():
        for a in mc.angles.values():
            if a.name in seen:
                continue
            seen.add(a.name)
            files = sorted({os.path.splitext(os.path.basename(i.path))[0] for i in a.items if i.path})
            angles.append({"name": a.name, "video": any(i.has_video for i in a.items),
                           "audio": any(i.has_audio for i in a.items), "files": files})
    return {"cut": Path(cut).name, "angles": angles,
            "mics": [a["name"] for a in angles if a["audio"]]}


def guess(desc) -> dict:
    roles, owner, left = {}, {}, ["Host", "Guest", "Two-shot"]
    for a in desc["angles"]:
        if not a["video"]:
            continue
        files = tuple(a["files"])
        if files and owner.get(files) in ("Host", "Guest"):
            roles[a["name"]] = owner[files] + " close-up"   # same camera, another framing
        else:
            roles[a["name"]] = left.pop(0) if left else "Not used"
            owner.setdefault(files, roles[a["name"]])
    only_audio = [a["name"] for a in desc["angles"] if a["audio"] and not a["video"]]
    if len(only_audio) >= 2:
        mics = {"Host": only_audio[0], "Guest": only_audio[1]}
    else:
        own = lambda role: next((n for n, r in roles.items() if r == role and n in desc["mics"]), "")  # noqa: E731
        mics = {"Host": own("Host"), "Guest": own("Guest")}
    return {"roles": roles, "mics": mics, "mode": "variety",
            "cover": {"closeup": True, "wide": True, "listener": False},
            "open_wide": True, "both_wide": True, "ignore_short": True, **PACING}


def _first(roles, role):
    return next((a for a, r in roles.items() if r == role), None)


def to_config(c) -> dict:
    roles = c.get("roles") or {}
    host, guest = _first(roles, "Host"), _first(roles, "Guest")
    wide = _first(roles, "Two-shot")
    if not host:
        raise AnglesError("Choose which angle shows the Host")
    cover = c.get("cover") or {}
    mics = c.get("mics") or {}

    def extra(close_role):
        out = []
        close = _first(roles, close_role)
        if cover.get("closeup") and close:
            out.append(close)
        if cover.get("wide") and wide:
            out.append(wide)
        return out

    people = [("Host", host, "Host close-up")]
    if guest and mics.get("Guest"):
        people.append(("Guest", guest, "Guest close-up"))
    cfg_people = []
    for name, angle, close_role in people:
        e = extra(close_role)
        cfg_people.append({"name": name, "angle": angle,
                           "mic": {"angle": mics.get(name) or angle, "channel": None},
                           "cover": list(e), "variety": list(e)})
    mode = c.get("mode", "variety")
    if mode not in ("speaker", "variety", "cover_only"):
        raise AnglesError("How to cut: speaker, variety or cover_only")
    settings = dict(DEFAULTS)
    settings.update({
        "mode": mode, "open_wide": bool(c.get("open_wide")),
        "overlap_wide": DEFAULTS["overlap_wide"] if c.get("both_wide") else 1e6,
        "min_turn": 1.0 if c.get("ignore_short") else 0.3,
        "cover_order": ["reverse", "wide", "other"] if cover.get("listener") else ["wide"],
    })
    for k, v in PACING.items():
        settings[k] = type(v)(c.get(k, v))
    if settings["cutaway_max"] < settings["cutaway_min"]:
        settings["cutaway_max"] = settings["cutaway_min"]
    return {"people": cfg_people, "wide": wide, "settings": settings}


def source(folder):
    """What angle switching works on: the newest filler cut, else the original project."""
    folder = Path(folder)
    cut = latest_cut(folder)
    if cut is not None:
        return cut
    found = find_project(folder)
    return found[0] if found else None


def next_name(src, folder=None) -> Path:
    """"<project> (angles).fcpxml" in the interview folder, then "(angles 2)", ... never overwriting.
    A .fcpxmld bundle (or the Info.fcpxml inside it) is named after the bundle."""
    src = Path(src)
    if src.name == "Info.fcpxml" and src.parent.suffix.lower() == ".fcpxmld":
        src = src.parent
    folder = Path(folder) if folder is not None else src.parent
    n = 1
    while True:
        out = folder / f"{src.stem} (angles{'' if n == 1 else f' {n}'}).fcpxml"
        if not out.exists():
            return out
        n += 1


def _use_file(folder):
    return Path(folder) / "report" / "angles use.json"


def uses_angles(folder) -> bool:
    """Whether Export includes angle switching for this interview (set on the angles page)."""
    try:
        return bool(json.loads(_use_file(folder).read_text()).get("use"))
    except (OSError, ValueError):
        return False


def use_choice(folder):
    """True: Use in export; False: Leave out of export; None: neither pressed yet."""
    try:
        v = json.loads(_use_file(folder).read_text()).get("use")
    except (OSError, ValueError):
        return None
    return None if v is None else bool(v)


def set_use(folder, on: bool):
    f = _use_file(folder)
    f.parent.mkdir(exist_ok=True)
    f.write_text(json.dumps({"use": bool(on)}))


def _check_media(project, mic_angles):
    for mc in project.multicams.values():
        for name in mic_angles:
            a = mc.angles.get(name)
            for it in (a.items if a else []):
                if it.path and not os.path.exists(it.path):
                    raise AnglesError(f"Can't find the mic file {os.path.basename(it.path)}. "
                                      f"Is the media drive plugged in? ({os.path.dirname(it.path)})")


def run(folder, choices, make: bool, src=None) -> dict:
    folder = Path(folder)
    cut = Path(src) if src else source(folder)
    if cut is None:
        raise AnglesError("No Final Cut project in this folder.")
    cfg = to_config(choices)
    report = folder / "report"
    report.mkdir(exist_ok=True)
    (report / "angles choices.json").write_text(json.dumps(choices, indent=1))
    (report / "angles.json").write_text(json.dumps(cfg, indent=1))
    try:
        project = load(str(cut))
        names = {a for mc in project.multicams.values() for a in mc.angles}
        people = [Person(p["name"], p["angle"], p["cover"], p["variety"]) for p in cfg["people"]]
        for a in [p.angle for p in people] + [m["mic"]["angle"] for m in cfg["people"]] + \
                ([cfg["wide"]] if cfg["wide"] else []):
            if a not in names:
                raise AnglesError(f"Angle '{a}' isn't in this multicam")
        _check_media(project, [m["mic"]["angle"] for m in cfg["people"]])
        os.environ["PATH"] = tool_path()  # finds ffmpeg when the app started from the Dock
        levels = {}
        if len(people) > 1:
            levels = {p.name: frame_levels(project, m["mic"]) for p, m in zip(people, cfg["people"])}
        avail, switchable = availability(project)
        cuts = [int(c / project.frame) for c in find_jump_cuts(project)]
        shots, results = plan(levels, people, cfg["wide"], avail, switchable, cuts,
                              float(project.fps), cfg["settings"])
    except FcpxmlError as e:
        raise AnglesError(str(e)) from e
    f = project.frame
    out_shots = [{"start": s.start, "end": s.end, "angle": s.angle, "reason": s.reason,
                  "tc": timecode(s.start * f, project.fps),
                  "seconds": round(float((s.end - s.start) * f), 2)} for s in shots]
    jumps = [{"frame": r.frame, "tc": timecode(r.frame * f, project.fps), "result": r.status}
             for r in results]
    left = [j for j in jumps if j["result"].startswith(("uncovered", "jump on"))]
    real = [s for s in out_shots if s["angle"]]
    summary = (f"{len(real)} shots, {len(jumps)} jump cuts, "
               + ("all hidden by an angle change" if not left else f"{len(left)} still showing"))
    data = {"cut": cut.name, "shots": out_shots, "jump_cuts": jumps, "summary": summary,
            "warnings": list(project.warnings)}
    (report / "shots (angles).json").write_text(json.dumps(data, indent=1))
    if make:
        out = next_name(cut, folder)
        AP.apply_shots(project, out_shots)
        for proj in project.tree.getroot().iter("project"):
            proj.set("name", out.stem)
        AP.save(project, str(out), name_suffix="")
        data["file"] = str(out)
    return data
