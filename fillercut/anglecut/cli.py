"""python3 -m fillercut.anglecut setup | plan | apply"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys

from . import apply as applymod
from .levels import frame_levels
from .planner import DEFAULTS, Person, plan
from .timeutil import timecode
from .xmlmodel import FcpxmlError, Project, find_jump_cuts, load, video_angle_id


def _all_angle_names(project: Project) -> list[str]:
    names: list[str] = []
    for mc in project.multicams.values():
        for n in mc.angles:
            if n not in names:
                names.append(n)
    return names


def availability(project: Project) -> tuple[dict[str, list[bool]], list[bool]]:
    n, f = project.total_frames, project.frame
    names = _all_angle_names(project)
    avail = {a: [False] * n for a in names}
    switchable = [False] * n
    for p in project.mc_pieces():
        k0, k1 = int(p.tl_start / f), min(n, int(p.tl_end / f))
        for k in range(k0, k1):
            switchable[k] = True
            mc_t = p.mc_time(k * f + f / 2)
            for name, ang in p.multicam.angles.items():
                it = ang.item_at(mc_t)
                if it is not None and it.has_video:
                    avail[name][k] = True
    return avail, switchable


def cmd_setup(args) -> int:
    project = load(args.project)
    print(f"Project: {float(project.duration):.1f}s at {float(project.fps):g} fps, "
          f"{len(project.mc_pieces())} multicam clip(s) on the storyline, "
          f"{len(find_jump_cuts(project))} jump cut(s).")
    rows = []
    for mc in project.multicams.values():
        print(f"\nMulticam '{mc.name}':")
        for a in mc.angles.values():
            files = sorted({os.path.basename(i.path) for i in a.items if i.path})
            v = any(i.has_video for i in a.items)
            au = any(i.has_audio for i in a.items)
            kind = "video+audio" if v and au else ("video" if v else ("audio only" if au else "empty"))
            print(f"  - {a.name:<20} {kind:<12} {', '.join(files)[:80]}")
            rows.append((a.name, v, au))
    if os.path.exists(args.out) and not args.force:
        print(f"\n{args.out} already exists; not overwriting (use --force).")
        return 0
    cams = [r[0] for r in rows if r[1]]
    mics = [r[0] for r in rows if r[2]]
    people = []
    for i, cam in enumerate(cams[:2]):
        people.append({"name": f"Person {i + 1}", "angle": cam,
                       "mic": {"angle": cam if cam in mics else (mics[0] if mics else cam),
                               "channel": None},
                       "cover": []})
    cfg = {
        "_help": "Fill in: each person's name, the angle that shows them, where their mic is "
                 "(angle + channel number, or a timeline WAV as {\"file\": path}), optional cover "
                 "angles in order of preference, and the wide/third angle (or null).",
        "people": people,
        "wide": cams[2] if len(cams) > 2 else None,
        "settings": {k: v for k, v in DEFAULTS.items()},
    }
    with open(args.out, "w") as fh:
        json.dump(cfg, fh, indent=2)
    print(f"\nWrote a config template to {args.out}. Check the names and angles before planning.")
    return 0


def cmd_plan(args) -> int:
    project = load(args.project)
    with open(args.config) as fh:
        cfg = json.load(fh)
    fps = float(project.fps)
    names = _all_angle_names(project)
    people = [Person(p["name"], p["angle"], list(p.get("cover") or []), list(p.get("variety") or []))
              for p in cfg["people"]]
    wide = cfg.get("wide")
    for a in [p.angle for p in people] + ([wide] if wide else []) + \
            [c for p in people for c in p.cover + p.variety]:
        if a not in names:
            raise FcpxmlError(f"Angle '{a}' in the config isn't in the multicam. Angles: {names}")
    settings = dict(DEFAULTS)
    settings.update(cfg.get("settings") or {})
    for key in ("min_shot", "cover_len", "lead_frames"):
        val = getattr(args, key)
        if val is not None:
            settings[key] = val

    levels = {}
    if len(people) > 1:
        for p, raw in zip(people, cfg["people"]):
            mic = raw.get("mic") or {"angle": p.angle}
            print(f"Reading {p.name}'s mic...", file=sys.stderr)
            levels[p.name] = frame_levels(project, mic)
    avail, switchable = availability(project)
    cuts = [int(c / project.frame) for c in find_jump_cuts(project)]
    shots, cut_results = plan(levels, people, wide, avail, switchable, cuts, fps, settings)

    f = project.frame
    data = {
        "project": os.path.abspath(project.path),
        "fps": str(project.fps),
        "shots": [{"start": s.start, "end": s.end, "angle": s.angle, "reason": s.reason,
                   "tc_start": timecode(s.start * f, project.fps),
                   "seconds": round(float((s.end - s.start) * f), 2)} for s in shots],
        "jump_cuts": [{"frame": r.frame, "tc": timecode(r.frame * f, project.fps),
                       "result": r.status} for r in cut_results],
        "warnings": project.warnings,
    }
    with open(args.out, "w") as fh:
        json.dump(data, fh, indent=2)
    if args.csv:
        with open(args.csv, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["timecode", "seconds", "angle", "reason"])
            for s in data["shots"]:
                w.writerow([s["tc_start"], s["seconds"], s["angle"], s["reason"]])
            w.writerow([])
            w.writerow(["jump cut", "", "result", ""])
            for c in data["jump_cuts"]:
                w.writerow([c["tc"], "", c["result"], ""])
    real = [s for s in shots if s.angle]
    covered = sum(1 for r in cut_results if r.status.startswith(("cover", "speaker switch",
                                                                  "already")))
    print(f"{len(real)} shots, {len(cut_results)} jump cuts ({covered} hidden by an angle change).")
    for wmsg in project.warnings:
        print("Warning:", wmsg)
    for r in cut_results:
        if r.status.startswith(("uncovered", "jump on")):
            print(f"  Still a jump cut at {timecode(r.frame * f, project.fps)}: {r.status}")
    min_cover = round(settings["min_cover"] * fps)
    for s in shots:
        if s.angle and s.end - s.start < min_cover:
            print(f"  Very short shot ({float((s.end - s.start) * f):.2f}s) at "
                  f"{timecode(s.start * f, project.fps)} on {s.angle}: two cuts close together.")
    return 0


def cmd_apply(args) -> int:
    project = load(args.project)
    with open(args.shots) as fh:
        data = json.load(fh)
    stats = applymod.apply_shots(project, data["shots"])
    out = args.out or os.path.splitext(project.path)[0] + " (angles).fcpxml"
    applymod.save(project, out)
    print(f"Wrote {out}: {stats['clips_out']} multicam clips ({stats['splits']} angle splits).")
    return 0


def cmd_angles(args) -> int:
    """Print the video angle of each multicam clip (handy for checking results)."""
    project = load(args.project)
    for p in project.mc_pieces():
        aid = video_angle_id(p.elem)
        a = p.multicam.angle_by_id(aid) if aid else None
        print(f"{timecode(p.tl_start, project.fps)}  {float(p.duration):6.2f}s  "
              f"{a.name if a else aid}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m fillercut.anglecut",
                                 description="Switch multicam angles to the person talking and "
                                             "hide jump cuts on another angle.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup", help="List the multicam angles and write a config template")
    s.add_argument("project")
    s.add_argument("-o", "--out", default="angles.json")
    s.add_argument("--force", action="store_true")
    s.set_defaults(func=cmd_setup)

    s = sub.add_parser("plan", help="Work out the shots and write shots.json / shots.csv")
    s.add_argument("project")
    s.add_argument("--config", required=True)
    s.add_argument("-o", "--out", default="shots.json")
    s.add_argument("--csv")
    s.add_argument("--min-shot", dest="min_shot", type=float)
    s.add_argument("--cover-len", dest="cover_len", type=float)
    s.add_argument("--lead", dest="lead_frames", type=int)
    s.set_defaults(func=cmd_plan)

    s = sub.add_parser("apply", help="Write a new FCPXML with the planned angles")
    s.add_argument("project")
    s.add_argument("shots")
    s.add_argument("-o", "--out")
    s.set_defaults(func=cmd_apply)

    s = sub.add_parser("angles", help="Show the video angle of each multicam clip")
    s.add_argument("project")
    s.set_defaults(func=cmd_angles)

    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except (FcpxmlError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
