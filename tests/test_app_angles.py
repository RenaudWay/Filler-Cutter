import json
import os
import sys
from pathlib import Path

import pytest

from app import angles as AN
from fillercut.anglecut.xmlmodel import load, video_angle_id

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import anglecut_fixture as fx  # noqa: E402


@pytest.fixture
def interview(tmp_path):
    d = tmp_path / "Talk"
    d.mkdir()
    paths = fx.make_audio(str(d))
    src = fx.make_fcpxml(str(d), paths)
    cut = d / "Talk (fillers cut v1).fcpxml"
    os.rename(src, cut)
    (d / "Talk (fillers cut v1, angles).fcpxml").write_text("an old hand-made file")
    return d


def test_latest_cut_is_the_highest_version_and_ignores_angles_files(interview):
    (interview / "Talk (fillers cut v2).fcpxml").write_text((interview / "Talk (fillers cut v1).fcpxml").read_text())
    (interview / "Talk (fillers cut v2) (angles).fcpxml").write_text("x")
    assert AN.latest_cut(interview).name == "Talk (fillers cut v2).fcpxml"


def test_latest_cut_none_before_make(tmp_path):
    assert AN.latest_cut(tmp_path) is None


def test_describe_and_guess(interview):
    desc = AN.describe(AN.latest_cut(interview))
    assert [a["name"] for a in desc["angles"]] == ["Cam A", "Cam B", "Cam C"]
    assert all(a["video"] and a["audio"] for a in desc["angles"])
    g = AN.guess(desc)
    assert g["roles"] == {"Cam A": "Host", "Cam B": "Guest", "Cam C": "Two-shot"}
    assert g["mics"] == {"Host": "Cam A", "Guest": "Cam B"}
    assert g["mode"] == "variety" and g["min_shot"] == 2.0 and g["lead_frames"] == 2
    assert g["cutaway_min"] == 3.0 and g["cutaway_max"] == 5.0 and g["cutaway_after"] == 6.0


def _choices(**kw):
    c = {"roles": {"1": "Host", "2": "Guest", "Z": "Guest close-up", "3": "Two-shot", "X": "Not used"},
         "mics": {"Host": "4", "Guest": "5"}, "mode": "variety",
         "cover": {"closeup": True, "wide": True, "listener": False},
         "open_wide": True, "both_wide": True, "ignore_short": True,
         "min_shot": 2.0, "cutaway_min": 3.0, "cutaway_max": 5.0, "cutaway_after": 6.0, "lead_frames": 2}
    c.update(kw)
    return c


def test_to_config_maps_roles_and_switches():
    cfg = AN.to_config(_choices())
    host, guest = cfg["people"]
    assert (host["name"], host["angle"], host["mic"]) == ("Host", "1", {"angle": "4", "channel": None})
    assert host["cover"] == ["3"] and host["variety"] == ["3"]
    assert guest["cover"] == ["Z", "3"] and guest["variety"] == ["Z", "3"]
    assert cfg["wide"] == "3"
    s = cfg["settings"]
    assert s["mode"] == "variety" and s["open_wide"] is True and s["min_turn"] == 1.0
    assert s["overlap_wide"] == 1.5 and s["cover_order"] == ["wide"]
    assert (s["min_shot"], s["cutaway_min"], s["cutaway_max"], s["cutaway_after"], s["lead_frames"]) == \
        (2.0, 3.0, 5.0, 6.0, 2)


def test_to_config_switches_off():
    cfg = AN.to_config(_choices(cover={"closeup": False, "wide": False, "listener": True},
                                both_wide=False, ignore_short=False))
    host, guest = cfg["people"]
    assert host["cover"] == [] and guest["variety"] == []
    s = cfg["settings"]
    assert s["overlap_wide"] >= 1e5 and s["min_turn"] == 0.3
    assert s["cover_order"] == ["reverse", "wide", "other"]


def test_to_config_needs_a_host_angle_and_uses_the_first():
    cfg = AN.to_config(_choices(roles={"1": "Host", "2": "Host", "3": "Guest"}))
    assert cfg["people"][0]["angle"] == "1" and cfg["wide"] is None
    with pytest.raises(AN.AnglesError, match="Host"):
        AN.to_config(_choices(roles={"1": "Guest"}))


def test_to_config_one_person_when_no_guest_mic():
    cfg = AN.to_config(_choices(mics={"Host": "4", "Guest": ""}))
    assert [p["name"] for p in cfg["people"]] == ["Host"]


def test_next_name_never_overwrites(interview):
    cut = AN.latest_cut(interview)
    a = AN.next_name(cut)
    assert a.name == "Talk (fillers cut v1) (angles).fcpxml"
    a.write_text("x")
    assert AN.next_name(cut).name == "Talk (fillers cut v1) (angles 2).fcpxml"


def _fixture_choices(interview):
    c = AN.guess(AN.describe(AN.latest_cut(interview)))
    return c


def test_preview_writes_nothing_but_the_report(interview):
    before = sorted(p.name for p in interview.iterdir())
    r = AN.run(interview, _fixture_choices(interview), make=False)
    assert r["shots"] and "file" not in r
    assert all(set(s) >= {"tc", "seconds", "angle", "reason"} for s in r["shots"])
    assert set(p.name for p in interview.iterdir()) - set(before) == {"report"}
    assert json.loads((interview / "report" / "angles choices.json").read_text())["mode"] == "variety"
    assert json.loads((interview / "report" / "angles.json").read_text())["wide"] == "Cam C"


def test_make_writes_a_new_file_and_every_jump_cut_changes_angle(interview):
    cut = AN.latest_cut(interview)
    old = cut.read_text()
    r = AN.run(interview, _fixture_choices(interview), make=True)
    out = Path(r["file"])
    assert out.name == "Talk (fillers cut v1) (angles).fcpxml" and out.exists()
    assert cut.read_text() == old
    assert (interview / "Talk (fillers cut v1, angles).fcpxml").read_text() == "an old hand-made file"
    p = load(str(out))
    assert p.tree.getroot().find(".//project").get("name") == "Talk (fillers cut v1) (angles)"
    pieces = p.mc_pieces()
    for a, b in zip(pieces, pieces[1:]):
        if a.src_start + a.duration != b.src_start:
            assert video_angle_id(a.elem) != video_angle_id(b.elem)
    r2 = AN.run(interview, _fixture_choices(interview), make=True)
    assert Path(r2["file"]).name == "Talk (fillers cut v1) (angles 2).fcpxml"


def test_missing_mic_media_says_drive(interview):
    os.remove(interview / "camA.wav")
    with pytest.raises(AN.AnglesError, match="drive"):
        AN.run(interview, _fixture_choices(interview), make=True)
    assert not (interview / "Talk (fillers cut v1) (angles).fcpxml").exists()


def test_guess_an_angle_on_the_same_camera_file_is_that_persons_close_up():
    desc = {"angles": [
        {"name": "1", "video": True, "audio": True, "files": ["CAM 1"]},
        {"name": "2", "video": True, "audio": True, "files": ["CAM 2"]},
        {"name": "Untitled Angle", "video": True, "audio": True, "files": ["CAM 2"]},
        {"name": "3", "video": True, "audio": True, "files": ["SPLIT"]},
        {"name": "4", "video": False, "audio": True, "files": ["mic 1"]},
        {"name": "5", "video": False, "audio": True, "files": ["mic 2"]}],
        "mics": ["1", "2", "Untitled Angle", "3", "4", "5"]}
    g = AN.guess(desc)
    assert g["roles"] == {"1": "Host", "2": "Guest", "Untitled Angle": "Guest close-up", "3": "Two-shot"}
    assert g["mics"] == {"Host": "4", "Guest": "5"}


# ---------- one Export (16 Dec): angles from the original project, and the "use" switch ----------

def _original(tmp_path):
    d = tmp_path / "Raw"
    d.mkdir()
    paths = fx.make_audio(str(d))
    os.rename(fx.make_fcpxml(str(d), paths), d / "Raw.fcpxml")
    return d


def test_source_is_the_newest_cut_else_the_original_project(interview, tmp_path):
    assert AN.source(interview).name == "Talk (fillers cut v1).fcpxml"
    d = _original(tmp_path)
    assert AN.source(d).name == "Raw.fcpxml"
    (tmp_path / "Nothing").mkdir()
    assert AN.source(tmp_path / "Nothing") is None


def test_angles_alone_from_the_original_lands_in_the_folder_named_after_it(tmp_path):
    d = _original(tmp_path)
    c = AN.guess(AN.describe(AN.source(d)))
    r = AN.run(d, c, make=True)
    assert Path(r["file"]).name == "Raw (angles).fcpxml"
    # our angles file is never taken for the original project
    assert AN.source(d).name == "Raw.fcpxml"


def test_bundle_project_name_comes_from_the_bundle(tmp_path):
    b = tmp_path / "Way 2.fcpxmld"
    b.mkdir()
    (b / "Info.fcpxml").write_text("x")
    assert AN.next_name(b / "Info.fcpxml", tmp_path).name == "Way 2 (angles).fcpxml"
    assert AN.next_name(b, tmp_path).name == "Way 2 (angles).fcpxml"


def test_use_switch_is_remembered_per_interview(interview):
    assert AN.uses_angles(interview) is False
    AN.set_use(interview, True)
    assert AN.uses_angles(interview) is True
    AN.set_use(interview, False)
    assert AN.uses_angles(interview) is False


def test_the_use_or_leave_out_choice_is_remembered_including_not_chosen_yet(interview):
    assert AN.use_choice(interview) is None          # neither key pressed yet
    AN.set_use(interview, False)
    assert AN.use_choice(interview) is False and AN.uses_angles(interview) is False
    AN.set_use(interview, True)
    assert AN.use_choice(interview) is True
