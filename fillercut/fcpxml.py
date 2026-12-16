"""Slice an FCPXML project timeline (spine) around cut ranges, ripple-style.

Works on any primary-storyline item (mc-clip, asset-clip, clip, sync-clip,
ref-clip, gap, title...). Each item keeps its children (e.g. mc-source angle
settings) unchanged on every piece it is split into.
"""
import copy
import glob
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

from .timing import parse_time, format_time

HEADER = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n\n'
SOURCE_TIMED = {"marker", "chapter-marker", "keyword", "rating", "analysis-marker"}
SPLIT_EDIT_ATTRS = ("audioStart", "audioDuration")


def load(path):
    p = Path(path)
    if p.is_dir():  # .fcpxmld bundle exported by FCP 10.6+
        p = p / "Info.fcpxml"
    return ET.ElementTree(ET.fromstring(p.read_bytes()))


def parse_string(text):
    return ET.ElementTree(ET.fromstring(text.encode()))


def _sequence(tree):
    seq = tree.getroot().find(".//project/sequence")
    if seq is None:
        raise ValueError("No <project><sequence> found. Export the project "
                         "(timeline), not just the event or clip, as XML.")
    return seq


def find_spine(tree):
    return _sequence(tree).find("spine")


def check_spine(tree):
    """Stop early on layouts we can't cut yet. FCP 12.x can export a multicam
    edit as a spine of <gap>s with the mc-clips in lanes on top of them."""
    spine = find_spine(tree)
    items = [c for c in spine if c.tag != "transition"] if spine is not None else []
    if not items:
        raise ValueError("The project's primary storyline is empty: nothing to cut.")
    if all(c.tag == "gap" for c in items):
        laned = sum(1 for g in items for c in g if c.get("lane") is not None)
        msg = ("The primary storyline holds only gaps"
               + (f", with {laned} clip(s) connected above them" if laned else "")
               + ". Fillers can't be cut from this layout yet. In Final Cut Pro, "
               "put the clips in the primary storyline (select them, then "
               "Edit > Overwrite to Primary Storyline) and export again.")
        raise ValueError(msg)


def sequence_info(tree):
    root = tree.getroot()
    seq = _sequence(tree)
    fmt = root.find(f".//resources/format[@id='{seq.get('format')}']")
    if fmt is None or not fmt.get("frameDuration"):
        raise ValueError("Sequence format has no frameDuration")
    return {
        "frame": parse_time(fmt.get("frameDuration")),
        "tc_start": parse_time(seq.get("tcStart")),
        "duration": parse_time(seq.get("duration")),
        "drop_frame": seq.get("tcFormat") == "DF",
    }


def _removed_before(x, cuts):
    return sum((min(b, x) - a for a, b in cuts if a < x), Fraction(0))


def _overlaps(a, b, cuts):
    return any(ca < b and a < cb for ca, cb in cuts)


def _kept_segments(a, b, cuts):
    segs, cur = [], a
    for ca, cb in cuts:
        if cb <= cur or ca >= b:
            continue
        if ca > cur:
            segs.append((cur, ca))
        cur = max(cur, cb)
    if cur < b:
        segs.append((cur, b))
    return segs


def _is_component(parent, child):
    """Lane'd children that are part of the clip itself, not connected clips:
    a sync-clip's own audio sits in negative lanes."""
    return parent.tag == "sync-clip" and int(child.get("lane", "0")) < 0


def _filter_children(el, src_a, src_b, gap_a, notes):
    """Keep children that belong to the piece covering source [src_a, src_b).
    Connected clips anchored in the removed gap [gap_a, src_a) just before
    this piece are re-anchored to its first frame instead of being dropped."""
    for child in list(el):
        if child.get("lane") is not None:
            if _is_component(el, child):
                continue
            t = parse_time(child.get("offset"))
            if src_a <= t < src_b:
                continue
            if gap_a is not None and gap_a <= t < src_a:
                delta = src_a - t
                dur = parse_time(child.get("duration"))
                if dur > delta:
                    child.set("offset", format_time(src_a))
                    child.set("start", format_time(parse_time(child.get("start")) + delta))
                    child.set("duration", format_time(dur - delta))
                    notes.append(f"trimmed head of connected '{child.get('name')}'")
                    continue
                notes.append(f"removed connected '{child.get('name')}' (inside a cut)")
            el.remove(child)
        elif child.tag in SOURCE_TIMED:
            t = parse_time(child.get("start"))
            if not (src_a <= t < src_b):
                el.remove(child)


def _strip_fades(piece, keep_in, keep_out):
    for child in piece:
        if child.get("lane") is not None:
            continue
        for tag, keep in (("fadeIn", keep_in), ("fadeOut", keep_out)):
            if keep:
                continue
            for parent in child.iter():
                for f in parent.findall(tag):
                    parent.remove(f)


def apply_cuts(tree, cuts, name=None):
    """Remove `cuts` (project-relative seconds, sorted, non-overlapping)."""
    check_spine(tree)
    tree = copy.deepcopy(tree)
    info = sequence_info(tree)
    tc = info["tc_start"]
    spine = find_spine(tree)
    cuts = sorted(cuts)
    warned = 0
    notes = []

    new_items = []
    for item in list(spine):
        off = parse_time(item.get("offset")) - tc
        dur = parse_time(item.get("duration"))
        if item.tag == "transition":
            if not _overlaps(off, off + dur, cuts):
                item.set("offset", format_time(tc + off - _removed_before(off, cuts)))
                new_items.append(item)
            continue

        start = parse_time(item.get("start"))
        segs = _kept_segments(off, off + dur, cuts)
        altered = segs != [(off, off + dur)]
        split_edit = any(item.get(k) for k in SPLIT_EDIT_ATTRS)
        if split_edit:
            # J/L: audio range in source time; defaults are start/duration
            aud_a = parse_time(item.get("audioStart")) if item.get("audioStart") else start
            aud_b = aud_a + (parse_time(item.get("audioDuration"))
                             if item.get("audioDuration") else dur)
        for i, (a, b) in enumerate(segs):
            piece = copy.deepcopy(item)
            src_a = start + (a - off)
            src_b = src_a + (b - a)
            piece.set("offset", format_time(tc + a - _removed_before(a, cuts)))
            # always explicit: FCPXML's default of 0s is wrong for timecoded media
            piece.set("start", format_time(src_a))
            piece.set("duration", format_time(b - a))
            if altered:
                if split_edit:
                    # keep the J on the head piece and the L on the tail piece;
                    # pieces in between get audio equal to their video
                    pa = aud_a if (i == 0 and a == off) else src_a
                    pb = aud_b if (i == len(segs) - 1 and b == off + dur) else src_b
                    piece.set("audioStart", format_time(pa))
                    piece.set("audioDuration", format_time(pb - pa))
                    warned += 1
                gap_a = start + (segs[i - 1][1] - off) if i else (start if a > off else None)
                _filter_children(piece, src_a, src_a + (b - a), gap_a, notes)
                _strip_fades(piece, keep_in=(i == 0), keep_out=(i == len(segs) - 1))
            new_items.append(piece)

    for child in list(spine):
        spine.remove(child)
    spine.extend(new_items)

    seq = _sequence(tree)
    seq.set("duration", format_time(info["duration"] - _removed_before(info["duration"], cuts)))
    project = tree.getroot().find(".//project")
    project.set("name", name or f"{project.get('name', 'Project')} (fillers cut)")
    # a new project (no uid), but keep its id if a compound clip points at it
    # (<media projectRef="p1">; test 3), or FCP rejects the file
    refs = {e.get("projectRef") for e in tree.getroot().iter() if e.get("projectRef")}
    for k in ("uid", "id", "modDate"):
        if k == "id" and project.get("id") in refs:
            continue
        project.attrib.pop(k, None)
    library = tree.getroot().find("library")
    if library is not None:
        # import into the open library instead of creating a new one
        library.attrib.pop("location", None)
    for n in notes:
        print(f"note: {n}", file=sys.stderr)
    if warned:
        print(f"note: kept J/L split edits on the outer pieces of cut clips "
              f"({warned} piece(s)); check them in Final Cut Pro", file=sys.stderr)
    return tree


def save(tree, path):
    ET.indent(tree, space="    ")
    body = ET.tostring(tree.getroot(), encoding="unicode")
    Path(path).write_text(HEADER + body + "\n", encoding="utf-8")


DTD_GLOBS = (
    "/Applications/Final Cut Pro*.app/Contents/Frameworks/Interchange.framework"
    "/Versions/A/Resources/FCPXMLv1_*.dtd",
)


def _dtd_version(path):
    m = re.search(r"FCPXMLv1_(\d+)\.dtd$", path)
    return int(m.group(1)) if m else -1


def find_dtd(version, globs=DTD_GLOBS):
    """The FCP DTD for this FCPXML version ('1.11' -> FCPXMLv1_11.dtd), if an
    installed Final Cut Pro (1.13 or newer) has it."""
    found = sorted({p for g in globs for p in glob.glob(g)}, key=_dtd_version)
    if not found or _dtd_version(found[-1]) < 13:
        return None
    try:
        minor = int(str(version).split(".")[1])
    except (IndexError, ValueError):
        return None
    for p in found:
        if _dtd_version(p) == minor:
            return p
    return None


def validate(path, version, globs=DTD_GLOBS):
    """Run xmllint --dtdvalid. Returns (ok, message); ok is None if skipped."""
    dtd = find_dtd(version, globs)
    xmllint = shutil.which("xmllint")
    if not dtd or not xmllint:
        return None, f"DTD check skipped (no FCPXML {version} DTD or xmllint found)"
    # xmllint reads --dtdvalid as a URL: spaces in "Final Cut Pro.app" need encoding
    r = subprocess.run([xmllint, "--noout", "--dtdvalid", Path(dtd).as_uri(), str(path)],
                       capture_output=True, text=True)
    if r.returncode == 0:
        return True, f"DTD check passed ({Path(dtd).name})"
    return False, f"DTD check FAILED ({Path(dtd).name}):\n{r.stderr.strip()}"


MARKABLE = {"mc-clip", "asset-clip", "clip", "sync-clip", "ref-clip"}
# children that must come after markers (FCPXML DTD order)
AFTER_MARKERS = {"audio-channel-source", "audio-role-source", "sync-source", "filter-video",
                 "filter-video-mask", "filter-audio", "metadata"}


def add_markers(tree, marks):
    """Add to-do markers. marks: [(project-relative seconds, text)].
    Each goes on the primary-storyline clip under it, in that clip's source
    time, so it rides along when cuts ripple the timeline."""
    tree = copy.deepcopy(tree)
    info = sequence_info(tree)
    tc, frame = info["tc_start"], info["frame"]
    spine = find_spine(tree)
    items = [(parse_time(c.get("offset")) - tc, parse_time(c.get("duration")), c)
             for c in spine if c.tag in MARKABLE]
    placed = 0
    for t, text in marks:
        t = Fraction(t).limit_denominator(1_000_000)
        t = (t / frame).__floor__() * frame  # on a frame
        for off, dur, el in items:
            if off <= t < off + dur:
                m = ET.Element("marker", {
                    "start": format_time(parse_time(el.get("start")) + (t - off)),
                    "duration": format_time(frame),
                    "value": text,
                    "completed": "0",
                })
                kids = list(el)
                pos = next((i for i, k in enumerate(kids) if k.tag in AFTER_MARKERS), len(kids))
                el.insert(pos, m)
                placed += 1
                break
    return tree, placed


ANCHOR_TAGS = {"audio", "video", "clip", "title", "caption", "mc-clip", "ref-clip", "sync-clip",
               "asset-clip", "audition", "spine", "live-drawing"}
MARKER_TAGS = {"marker", "chapter-marker", "rating", "keyword", "analysis-marker",
               "hidden-clip-marker"}
LABEL_TEMPLATE = (Path.home() / "Movies/Motion Templates.localized/Titles.localized"
                  / "Adjustment Layer/+/Adjustment +/Adjustment +.moti")
LABEL_UID = "~/Titles.localized/Adjustment Layer/+/Adjustment +/Adjustment +.moti"
BASIC_TITLE_UID = ".../Titles.localized/Bumper:Opener.localized/Basic Title.localized/Basic Title.moti"


def _label_effect(tree, template=LABEL_TEMPLATE):
    """Effect id for label clips: Wayne's "Adjustment +" title if installed,
    else Apple's Basic Title. Added to <resources> once."""
    res = tree.getroot().find("resources")
    if template is not None and Path(template).exists():
        uid, name = LABEL_UID, "Adjustment +"
    else:
        uid, name = BASIC_TITLE_UID, "Basic Title"
    for e in res.findall("effect"):
        if e.get("uid") == uid:
            return e.get("id")
    ids = {el.get("id") for el in tree.getroot().iter() if el.get("id")}
    n = 1
    while f"r{n}" in ids:
        n += 1
    ET.SubElement(res, "effect", {"id": f"r{n}", "name": name, "uid": uid})
    return f"r{n}"


def add_labels(tree, labels, template=LABEL_TEMPLATE):
    """Labelled clips over stretches left in for review, plus a standard (blue)
    marker at each start. labels: [(project seconds start, end, text)].
    The clip is a connected title, switched off, so it never changes the picture."""
    tree = copy.deepcopy(tree)
    if not labels:
        return tree, 0
    info = sequence_info(tree)
    tc, frame = info["tc_start"], info["frame"]
    ref = _label_effect(tree, template)
    spine = find_spine(tree)
    items = [(parse_time(c.get("offset")) - tc, parse_time(c.get("duration")), c)
             for c in spine if c.tag in MARKABLE]
    placed, label_lane = 0, {}
    for t0, t1, text in sorted(labels):
        a = (Fraction(t0).limit_denominator(1_000_000) / frame).__floor__() * frame
        b = max((Fraction(t1).limit_denominator(1_000_000) / frame).__ceil__() * frame, a + frame)
        for off, dur, el in items:
            if not (off <= a < off + dur):
                continue
            src = parse_time(el.get("start")) + (a - off)
            if id(el) not in label_lane:  # one lane above the clip's own connected clips
                lanes = [int(k.get("lane")) for k in el if k.get("lane") and int(k.get("lane")) > 0]
                label_lane[id(el)] = max(lanes, default=0) + 1
            title = ET.Element("title", {
                "ref": ref, "lane": str(label_lane[id(el)]),
                "offset": format_time(src), "name": text,
                "start": "3600s", "duration": format_time(b - a), "enabled": "0",
            })
            marker = ET.Element("marker", {"start": format_time(src),
                                           "duration": format_time(frame), "value": text})
            kids = list(el)
            # DTD order: ... anchored items, then markers, then the rest
            pos = next((i for i, k in enumerate(kids)
                        if k.tag in MARKER_TAGS or k.tag in AFTER_MARKERS), len(kids))
            el.insert(pos, title)
            kids = list(el)
            mpos = next((i for i, k in enumerate(kids) if k.tag in AFTER_MARKERS), len(kids))
            el.insert(mpos, marker)
            placed += 1
            break
    return tree, placed
