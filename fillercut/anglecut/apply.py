"""Write the shot plan into a new FCPXML: split mc-clips at angle changes and
set the video angle of each piece. Audio angle settings are left as they are."""
from __future__ import annotations

import copy
import os
import xml.etree.ElementTree as ET
from fractions import Fraction

from .timeutil import format_time, parse_time
from .xmlmodel import Piece, Project

RANGED = ("keyword", "rating", "analysis-marker")
POINT = ("marker", "chapter-marker")


def _set_video_angle(clip: ET.Element, angle_id: str) -> None:
    srcs = clip.findall("mc-source")
    video = [s for s in srcs if s.get("srcEnable") == "video"]
    every = [s for s in srcs if s.get("srcEnable") == "all"]
    if video:
        for s in video:
            s.set("angleID", angle_id)
        return
    if every:
        s = every[0]
        if s.get("angleID") == angle_id:
            return
        s.set("srcEnable", "audio")  # keep its audio exactly as it was
        new = ET.Element("mc-source", {"angleID": angle_id, "srcEnable": "video"})
        clip.insert(list(clip).index(s) + 1, new)
        return
    # No video source yet (audio-only selection): add one after the last mc-source.
    pos = (list(clip).index(srcs[-1]) + 1) if srcs else 0
    clip.insert(pos, ET.Element("mc-source", {"angleID": angle_id, "srcEnable": "video"}))


def _split_piece(p: Piece, ranges: list[tuple[Fraction, Fraction, str | None]],
                 tc_start: Fraction) -> list[ET.Element]:
    """ranges: (tl_start, tl_end, angle_name) covering the piece in order."""
    el = p.elem
    a_start = el.get("audioStart")
    a_dur = el.get("audioDuration")
    a0 = parse_time(a_start) if a_start else None
    a1 = (a0 + parse_time(a_dur)) if a_start and a_dur else None
    out = []
    for i, (t0, t1, angle_name) in enumerate(ranges):
        src0 = p.src_start + (t0 - p.tl_start)
        src1 = src0 + (t1 - t0)
        new = ET.Element(el.tag, dict(el.attrib))
        new.text, new.tail = el.text, el.tail
        new.set("offset", format_time(tc_start + t0))
        new.set("start", format_time(src0))
        new.set("duration", format_time(t1 - t0))
        if len(ranges) > 1:
            # J/L split edits stay on the outer edges only.
            ja = a0 if (i == 0 and a0 is not None) else src0
            jb = a1 if (i == len(ranges) - 1 and a1 is not None) else src1
            if ja != src0 or jb != src1:
                new.set("audioStart", format_time(ja))
                new.set("audioDuration", format_time(jb - ja))
            else:
                new.attrib.pop("audioStart", None)
                new.attrib.pop("audioDuration", None)
        last = i == len(ranges) - 1
        for child in el:
            if child.get("lane") is not None and child.get("offset") is not None:
                o = parse_time(child.get("offset"))
                if src0 <= o < src1 or (last and o >= src1) or (i == 0 and o < src0):
                    new.append(copy.deepcopy(child))
            elif child.tag in POINT:
                st = parse_time(child.get("start"))
                if src0 <= st < src1 or (last and st >= src1) or (i == 0 and st < src0):
                    new.append(copy.deepcopy(child))
            elif child.tag in RANGED and child.get("start") is not None:
                st = parse_time(child.get("start"))
                en = st + parse_time(child.get("duration"), Fraction(0))
                lo, hi = max(st, src0), min(en, src1)
                if hi > lo:
                    c = copy.deepcopy(child)
                    c.set("start", format_time(lo))
                    c.set("duration", format_time(hi - lo))
                    new.append(c)
            else:
                new.append(copy.deepcopy(child))
        if angle_name is not None and p.multicam is not None:
            ang = p.multicam.angles.get(angle_name)
            if ang is not None:
                _set_video_angle(new, ang.angle_id)
        out.append(new)
    return out


def apply_shots(project: Project, shots: list[dict]) -> dict:
    """shots: [{"start": frame, "end": frame, "angle": name}, ...] in timeline frames."""
    f = project.frame
    spine = project.spine
    by_index = {p.index: p for p in project.mc_pieces()}
    old_children = list(spine)
    for c in old_children:
        spine.remove(c)
    pieces_out = splits = 0
    for i, child in enumerate(old_children):
        p = by_index.get(i)
        if p is None:
            spine.append(child)
            continue
        ranges = []
        for sh in shots:
            t0 = max(p.tl_start, sh["start"] * f)
            t1 = min(p.tl_end, sh["end"] * f)
            if t1 > t0:
                if ranges and ranges[-1][2] == sh["angle"] and ranges[-1][1] == t0:
                    ranges[-1] = (ranges[-1][0], t1, sh["angle"])
                else:
                    ranges.append((t0, t1, sh["angle"]))
        # Fill any part of the piece no shot covers with its current angle.
        filled, t = [], p.tl_start
        for r in ranges:
            if r[0] > t:
                filled.append((t, r[0], None))
            filled.append(r)
            t = r[1]
        if t < p.tl_end:
            filled.append((t, p.tl_end, None))
        new_elems = _split_piece(p, filled, project.tc_start)
        splits += len(new_elems) - 1
        pieces_out += len(new_elems)
        for e in new_elems:
            spine.append(e)
    return {"clips_out": pieces_out, "splits": splits}


def save(project: Project, out_path: str, name_suffix: str = " (angles)") -> None:
    src = os.path.abspath(project.path)
    if os.path.abspath(out_path) == src or os.path.abspath(out_path) == os.path.dirname(src):
        raise ValueError("Refusing to overwrite the input file. Choose another output path.")
    root = project.tree.getroot()
    for lib in root.iter("library"):
        lib.attrib.pop("location", None)  # import into the open library
    for proj in root.iter("project"):
        proj.set("name", (proj.get("name") or "Project") + name_suffix)
        proj.attrib.pop("uid", None)      # let FCP treat it as a new project
    ET.indent(project.tree, space="    ")
    body = ET.tostring(root, encoding="unicode")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n\n')
        fh.write(body)
        fh.write("\n")
