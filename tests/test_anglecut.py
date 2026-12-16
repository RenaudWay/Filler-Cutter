import json
import os
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction

import pytest

from fillercut.anglecut import planner
from fillercut.anglecut.cli import availability, main
from fillercut.anglecut.levels import frame_levels
from fillercut.anglecut.planner import Person
from fillercut.anglecut.xmlmodel import find_jump_cuts, load, video_angle_id

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import anglecut_fixture as fx  # noqa: E402

FPS = 25


@pytest.fixture
def media(tmp_path):
    paths = fx.make_audio(str(tmp_path))
    return tmp_path, paths


@pytest.fixture
def project_path(media):
    folder, paths = media
    return fx.make_fcpxml(str(folder), paths)


def angle_at(xml_path, seconds):
    """Video angle name on screen at a timeline time (seconds) in an output file."""
    p = load(xml_path)
    for piece in p.mc_pieces():
        if piece.tl_start <= Fraction(seconds) < piece.tl_end:
            return piece.multicam.angle_by_id(video_angle_id(piece.elem)).name
    return None


# ---------- reading the FCPXML ----------

def test_load_pieces_and_jump_cuts(project_path):
    p = load(project_path)
    assert p.frame == Fraction(1, 25)
    assert p.tc_start == 3600
    assert [float(x.tl_start) for x in p.mc_pieces()] == [0.0, 12.0, 14.4, 19.2]
    assert [float(c) for c in find_jump_cuts(p)] == [12.0, 14.4, 19.2]
    assert set(p.multicams["r2"].angles) == {"Cam A", "Cam B", "Cam C"}


def test_no_jump_cut_when_source_continues(media):
    folder, paths = media
    path = fx.make_fcpxml(str(folder), paths, pieces=[(0, 10), (10, 20)])
    assert find_jump_cuts(load(path)) == []


def test_angle_item_file_time_uses_asset_timecode(project_path):
    p = load(project_path)
    item = p.multicams["r2"].angles["Cam A"].item_at(Fraction(5))
    assert item.file_time(Fraction(5)) == 5  # clip start 3600s - asset start 3600s + 5


# ---------- mic levels across cuts ----------

def test_levels_follow_the_cut(project_path):
    p = load(project_path)
    wayne = frame_levels(p, {"angle": "Cam A"})
    guest = frame_levels(p, {"angle": "Cam B"})
    k = lambda s: int(s * FPS)  # noqa: E731
    assert wayne[k(2)] > -30 and guest[k(2)] < wayne[k(2)] - 10      # Wayne talking
    assert guest[k(10)] > -30 and wayne[k(10)] < guest[k(10)] - 10   # Guest talking
    # timeline 14.5 s = multicam 15.3 s: Wayne again (the switch at 15.0 was cut out)
    assert wayne[k(14.5)] > guest[k(14.5)] + 10


def test_timeline_wav_mode(tmp_path, media):
    folder, paths = media
    path = fx.make_fcpxml(str(folder), paths, pieces=[(0, 30)])
    p = load(path)
    a = frame_levels(p, {"angle": "Cam A"})
    b = frame_levels(p, {"file": paths["camA.wav"]})
    assert max(abs(x - y) for x, y in zip(a, b)) < 0.01


# ---------- planner rules (no media) ----------

def _flat(n, angles=("A", "B", "C")):
    return {a: [True] * n for a in angles}, [True] * n


def test_min_shot_merges_flicker():
    ang = ["A"] * 50 + ["B"] * 10 + ["A"] * 50
    rs = ["x"] * len(ang)
    planner.enforce_min_shot(ang, rs, 25)
    assert set(ang) == {"A"}


def test_interjection_does_not_take_the_shot():
    s = dict(planner.DEFAULTS)
    spk = ["W"] * 100 + ["G"] * 10 + ["W"] * 100
    labels = planner.turns(spk, FPS, s, has_wide=True)
    assert set(labels) == {"W"}


def test_long_overlap_goes_wide_short_overlap_holds():
    s = dict(planner.DEFAULTS)
    spk = ["W"] * 100 + [planner.OVERLAP] * 50 + ["G"] * 100 + [planner.OVERLAP] * 10 + ["G"] * 50
    labels = planner.turns(spk, FPS, s, has_wide=True)
    assert labels[120] == planner.WIDE
    assert labels[255] == "G"


def test_jump_cut_gets_cover_angle():
    n = 300
    avail, sw = _flat(n)
    people = {"W": Person("W", "A"), "G": Person("G", "B")}
    ang = ["A"] * n
    rs = ["speaker:W"] * n
    res = planner.cover_jump_cuts(ang, rs, [100], people, "C", avail, FPS, dict(planner.DEFAULTS))
    assert res[0].status == "cover:B"          # reverse first, as asked
    assert ang[99] == "A" and ang[100] == "B" and ang[100 + 49] == "B" and ang[150] == "A"


def test_cover_respects_cover_order_setting():
    n = 300
    avail, _ = _flat(n)
    people = {"W": Person("W", "A"), "G": Person("G", "B")}
    ang, rs = ["A"] * n, ["speaker:W"] * n
    s = dict(planner.DEFAULTS, cover_order=["wide", "reverse"])
    res = planner.cover_jump_cuts(ang, rs, [100], people, "C", avail, FPS, s)
    assert res[0].status == "cover:C"


def test_cover_skips_angle_without_video():
    n = 300
    avail, _ = _flat(n)
    avail["B"] = [False] * n  # guest camera stopped recording
    people = {"W": Person("W", "A"), "G": Person("G", "B")}
    ang, rs = ["A"] * n, ["speaker:W"] * n
    res = planner.cover_jump_cuts(ang, rs, [100], people, "C", avail, FPS, dict(planner.DEFAULTS))
    assert res[0].status == "cover:C"


def test_no_other_angle_reports_uncovered():
    n = 300
    avail = {"A": [True] * n}
    people = {"W": Person("W", "A")}
    ang, rs = ["A"] * n, ["speaker:W"] * n
    res = planner.cover_jump_cuts(ang, rs, [100], people, None, avail, FPS, dict(planner.DEFAULTS))
    assert res[0].status.startswith("uncovered")


def test_nearby_speaker_switch_snaps_onto_cut():
    n = 300
    avail, _ = _flat(n)
    people = {"W": Person("W", "A"), "G": Person("G", "B")}
    ang = ["A"] * 108 + ["B"] * 192     # switch 8 frames after the cut
    rs = ["speaker:W"] * 108 + ["speaker:G"] * 192
    res = planner.cover_jump_cuts(ang, rs, [100], people, "C", avail, FPS, dict(planner.DEFAULTS))
    assert res[0].status == "speaker switch moved onto cut"
    assert ang[99] == "A" and ang[100] == "B"


def test_cuts_close_together_cover_ends_at_next_cut():
    n = 400
    avail, _ = _flat(n)
    people = {"W": Person("W", "A"), "G": Person("G", "B")}
    ang, rs = ["A"] * n, ["speaker:W"] * n
    res = planner.cover_jump_cuts(ang, rs, [100, 130], people, "C", avail, FPS,
                                  dict(planner.DEFAULTS))
    # 30 frames (1.2 s) apart: cover A->B at 100, back B->A at 130; both hidden.
    assert ang[100] == "B" and ang[129] == "B" and ang[130] == "A"
    assert [r.status for r in res] == ["cover:B", "already different"]


def test_cuts_too_close_are_reported():
    n = 400
    avail, _ = _flat(n)
    people = {"W": Person("W", "A"), "G": Person("G", "B")}
    ang, rs = ["A"] * n, ["speaker:W"] * n
    res = planner.cover_jump_cuts(ang, rs, [100, 105], people, "C", avail, FPS,
                                  dict(planner.DEFAULTS))
    assert res[1].status.startswith("jump on B")


# ---------- end to end: setup, plan, apply ----------

def test_setup_lists_angles(project_path, tmp_path, capsys):
    out = tmp_path / "cfg.json"
    assert main(["setup", project_path, "-o", str(out)]) == 0
    cfg = json.loads(out.read_text())
    assert [p["angle"] for p in cfg["people"]] == ["Cam A", "Cam B"]
    assert cfg["wide"] == "Cam C"
    assert "Cam A" in capsys.readouterr().out


def test_plan_and_apply_end_to_end(project_path, tmp_path):
    cfg = fx.make_config(str(tmp_path))
    shots = tmp_path / "shots.json"
    out = tmp_path / "Interview (angles).fcpxml"
    assert main(["plan", project_path, "--config", cfg, "-o", str(shots),
                 "--csv", str(tmp_path / "shots.csv")]) == 0
    data = json.loads(shots.read_text())
    results = {c["tc"]: c["result"] for c in data["jump_cuts"]}

    assert main(["apply", project_path, str(shots), "-o", str(out)]) == 0
    assert angle_at(out, 3) == "Cam A"          # Wayne talking
    assert angle_at(out, 10) == "Cam B"         # Guest talking, Wayne's "yeah" at 11 ignored
    assert angle_at(out, 11.2) == "Cam B"
    # cut at 12.0 (guest on both sides) is covered; the cover avoids Cam A because
    # Wayne's own shot starts at the 14.4 cut
    assert angle_at(out, 12.5) == "Cam C"
    assert angle_at(out, 15) == "Cam A"         # Wayne starts exactly on the 14.4 cut
    assert angle_at(out, 20) == "Cam B"         # cut at 19.2 inside Wayne's turn -> reverse
    assert angle_at(out, 24) == "Cam C"         # both talking for 3 s -> wide
    assert angle_at(out, 27) == "Cam A"
    assert all(not r.startswith(("uncovered", "jump on")) for r in results.values()), results

    # Every jump cut now changes angle.
    p = load(str(out))
    pieces = p.mc_pieces()
    for a, b in zip(pieces, pieces[1:]):
        if a.src_start + a.duration != b.src_start:
            assert video_angle_id(a.elem) != video_angle_id(b.elem)


def test_apply_keeps_audio_timeline_and_input(project_path, tmp_path):
    before = open(project_path).read()
    cfg = fx.make_config(str(tmp_path))
    shots = tmp_path / "shots.json"
    out = tmp_path / "out.fcpxml"
    main(["plan", project_path, "--config", cfg, "-o", str(shots)])
    main(["apply", project_path, str(shots), "-o", str(out)])
    assert open(project_path).read() == before
    src, res = load(project_path), load(str(out))
    assert res.duration == src.duration
    # Pieces still tile the timeline exactly and source times are continuous inside each original clip.
    t = Fraction(0)
    for p in res.pieces:
        assert p.tl_start == t
        t = p.tl_end
    for p in res.mc_pieces():
        srcs = p.elem.findall("mc-source")
        audio = [s for s in srcs if s.get("srcEnable") in ("audio", "all")]
        assert audio and all(s.get("angleID") == "AAA" for s in audio)  # audio untouched
    text = out.read_text()
    assert text.startswith('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>')
    root = ET.parse(str(out)).getroot()
    assert root.find(".//library").get("location") is None
    assert root.find(".//project").get("name") == "Interview (angles)"


def test_apply_refuses_overwrite(project_path, tmp_path):
    cfg = fx.make_config(str(tmp_path))
    shots = tmp_path / "shots.json"
    main(["plan", project_path, "--config", cfg, "-o", str(shots)])
    assert main(["apply", project_path, str(shots), "-o", project_path]) == 2


def test_video_only_source_is_switched(media, tmp_path):
    folder, paths = media
    path = fx.make_fcpxml(str(folder), paths, src_enable_all=False)
    cfg = fx.make_config(str(tmp_path))
    shots = tmp_path / "shots.json"
    out = tmp_path / "out.fcpxml"
    main(["plan", path, "--config", cfg, "-o", str(shots)])
    main(["apply", path, str(shots), "-o", str(out)])
    assert angle_at(out, 10) == "Cam B"
    for p in load(str(out)).mc_pieces():
        assert len(p.elem.findall("mc-source")) == 2


def test_connected_title_and_marker_stay_once(media, tmp_path):
    folder, paths = media
    extra = ('<title ref="r1" lane="1" offset="9s" duration="2s" name="Lower third"/>'
             '<marker start="3s" duration="1/25s" value="Intro"/>')
    path = fx.make_fcpxml(str(folder), paths, extra_piece_xml=extra)
    cfg = fx.make_config(str(tmp_path))
    shots = tmp_path / "shots.json"
    out = tmp_path / "out.fcpxml"
    main(["plan", path, "--config", cfg, "-o", str(shots)])
    main(["apply", path, str(shots), "-o", str(out)])
    root = ET.parse(str(out)).getroot()
    titles = root.findall(".//spine/mc-clip/title")
    markers = root.findall(".//spine/mc-clip/marker")
    assert len(titles) == 1 and len(markers) == 1
    # The title sits in the piece whose source range contains 9 s.
    for clip in root.findall(".//spine/mc-clip"):
        if clip.find("title") is not None:
            s = Fraction(clip.get("start")[:-1])
            d = Fraction(clip.get("duration")[:-1])
            assert s <= 9 < s + d


def test_third_camera_that_stops_is_not_used_after(media, tmp_path):
    folder, paths = media
    path = fx.make_fcpxml(str(folder), paths, camc_until=10)
    p = load(path)
    avail, sw = availability(p)
    assert avail["Cam C"][int(5 * FPS)] and not avail["Cam C"][int(12 * FPS)]
    cfg = fx.make_config(str(tmp_path))
    shots = tmp_path / "shots.json"
    out = tmp_path / "out.fcpxml"
    main(["plan", path, "--config", cfg, "-o", str(shots)])
    main(["apply", path, str(shots), "-o", str(out)])
    for t in (12.5, 24):
        assert angle_at(out, t) != "Cam C"


def test_switch_just_before_cut_doesnt_leave_a_sliver():
    n = 300
    avail, _ = _flat(n)
    people = {"W": Person("W", "A"), "G": Person("G", "B")}
    ang = ["B"] * 90 + ["A"] * 210       # Wayne starts 10 frames before a cut at 100
    rs = ["speaker:G"] * 90 + ["speaker:W"] * 210
    s = dict(planner.DEFAULTS, snap=0.2)  # too far for the first pass
    res = planner.cover_jump_cuts(ang, rs, [100], people, "C", avail, FPS, s)
    assert res[0].status == "speaker switch moved onto cut"
    assert ang[99] == "B" and ang[100] == "A"



def test_asset_without_hasvideo_is_audio_only(project_path):
    # FCP leaves hasVideo out for audio-only files (Podcast 4's mic MP3s)
    text = open(project_path).read()
    old = 'name="camC.wav" start="3600s" duration="30s" hasVideo="1" '
    assert old in text
    open(project_path, "w").write(text.replace(old, 'name="camC.wav" start="3600s" duration="30s" '))
    mc = next(iter(load(project_path).multicams.values()))
    assert not any(i.has_video for i in mc.angles["Cam C"].items)
    assert all(i.has_video for i in mc.angles["Cam A"].items)


# ---------- variety, open on the two-shot, cut modes (11 Dec) ----------

def _runs_ok(ang, min_len):
    return all(b - a >= min_len for _lab, a, b in planner.runs(ang))


def test_pauses_are_switch_points_lead_frames_before_speech():
    s = dict(planner.DEFAULTS)
    spk = ["W"] * 50 + [None] * 20 + ["W"] * 50 + [None] * 3 + ["G"] * 50
    assert planner.pauses(spk, FPS, s) == [70 - s["lead_frames"]]


def test_variety_cuts_away_at_a_pause_after_cutaway_after():
    n = 600
    avail, _ = _flat(n)
    people = {"W": Person("W", "A", variety=["C"])}
    ang, rs = ["A"] * n, ["speaker:W"] * n
    planner.add_variety(ang, rs, people, avail, [100, 200, 400], [], FPS, dict(planner.DEFAULTS))
    assert ang[199] == "A" and set(ang[200:325]) == {"C"} and ang[325] == "A"
    assert rs[200].startswith("variety")


def test_variety_alternates_the_persons_variety_angles():
    n = 1200
    avail, _ = _flat(n, "ABCD")
    people = {"W": Person("W", "A", variety=["C", "D"])}
    ang, rs = ["A"] * n, ["speaker:W"] * n
    planner.add_variety(ang, rs, people, avail, [200, 600, 1000], [], FPS, dict(planner.DEFAULTS))
    assert (ang[250], ang[650], ang[1050]) == ("C", "D", "C")


def test_variety_never_shorter_than_min_shot_and_every_cut_changes_angle():
    n = 900
    avail, _ = _flat(n)
    people = {"W": Person("W", "A", variety=["C"]), "G": Person("G", "B")}
    ang, rs = ["A"] * n, ["speaker:W"] * n
    s = dict(planner.DEFAULTS)
    cuts = [100, 330, 700]
    planner.add_variety(ang, rs, people, avail, [200, 500], cuts, FPS, s)
    planner.cover_jump_cuts(ang, rs, cuts, people, "C", avail, FPS, s)
    assert all(ang[c - 1] != ang[c] for c in cuts)
    assert _runs_ok(ang, round(s["min_shot"] * FPS))


def test_open_on_wide_holds_two_shot_until_first_pause_after_cutaway_after():
    n = 600
    avail, _ = _flat(n)
    ang = ["A"] * 300 + ["B"] * 300
    rs = ["speaker:W"] * 300 + ["speaker:G"] * 300
    planner.open_on_wide(ang, rs, "C", avail, [100, 180], FPS, dict(planner.DEFAULTS))
    assert set(ang[:180]) == {"C"} and ang[180] == "A" and ang[300] == "B"


def test_cover_only_mode_stays_on_wide_except_jump_cuts():
    n = 300
    avail, sw = _flat(n)
    people = [Person("W", "A"), Person("G", "B")]
    shots, res = planner.plan({}, people, "C", avail, sw, [100], FPS, {"mode": "cover_only"})
    on = lambda k: next(x.angle for x in shots if x.start <= k < x.end)  # noqa: E731
    assert on(0) == "C" and on(100) != "C" and on(299) == "C"


def test_plan_reads_variety_from_config(project_path, tmp_path, capsys):
    cfg = json.loads(open(fx.make_config(str(tmp_path))).read())
    cfg["people"][0]["variety"] = ["No Such Angle"]
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(cfg))
    assert main(["plan", project_path, "--config", str(bad), "-o", str(tmp_path / "s.json")]) == 2
    assert "No Such Angle" in capsys.readouterr().err


def test_variety_uses_short_pauses_that_the_turn_smoothing_fills():
    n = 500
    avail, sw = _flat(n)
    w = [-20.0] * 400 + [-70.0] * 100
    w[250:260] = [-70.0] * 10          # a 0.4 s breath inside the turn
    levels = {"W": w, "G": [-70.0] * n}
    people = [Person("W", "A", variety=["C"]), Person("G", "B")]
    shots, _ = planner.plan(levels, people, "C", avail, sw, [], FPS, {"mode": "variety"})
    on = lambda k: next(x.angle for x in shots if x.start <= k < x.end)  # noqa: E731
    assert on(100) == "A" and on(300) == "C"


def test_tidy_folds_a_short_shot_into_a_neighbour_keeping_jump_cuts_hidden():
    ang = ["A"] * 100 + ["B"] * 27 + ["C"] * 50 + ["B"] * 200
    rs = ["x"] * len(ang)
    planner.tidy_short_shots(ang, rs, [127], 50)
    assert ang[110] == "A" and ang[126] != ang[127]
    assert all(b - a >= 50 for _l, a, b in planner.runs(ang))


def test_tidy_leaves_a_short_shot_when_folding_would_show_a_jump_cut():
    ang = ["A"] * 100 + ["B"] * 27 + ["A"] * 100
    rs = ["x"] * len(ang)
    planner.tidy_short_shots(ang, rs, [100, 127], 50)
    assert ang[100:127] == ["B"] * 27
