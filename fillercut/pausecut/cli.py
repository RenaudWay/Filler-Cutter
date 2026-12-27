"""python -m fillercut.pausecut find | show | set | choose

  find    report/words.json --audio "<timeline>.wav" -o report/pauses.json
  show    report/pauses.json                 list the pauses for the saved settings
  set     report/pauses.json --preset tighter | --over 1.5 --keep-frames 12
  choose  report/pauses.json --keep 3 5 --trim 2   (row numbers from show)

The filler cut then trims them with: cut ... --pauses report/pauses.json
(fillercut cut --pauses, used by Export).
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from . import core as P


def _settings_args(ap, with_fps=True):
    ap.add_argument("--preset", choices=["natural", "tighter", "custom"])
    ap.add_argument("--over", type=float, help="seconds: only pauses longer than this are listed (1-8)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--keep-frames", type=int, help="frames kept of each listed pause (0-125 at 25 fps)")
    g.add_argument("--keep", type=float, help="seconds kept of each listed pause (0-5)")
    b = ap.add_mutually_exclusive_group()
    b.add_argument("--between", dest="between", action="store_true", default=None,
                   help="list pauses where the speaker changes (default)")
    b.add_argument("--no-between", dest="between", action="store_false",
                   help="keep every pause where the speaker changes")
    if with_fps:
        ap.add_argument("--fps", type=float, help="project frame rate (default 25)")


def _apply_settings(base, a):
    return P.settings_from(base, preset=a.preset, over=a.over, keep_frames=a.keep_frames,
                           keep_seconds=a.keep, fps=getattr(a, "fps", None), between=a.between)


def _fmt(t):
    m, s = divmod(t, 60)
    return f"{int(m):02d}:{s:04.1f}"


def _summary(doc, rows):
    s = doc["settings"]
    trim = [r for r in rows if r["choice"] != "keep"]
    saved = sum(r["len"] - r["result"] for r in trim)
    kf = s["keep_frames"]
    return (f"{len(rows)} long pauses ({s['preset']}: over {s['over']:.1f} s, keep {kf / s['fps']:.2f} s = {kf} fr"
            f"{'' if s['between'] else ', not between speakers'}), "
            f"{len(trim)} trimmed, {len(rows) - len(trim)} kept whole, saves {saved:.1f} s")


def cmd_find(a):
    from .find import find_pauses
    over = {k: v for k, v in dict(preset=a.preset, over=a.over, keep_frames=a.keep_frames,
                                  keep_seconds=a.keep, fps=a.fps, between=a.between).items() if v is not None}
    doc = find_pauses(a.words, a.audio, a.output, a.clips, over)
    rows = P.listed(doc)
    print(f"{len(doc['candidates'])} gaps of {P.MIN_LISTED:.0f} s or more, "
          f"{len(doc['skipped'])} left alone (sound but no words)")
    print(_summary(doc, rows), "->", a.output)
    if a.csv:
        _write_csv(rows, a.csv)
    if not a.audio:
        print("note: no --audio, so pauses come from word timings only", file=sys.stderr)
    return 0


def _write_csv(rows, path):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["n", "id", "time", "who", "pause_s", "after_trim_s", "choice", "before", "after"])
        for r in rows:
            who = r["who_before"] or ""
            if r["between"]:
                who = f"{r['who_before']} > {r['who_after']}"
            w.writerow([r["n"], r["id"], _fmt(r["start"]), who, r["len"], r["result"], r["choice"],
                        r["before"], r["after"]])


def cmd_show(a):
    doc = P.load_doc(a.pauses)
    rows = P.listed(doc)
    for r in rows:
        who = f"{r['who_before']} > {r['who_after']}" if r["between"] else (r["who_before"] or "")
        mark = "keep whole" if r["choice"] == "keep" else f"{r['len']:.1f} -> {r['result']:.1f} s"
        print(f"{r['n']:3d}  {_fmt(r['start'])}  {who:14.14s}  {mark:16s}  ...{r['before'][-40:]} || {r['after'][:40]}")
    print(_summary(doc, rows))
    if a.csv:
        _write_csv(rows, a.csv)
    return 0


def cmd_set(a):
    doc = P.load_doc(a.pauses)
    doc["settings"] = _apply_settings(doc.get("settings"), a)
    P.save_doc(doc, a.pauses)
    print(_summary(doc, P.listed(doc)))
    return 0


def _ids(doc, refs):
    rows = P.listed(doc)
    by_n = {str(r["n"]): r["id"] for r in rows}
    ids = {c["id"] for c in doc["candidates"]}
    out = []
    for ref in refs:
        if ref in by_n:
            out.append(by_n[ref])
        elif ref in ids:
            out.append(ref)
        else:
            raise P.PauseError(f"No listed pause {ref}. Run show to see the numbers.")
    return out


def cmd_choose(a):
    doc = P.load_doc(a.pauses)
    rows = P.listed(doc)
    keep = _ids(doc, a.keep or [])
    trim = _ids(doc, a.trim or [])
    if a.all == "keep":
        keep += [r["id"] for r in rows]
    elif a.all == "trim":
        trim += [r["id"] for r in rows]
    if a.only:
        doc["choices"] = {}
    P.set_choices(doc, keep, trim)
    P.save_doc(doc, a.pauses)
    print(_summary(doc, P.listed(doc)))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="python -m fillercut.pausecut", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("find", help="find long pauses")
    f.add_argument("words")
    f.add_argument("--audio", nargs="+", help="the timeline WAV the transcript came from (two files with two mics)")
    f.add_argument("-o", "--output", required=True)
    f.add_argument("--clips", help="folder for review clips (e.g. review/clips)")
    f.add_argument("--csv")
    _settings_args(f)
    f.set_defaults(fn=cmd_find)
    s = sub.add_parser("show", help="list pauses for the saved settings")
    s.add_argument("pauses"); s.add_argument("--csv")
    s.set_defaults(fn=cmd_show)
    t = sub.add_parser("set", help="change settings")
    t.add_argument("pauses")
    _settings_args(t)
    t.set_defaults(fn=cmd_set)
    c = sub.add_parser("choose", help="keep some pauses whole")
    c.add_argument("pauses")
    c.add_argument("--keep", nargs="*", help="row numbers (or ids) to keep whole")
    c.add_argument("--trim", nargs="*", help="row numbers (or ids) to trim")
    c.add_argument("--all", choices=["keep", "trim"])
    c.add_argument("--only", action="store_true", help="forget earlier choices first")
    c.set_defaults(fn=cmd_choose)
    return ap


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        return a.fn(a)
    except P.PauseError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
