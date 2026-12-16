"""Decide which camera angle is on screen for every frame.

Pure functions on per-frame lists, so they can be tested without media.

1. Who is talking: each person's mic level against their own noise floor;
   when two mics are both open, the louder one wins if it is clearly louder
   (crosstalk), otherwise it's overlap.
2. Turns: pauses keep the current speaker, short interjections ("yeah",
   "mm-hmm") don't take the shot, long overlap goes to the wide angle.
3. Shots: each turn shows that person's angle; no shot shorter than
   `min_shot`.
4. Jump cuts: at every edit where the same camera would continue across a
   cut (a filler or silence removed), either move a nearby speaker switch onto
   the cut, or cut to a cover angle (reverse shot / third camera) that has
   video there, then return.
"""
from __future__ import annotations

from dataclasses import dataclass, field

WIDE = "__wide__"
OVERLAP = "__overlap__"

DEFAULTS = {
    "open_db": 10.0,       # dB above a mic's noise floor that counts as speech
    "min_level_db": -50.0, # never treat anything quieter than this as speech
    "dominance_db": 6.0,   # louder mic must beat the next by this much (crosstalk)
    "fill_gap": 0.5,       # pauses shorter than this (s) stay part of the turn
    "min_blip": 0.15,      # speech shorter than this (s) is ignored as noise
    "min_turn": 1.0,       # speech shorter than this (s) doesn't take the shot
    "overlap_wide": 1.5,   # both talking at least this long (s) -> wide angle
    "min_shot": 2.0,       # shortest speaker shot (s)
    "lead_frames": 2,      # switch this many frames before the person starts
    "cover_len": 2.0,      # how long a cover angle holds after a jump cut (s)
    "min_cover": 0.6,      # shortest cover shot (s)
    "snap": 0.5,           # move a speaker switch this close (s) onto the cut
    "cover_order": ["reverse", "wide", "other"],
    "mode": "speaker",     # speaker | variety | cover_only (stay on the wide, hide jump cuts)
    "open_wide": False,    # start on the wide until the first pause after cutaway_after
    "cutaway_min": 3.0,    # variety cutaway length (s), shortest ...
    "cutaway_max": 5.0,    # ... and longest
    "cutaway_after": 6.0,  # speaker angle on screen at least this long before a cutaway (s)
    "pause": 0.3,          # silence this long (s) is a pause where a cutaway may start or end
}


@dataclass
class Person:
    name: str
    angle: str
    cover: list[str] = field(default_factory=list)  # preferred cover angles, in order
    variety: list[str] = field(default_factory=list)  # cutaway angles while they talk, in turn


@dataclass
class Shot:
    start: int   # frame, inclusive
    end: int     # frame, exclusive
    angle: str | None
    reason: str  # "speaker:<name>", "wide", "cover", "hold", "fallback"


@dataclass
class CutResult:
    frame: int
    status: str  # "already different", "speaker switch moved onto cut", "cover:<angle>",
                 # "jump on cover (cuts too close)", "uncovered: no other angle"


def _percentile(vals: list[float], q: float) -> float:
    v = sorted(vals)
    if not v:
        return -120.0
    i = min(len(v) - 1, max(0, int(round(q * (len(v) - 1)))))
    return v[i]


def runs(labels: list) -> list[list]:
    """Run-length encode: [[label, start, end), ...]."""
    out = []
    for k, lab in enumerate(labels):
        if out and out[-1][0] == lab:
            out[-1][2] = k + 1
        else:
            out.append([lab, k, k + 1])
    return out


def _paint(labels: list, rs: list[list]) -> None:
    for lab, a, b in rs:
        for k in range(a, b):
            labels[k] = lab


def _close_gaps(mask: list[bool], max_gap: int) -> list[bool]:
    out = mask[:]
    for lab, a, b in runs(mask):
        if not lab and a > 0 and b < len(mask) and b - a < max_gap:
            for k in range(a, b):
                out[k] = True
    return out


def _drop_blips(mask: list[bool], min_len: int) -> list[bool]:
    out = mask[:]
    for lab, a, b in runs(mask):
        if lab and b - a < min_len:
            for k in range(a, b):
                out[k] = False
    return out


def speech_masks(levels: dict[str, list[float]], fps: float, s: dict) -> dict[str, list[bool]]:
    masks = {}
    for name, lv in levels.items():
        heard = [x for x in lv if x > -119]
        floor = _percentile(heard, 0.10)
        thr = max(s["min_level_db"], floor + s["open_db"])
        m = [x > thr for x in lv]
        m = _drop_blips(m, max(1, round(s["min_blip"] * fps)))
        m = _close_gaps(m, max(1, round(s["fill_gap"] * fps)))
        masks[name] = m
    return masks


def frame_speakers(levels: dict[str, list[float]], masks: dict[str, list[bool]], s: dict) -> list:
    """Per frame: a person's name, OVERLAP, or None (nobody)."""
    n = len(next(iter(levels.values()))) if levels else 0
    out = []
    for k in range(n):
        on = [(levels[p][k], p) for p in levels if masks[p][k]]
        if not on:
            out.append(None)
        elif len(on) == 1:
            out.append(on[0][1])
        else:
            on.sort(reverse=True)
            out.append(on[0][1] if on[0][0] - on[1][0] >= s["dominance_db"] else OVERLAP)
    return out


def turns(speakers: list, fps: float, s: dict, has_wide: bool) -> list:
    """Per frame: a person's name or WIDE, with holds and short bits removed."""
    labels = speakers[:]
    first = next((x for x in labels if x not in (None, OVERLAP)), None)
    # Long overlap -> wide; short overlap and silence hold the current speaker.
    min_ov = round(s["overlap_wide"] * fps)
    for lab, a, b in runs(labels):
        if lab == OVERLAP and has_wide and b - a >= min_ov:
            _paint(labels, [[WIDE, a, b]])
    prev = first if first is not None else (WIDE if has_wide else None)
    for k, lab in enumerate(labels):
        if lab in (None, OVERLAP):
            labels[k] = prev
        else:
            prev = lab
    # Short turns (interjections) don't take the shot.
    min_t = round(s["min_turn"] * fps)
    changed = True
    while changed:
        changed = False
        rs = runs(labels)
        for i, (lab, a, b) in enumerate(rs):
            if b - a < min_t and len(rs) > 1 and lab is not None:
                repl = rs[i - 1][0] if i > 0 else rs[i + 1][0]
                if repl != lab:
                    _paint(labels, [[repl, a, b]])
                    changed = True
                    break
    return labels


def to_angles(labels: list, people: dict[str, Person], wide: str | None,
              available: dict[str, list[bool]], switchable: list[bool]) -> tuple[list, list]:
    """Map turns to angles, falling back when a camera has no video there."""
    angles, reasons = [], []
    for k, lab in enumerate(labels):
        if not switchable[k]:
            angles.append(None)
            reasons.append("not multicam")
            continue
        if lab == WIDE:
            want, why = wide, "wide"
        elif lab in people:
            want, why = people[lab].angle, f"speaker:{lab}"
        else:
            want, why = wide, "wide"
        if want is None or not available.get(want, [False] * (k + 1))[k]:
            chain = ([wide] if wide else []) + \
                (people[lab].cover if lab in people else []) + \
                [p.angle for p in people.values()] + list(available)
            want = next((a for a in chain if a and available.get(a, [False] * (k + 1))[k]), None)
            why = "fallback"
        angles.append(want)
        reasons.append(why)
    return angles, reasons


def apply_lead(angles: list, reasons: list, lead: int) -> None:
    if lead <= 0:
        return
    rs = runs(angles)
    for i in range(1, len(rs)):
        lab, a, b = rs[i]
        prev_lab, pa, pb = rs[i - 1]
        if lab is None or prev_lab is None:
            continue
        new_a = max(pa + 1, a - lead)
        for k in range(new_a, a):
            angles[k] = lab
            reasons[k] = reasons[a]
        rs[i][1] = new_a
        rs[i - 1][2] = new_a


def enforce_min_shot(angles: list, reasons: list, min_len: int) -> None:
    changed = True
    while changed:
        changed = False
        rs_ang = runs(angles)
        for i, (lab, a, b) in enumerate(rs_ang):
            if lab is None or b - a >= min_len or len(rs_ang) == 1:
                continue
            nb = None
            if i > 0 and rs_ang[i - 1][0] is not None:
                nb = rs_ang[i - 1]
            elif i + 1 < len(rs_ang) and rs_ang[i + 1][0] is not None:
                nb = rs_ang[i + 1]
            if nb is None:
                continue
            src = nb[1]
            for k in range(a, b):
                angles[k] = nb[0]
                reasons[k] = reasons[src]
            changed = True
            break


def _switch_points(angles: list) -> list[int]:
    return [k for k in range(1, len(angles))
            if angles[k] != angles[k - 1] and angles[k] is not None and angles[k - 1] is not None]


def _cover_candidates(x: str, people: dict[str, Person], wide: str | None,
                      all_angles: list[str], order: list[str]) -> list[str]:
    owner = next((p for p in people.values() if p.angle == x), None)
    cands: list[str] = []
    if owner and owner.cover:
        cands += owner.cover
    for kind in order:
        if kind == "reverse":
            cands += [p.angle for p in people.values() if p.angle != x]
        elif kind == "wide" and wide:
            cands.append(wide)
        elif kind == "other":
            cands += all_angles
    seen, out = set(), []
    for c in cands:
        if c and c != x and c not in seen:
            seen.add(c)
            out.append(c)
    return out


def cover_jump_cuts(angles: list, reasons: list, cuts: list[int], people: dict[str, Person],
                    wide: str | None, available: dict[str, list[bool]], fps: float,
                    s: dict) -> list[CutResult]:
    n = len(angles)
    snap = round(s["snap"] * fps)
    cover_len = round(s["cover_len"] * fps)
    min_cover = max(1, round(s["min_cover"] * fps))
    min_shot = round(s["min_shot"] * fps)
    order = s.get("cover_order", DEFAULTS["cover_order"])
    all_angles = list(available)
    results: list[CutResult] = []
    skip: set[int] = set()
    cuts = sorted(c for c in cuts if 0 < c < n)

    done: set[int] = set()

    # Pass 1: where a speaker switch sits close to a jump cut, move it onto the cut.
    for ci, c in enumerate(cuts):
        x = angles[c - 1]
        if x is None or angles[c] is None or angles[c] != x:
            continue
        prev_cut = cuts[ci - 1] if ci > 0 else 0
        next_cut = cuts[ci + 1] if ci + 1 < len(cuts) else n
        sw = [k for k in _switch_points(angles) if abs(k - c) <= snap and prev_cut < k < next_cut]
        sw.sort(key=lambda k: abs(k - c))
        for k in sw:
            if k > c:
                new = angles[k]
                if not all(available.get(new, [False] * n)[j] for j in range(c, k)):
                    continue
                for j in range(c, k):
                    angles[j] = new
                    reasons[j] = reasons[k]
            else:
                old = angles[k - 1]
                if not all(available.get(old, [False] * n)[j] for j in range(k, c)):
                    continue
                for j in range(k, c):
                    angles[j] = old
                    reasons[j] = reasons[k - 1]
            if angles[c - 1] != angles[c]:
                results.append(CutResult(c, "speaker switch moved onto cut"))
                done.add(c)
                break

    # Pass 2: cut to a cover angle at every remaining jump cut, then come back.
    # A later cover can undo an earlier fix, so repeat on what is left (3 rounds).
    todo = [c for c in cuts if c not in done]
    for _round in range(3):
        for c in todo:
            ci = cuts.index(c)
            if c in skip or c in done:
                continue
            x = angles[c - 1]
            if x is None or angles[c] is None:
                continue
            if angles[c] != x:
                results.append(CutResult(c, "already different"))
                continue
            # A switch to x just before the cut would leave a sliver of x: keep the
            # earlier angle up to the cut instead, so the switch lands on the cut.
            sp = [k for k in _switch_points(angles) if k < c]
            if sp and c - sp[-1] < min_cover:
                p = sp[-1]
                z = angles[p - 1]
                if z is not None and z != x and all(available.get(z, [False] * n)[j] for j in range(p, c)):
                    for j in range(p, c):
                        angles[j] = z
                        reasons[j] = reasons[p - 1]
                    results.append(CutResult(c, "speaker switch moved onto cut"))
                    continue
            end = min(n, c + cover_len)
            nxt = next((k for k in _switch_points(angles) if k > c), n)
            if nxt - c <= cover_len + min_shot:
                end = nxt
            later = [k for k in cuts[ci + 1:] if c < k < end]
            too_close = [k for k in later if k - c < min_cover]
            far = [k for k in later if k - c >= min_cover]
            if far:
                end = far[0]
            if end - c < min_cover:
                end = min(n, c + min_cover)
            after = angles[end] if end < n else None

            cands = []
            for y in _cover_candidates(x, people, wide, all_angles, order):
                av = available.get(y)
                if av and all(av[j] for j in range(c, min(n, c + min_cover))):
                    cands.append(y)
            # Prefer a cover that differs from what follows it, so that edit stays visible
            # (and a cut at the end of the cover stays hidden).
            cands.sort(key=lambda y: y == after)
            chosen = cands[0] if cands else None
            if chosen is None:
                results.append(CutResult(c, "uncovered: no other angle has video here"))
                continue
            j = c
            av = available[chosen]
            while j < end and av[j]:
                angles[j] = chosen
                reasons[j] = "cover"
                j += 1
            # Don't leave a sliver of the original angle before the next switch.
            if j < n and angles[j] == x:
                back = next((k for k in _switch_points(angles) if k > j), n)
                if back - j < min_cover:
                    while j < back and av[j]:
                        angles[j] = chosen
                        reasons[j] = "cover"
                        j += 1
            results.append(CutResult(c, f"cover:{chosen}"))
            for k in too_close:
                skip.add(k)
                results.append(CutResult(k, f"jump on {chosen} (cuts too close together)"))
        todo = [c for c in cuts if angles[c - 1] is not None and angles[c - 1] == angles[c]
                and c not in skip]
        if not todo:
            break
        done.difference_update(todo)

    # Final word per cut: what the timeline shows now.
    final: dict[int, CutResult] = {}
    for r in results:
        final[r.frame] = r
    for c in cuts:
        if angles[c - 1] is None or angles[c] is None:
            continue
        r = final.get(c)
        if angles[c - 1] == angles[c]:
            if r is None or not r.status.startswith(("jump on", "uncovered")):
                final[c] = CutResult(c, f"jump on {angles[c]} (no room to hide it)")
        elif r is None or r.status.startswith(("jump on", "uncovered")):
            final[c] = CutResult(c, "already different")
    results = list(final.values())
    results.sort(key=lambda r: r.frame)
    return results


def pauses(speakers: list, fps: float, s: dict) -> list[int]:
    """Frames to switch at: the end of each silence of at least `pause`, lead_frames early."""
    n, lead = len(speakers), int(s["lead_frames"])
    min_len = max(1, round(s["pause"] * fps))
    return [max(a + 1, b - lead) for lab, a, b in runs(speakers)
            if lab is None and a > 0 and b < n and b - a >= min_len]


def _all_on(available: dict, angle: str, a: int, b: int) -> bool:
    av = available.get(angle)
    return bool(av) and all(av[k] for k in range(a, b))


def add_variety(angles: list, reasons: list, people: dict[str, Person],
                available: dict[str, list[bool]], pause_frames: list[int], cuts: list[int],
                fps: float, s: dict) -> None:
    """While someone talks, cut away to their variety angles: after `cutaway_after` on their
    own angle, at a pause (or on a jump cut, which it then hides), for cutaway_min..max."""
    min_shot = round(s["min_shot"] * fps)
    after = round(s["cutaway_after"] * fps)
    cmin, cmax = round(s["cutaway_min"] * fps), round(s["cutaway_max"] * fps)
    cuts = sorted(cuts)
    turn = {name: 0 for name in people}
    for lab, a, b in runs(reasons[:]):
        name = lab[len("speaker:"):] if isinstance(lab, str) and lab.startswith("speaker:") else None
        p = people.get(name)
        if not p or not p.variety:
            continue
        seg = a
        while True:
            at_pause = next((x for x in pause_frames if x >= seg + after and x + cmin + min_shot <= b), None)
            at_cut = next((c for c in cuts if seg + min_shot <= c < (at_pause or b)
                           and c + cmin + min_shot <= b), None)
            start = at_cut if at_cut is not None else at_pause
            if start is None:
                break
            lim = min(start + cmax, b - min_shot)
            inner = next((c for c in cuts if start < c <= lim), None)
            if inner is not None and inner - start >= min_shot:
                lim = inner
            e = next((x for x in pause_frames if start + cmin <= x <= lim), lim)
            if e - start < min_shot:
                break
            order = p.variety[turn[name] % len(p.variety):] + p.variety[:turn[name] % len(p.variety)]
            ang = next((v for v in order if v != p.angle and _all_on(available, v, start, e)), None)
            if ang is None:
                break
            for k in range(start, e):
                angles[k] = ang
                reasons[k] = "variety"
            turn[name] += 1
            seg = e


def open_on_wide(angles: list, reasons: list, wide: str | None, available: dict[str, list[bool]],
                 pause_frames: list[int], fps: float, s: dict) -> None:
    """Start on the wide until the first pause after `cutaway_after` (or the first switch)."""
    n = len(angles)
    if not wide or not n or angles[0] is None:
        return
    min_shot = round(s["min_shot"] * fps)
    first_switch = next(iter(_switch_points(angles)), n)
    end = min(next((x for x in pause_frames if x >= round(s["cutaway_after"] * fps)), n), first_switch)
    if first_switch - end < min_shot:
        end = first_switch
    if end < min_shot or not _all_on(available, wide, 0, end):
        return
    for k in range(end):
        angles[k] = wide
        reasons[k] = "wide: opening"


def tidy_short_shots(angles: list, reasons: list, cuts: list[int], min_len: int) -> None:
    """Fold a shot shorter than min_len into the shot before or after it, but only where
    every jump cut it touches still lands on a change of angle."""
    for _round in range(len(angles)):
        changed = False
        rs = runs(angles)
        for i, (lab, a, b) in enumerate(rs):
            if lab is None or b - a >= min_len or len(rs) == 1:
                continue
            for j in (i - 1, i + 1):
                if not 0 <= j < len(rs) or rs[j][0] is None:
                    continue
                new, src = rs[j][0], rs[j][1]
                old = angles[a:b]
                angles[a:b] = [new] * (b - a)
                if all(angles[c - 1] != angles[c] for c in cuts if a <= c <= b and 0 < c < len(angles)):
                    reasons[a:b] = [reasons[src]] * (b - a)
                    changed = True
                    break
                angles[a:b] = old
            if changed:
                break
        if not changed:
            return


def to_shots(angles: list, reasons: list) -> list[Shot]:
    out = []
    for (lab, a, b) in runs(list(zip(angles, reasons))):
        ang, why = lab
        if out and out[-1].angle == ang:
            out[-1].end = b
            if out[-1].reason != why and why not in out[-1].reason.split(" + "):
                out[-1].reason += " + " + why
            continue
        out.append(Shot(a, b, ang, why))
    return out


def plan(levels: dict[str, list[float]], people: list[Person], wide: str | None,
         available: dict[str, list[bool]], switchable: list[bool], cuts: list[int],
         fps: float, settings: dict | None = None):
    s = dict(DEFAULTS)
    s.update(settings or {})
    pmap = {p.name: p for p in people}
    n = len(switchable)
    spk: list = [None] * n
    if s["mode"] == "cover_only":
        labels = [WIDE if wide else (people[0].name if people else WIDE)] * n
    elif levels and len(pmap) > 1:
        masks = speech_masks(levels, fps, s)
        spk = frame_speakers(levels, masks, s)
        labels = turns(spk, fps, s, has_wide=bool(wide))
    else:
        only = people[0].name if people else WIDE
        labels = [only] * n
    angles, reasons = to_angles(labels, pmap, wide, available, switchable)
    apply_lead(angles, reasons, int(s["lead_frames"]))
    enforce_min_shot(angles, reasons, max(1, round(s["min_shot"] * fps)))
    pause_frames: list[int] = []
    if levels and len(pmap) > 1:
        # pauses from the mics before short gaps are filled in (a breath inside a turn)
        raw = speech_masks(levels, fps, dict(s, fill_gap=0))
        pause_frames = pauses(frame_speakers(levels, raw, s), fps, s)
    if s["open_wide"] and s["mode"] != "cover_only":
        open_on_wide(angles, reasons, wide, available, pause_frames, fps, s)
    if s["mode"] == "variety":
        add_variety(angles, reasons, pmap, available, pause_frames, cuts, fps, s)
    cut_results = cover_jump_cuts(angles, reasons, cuts, pmap, wide, available, fps, s)
    tidy_short_shots(angles, reasons, cuts, max(1, round(s["min_shot"] * fps)))
    return to_shots(angles, reasons), cut_results
