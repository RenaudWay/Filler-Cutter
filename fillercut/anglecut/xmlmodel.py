"""Read the parts of an FCPXML file that angle switching needs.

Time terms used throughout:
- timeline time: seconds from the start of the project (sequence tcStart removed).
- multicam time: the multicam clip's own timeline (what an mc-clip's `start` is in).
- file time: seconds from the first sample of a media file.
"""
from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from fractions import Fraction
from urllib.parse import unquote, urlparse

from .timeutil import parse_time


class FcpxmlError(Exception):
    pass


@dataclass
class AngleItem:
    offset: Fraction          # multicam time where it starts
    start: Fraction           # source time at that point
    duration: Fraction
    asset_id: str | None
    asset_start: Fraction     # asset's own start (timecode) so file time = start - asset_start
    path: str | None
    has_video: bool
    has_audio: bool

    def covers(self, t: Fraction) -> bool:
        return self.offset <= t < self.offset + self.duration

    def file_time(self, mc_t: Fraction) -> Fraction:
        return self.start + (mc_t - self.offset) - self.asset_start


@dataclass
class Angle:
    name: str
    angle_id: str
    items: list[AngleItem] = field(default_factory=list)

    def item_at(self, mc_t: Fraction) -> AngleItem | None:
        for it in self.items:
            if it.covers(mc_t):
                return it
        return None

    def has_video_over(self, t0: Fraction, t1: Fraction) -> bool:
        """True if real video covers all of [t0, t1) in multicam time."""
        t = t0
        while t < t1:
            it = self.item_at(t)
            if it is None or not it.has_video:
                return False
            t = it.offset + it.duration
        return True

    @property
    def has_any_video(self) -> bool:
        return any(i.has_video for i in self.items)


@dataclass
class Multicam:
    media_id: str
    name: str
    angles: dict[str, Angle]  # by angle name

    def angle_by_id(self, angle_id: str) -> Angle | None:
        for a in self.angles.values():
            if a.angle_id == angle_id:
                return a
        return None


@dataclass
class Piece:
    """One clip on the project's main storyline."""
    elem: ET.Element
    index: int                # position among spine children
    tl_start: Fraction        # timeline time
    duration: Fraction
    src_start: Fraction       # the clip's `start` (multicam time for mc-clips)
    multicam: Multicam | None # None if not an mc-clip

    @property
    def tl_end(self) -> Fraction:
        return self.tl_start + self.duration

    def mc_time(self, tl_t: Fraction) -> Fraction:
        return self.src_start + (tl_t - self.tl_start)


@dataclass
class Project:
    tree: ET.ElementTree
    path: str
    frame: Fraction
    tc_start: Fraction
    duration: Fraction
    spine: ET.Element
    pieces: list[Piece]
    multicams: dict[str, Multicam]
    warnings: list[str]

    @property
    def fps(self) -> Fraction:
        return 1 / self.frame

    @property
    def total_frames(self) -> int:
        return int(self.duration / self.frame)

    def mc_pieces(self) -> list[Piece]:
        return [p for p in self.pieces if p.multicam is not None]


def resolve_input(path: str) -> str:
    """Accept a .fcpxml file or a .fcpxmld bundle."""
    if os.path.isdir(path):
        inner = os.path.join(path, "Info.fcpxml")
        if not os.path.exists(inner):
            raise FcpxmlError(f"No Info.fcpxml inside {path}")
        return inner
    return path


def _url_to_path(src: str | None) -> str | None:
    if not src:
        return None
    if src.startswith("file:"):
        return unquote(urlparse(src).path)
    return unquote(src)


def _assets(root: ET.Element) -> dict[str, dict]:
    out = {}
    for a in root.iter("asset"):
        src = a.get("src")
        rep = a.find("media-rep")
        if rep is not None and rep.get("src"):
            src = rep.get("src")
        out[a.get("id")] = {
            "path": _url_to_path(src),
            "start": parse_time(a.get("start")),
            "has_video": a.get("hasVideo", "0") == "1",  # FCP omits it for audio-only files
            "has_audio": a.get("hasAudio", "1") == "1",
        }
    return out


def _angle_items(angle_el: ET.Element, assets: dict[str, dict]) -> list[AngleItem]:
    items = []
    for child in angle_el:
        tag = child.tag
        offset = parse_time(child.get("offset"))
        start = parse_time(child.get("start"))
        dur = parse_time(child.get("duration"))
        if tag == "gap":
            continue
        ref = child.get("ref")
        if tag in ("asset-clip", "video", "audio") and ref in assets:
            a = assets[ref]
            has_v = a["has_video"] and tag != "audio"
            has_a = a["has_audio"] and tag != "video"
            items.append(AngleItem(offset, start, dur, ref, a["start"], a["path"], has_v, has_a))
        elif tag in ("clip", "sync-clip"):
            # A wrapped clip: use its first media reference for timing.
            inner = None
            for el in child.iter():
                if el is not child and el.get("ref") in assets:
                    inner = el
                    break
            if inner is None:
                continue
            a = assets[inner.get("ref")]
            # Source time of the wrapper maps 1:1 onto the inner element's.
            inner_start = parse_time(inner.get("start"))
            inner_off = parse_time(inner.get("offset"))
            src_start = inner_start + (start - inner_off)
            items.append(AngleItem(offset, src_start, dur, inner.get("ref"), a["start"], a["path"],
                                   a["has_video"], a["has_audio"]))
    return items


def _multicams(root: ET.Element, assets: dict[str, dict]) -> dict[str, Multicam]:
    out = {}
    for media in root.iter("media"):
        mc = media.find("multicam")
        if mc is None:
            continue
        angles = {}
        for ang in mc.findall("mc-angle"):
            name = ang.get("name") or ang.get("angleID")
            angles[name] = Angle(name, ang.get("angleID"), _angle_items(ang, assets))
        out[media.get("id")] = Multicam(media.get("id"), media.get("name", ""), angles)
    return out


def _formats(root: ET.Element) -> dict[str, Fraction]:
    return {f.get("id"): parse_time(f.get("frameDuration"), Fraction(1, 25))
            for f in root.iter("format") if f.get("frameDuration")}


def load(path: str) -> Project:
    path = resolve_input(path)
    tree = ET.parse(path)
    root = tree.getroot()
    seq = root.find(".//sequence")
    if seq is None:
        raise FcpxmlError("No <sequence> found. Export the project (not an event or clip) as XML.")
    formats = _formats(root)
    frame = formats.get(seq.get("format"))
    if frame is None:
        raise FcpxmlError("The sequence has no format with a frameDuration.")
    tc_start = parse_time(seq.get("tcStart"))
    spine = seq.find("spine")
    if spine is None:
        raise FcpxmlError("The sequence has no <spine>.")
    assets = _assets(root)
    multicams = _multicams(root, assets)
    warnings = []

    pieces = []
    lane_mc = 0
    for i, el in enumerate(list(spine)):
        if el.get("offset") is None or el.get("duration") is None:
            continue  # e.g. transitions still have offset; anything without timing is skipped
        tl_start = parse_time(el.get("offset")) - tc_start
        dur = parse_time(el.get("duration"))
        mc = None
        if el.tag == "mc-clip":
            mc = multicams.get(el.get("ref"))
            if mc is None:
                warnings.append(f"mc-clip at {float(tl_start):.2f}s points to a missing multicam; skipped.")
        if el.tag == "gap":
            lane_mc += sum(1 for c in el.iter("mc-clip"))
        if el.tag == "transition":
            continue
        pieces.append(Piece(el, i, tl_start, dur, parse_time(el.get("start")), mc))

    if not any(p.multicam for p in pieces):
        if lane_mc:
            raise FcpxmlError(
                "The multicam clips sit above gaps instead of on the main storyline. "
                "This layout isn't supported yet.")
        raise FcpxmlError("No multicam clips on the project's main storyline.")

    duration = parse_time(seq.get("duration"))
    if pieces:
        duration = max(duration, max(p.tl_end for p in pieces))
    return Project(tree, path, frame, tc_start, duration, spine, pieces, multicams, warnings)


def find_jump_cuts(project: Project) -> list[Fraction]:
    """Edit points where the same multicam continues but source time jumps.

    These are the cuts made by the filler cutter (and any manual cuts): the
    same camera is shown on both sides unless the angle changes there.
    """
    cuts = []
    prev = None
    for p in project.pieces:
        if prev is not None and prev.multicam is not None and p.multicam is not None \
                and prev.multicam is p.multicam and prev.tl_end == p.tl_start:
            if prev.src_start + prev.duration != p.src_start:
                cuts.append(p.tl_start)
        prev = p
    return cuts


def video_angle_id(clip: ET.Element) -> str | None:
    for src in clip.findall("mc-source"):
        if src.get("srcEnable") in ("video", "all"):
            return src.get("angleID")
    return None
