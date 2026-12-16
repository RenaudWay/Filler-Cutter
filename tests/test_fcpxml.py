from fractions import Fraction as F
from pathlib import Path

import pytest

from fillercut import fcpxml as X
from fillercut.timing import parse_time as P

FIX = Path(__file__).parent / "fixtures" / "multicam.fcpxml"


def spine_clips(tree):
    return [c for c in X.find_spine(tree)]


def summary(tree):
    return [(c.get("name"), P(c.get("offset")), P(c.get("start")), P(c.get("duration")))
            for c in spine_clips(tree)]


def sources(el):
    return [(s.get("angleID"), s.get("srcEnable")) for s in el.findall("mc-source")]


def test_sequence_info():
    info = X.sequence_info(X.load(FIX))
    assert info == {"frame": F(1, 25), "tc_start": F(0), "duration": F(30), "drop_frame": False}


def test_single_cut_splits_clip():
    t = X.apply_cuts(X.load(FIX), [(F(4), F(5))])
    s = summary(t)
    assert [x[1:] for x in s] == [
        (F(0), F(0), F(4)),
        (F(4), F(5), F(5)),
        (F(9), F(10), F(10)),
        (F(19), F(20), F(10)),
    ]
    assert X.sequence_info(t)["duration"] == F(29)


def test_cut_across_clip_boundary():
    orig = X.load(FIX)
    before = [sources(c) for c in spine_clips(orig)]
    t = X.apply_cuts(orig, [(F(9), F(11))])
    s = summary(t)
    assert [x[1:] for x in s] == [
        (F(0), F(0), F(9)),
        (F(9), F(11), F(9)),
        (F(18), F(20), F(10)),
    ]
    assert [sources(c) for c in spine_clips(t)] == before


def test_cut_at_timeline_start():
    t = X.apply_cuts(X.load(FIX), [(F(0), F(1)), (F(29), F(30))])
    s = summary(t)
    assert all(d > 0 for *_, d in s)
    assert s[0][1:] == (F(0), F(1), F(9))
    assert X.sequence_info(t)["duration"] == F(28)


def test_tcstart_nonzero():
    text = FIX.read_text()
    text = text.replace('tcStart="0s" tcFormat', 'tcStart="3600s" tcFormat')
    for o in ("0s", "10s", "20s"):
        text = text.replace(f'ref="r2" offset="{o}"', f'ref="r2" offset="{int(o[:-1]) + 3600}s"')
    t = X.apply_cuts(X.parse_string(text), [(F(4), F(5))])
    assert [P(c.get("offset")) - 3600 for c in spine_clips(t)] == [F(0), F(4), F(9), F(19)]


def test_connected_clip_in_cut_dropped():
    t = X.apply_cuts(X.load(FIX), [(F(1), F(3))])
    names = [ti.get("name") for c in spine_clips(t) for ti in c.findall("title")]
    assert names == ["Second Title"]


def test_connected_clip_shifted():
    t = X.apply_cuts(X.load(FIX), [(F(4), F(5))])
    first, second = spine_clips(t)[:2]
    assert [ti.get("name") for ti in first.findall("title")] == ["Lower Third"]
    assert [ti.get("name") for ti in second.findall("title")] == ["Second Title"]
    # connected offset is in parent's source time, unchanged
    assert second.find("title").get("offset") == "7s"


def test_save_keeps_doctype_and_renames(tmp_path):
    out = tmp_path / "o.fcpxml"
    X.save(X.apply_cuts(X.load(FIX), [(F(4), F(5))]), out)
    txt = out.read_text()
    assert txt.startswith('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>')
    assert 'name="Interview Edit (fillers cut)"' in txt


def test_load_fcpxmld_bundle(tmp_path):
    b = tmp_path / "Proj.fcpxmld"
    b.mkdir()
    (b / "Info.fcpxml").write_text(FIX.read_text())
    assert X.sequence_info(X.load(b))["duration"] == F(30)


SYNC = '''<?xml version="1.0"?>
<fcpxml version="1.11"><resources><format id="r1" frameDuration="1/25s"/></resources>
<library><event name="E"><project name="P"><sequence format="r1" duration="10s" tcStart="0s"><spine>
<sync-clip offset="0s" name="SC" start="10s" duration="10s">
  <adjust-volume><param name="amount"><fadeIn type="easeIn" duration="1s"/><fadeOut type="easeIn" duration="1s"/></param></adjust-volume>
  <asset-clip ref="r2" offset="10s" name="Cam" duration="20s"/>
  <asset-clip ref="r3" lane="-1" offset="5s" name="Recorder" duration="30s"/>
  <title ref="r5" lane="1" offset="14s" name="T" duration="1s"/>
</sync-clip>
</spine></sequence></project></event></library></fcpxml>'''


def test_sync_clip_keeps_component_audio_on_every_piece():
    t = X.apply_cuts(X.parse_string(SYNC), [(F(4), F(5))])
    pieces = spine_clips(t)
    assert len(pieces) == 2
    for p in pieces:
        assert [c.get("name") for c in p if c.get("lane") == "-1"] == ["Recorder"]


def test_fades_only_on_outer_pieces():
    t = X.apply_cuts(X.parse_string(SYNC), [(F(4), F(5))])
    first, last = spine_clips(t)
    assert first.find(".//fadeIn") is not None and first.find(".//fadeOut") is None
    assert last.find(".//fadeIn") is None and last.find(".//fadeOut") is not None


def test_connected_clip_in_cut_reanchored_not_dropped():
    # title anchored at source 14s; cut removes source 13.5..15 (project 3.5..5)
    t = X.apply_cuts(X.parse_string(SYNC), [(F(7, 2), F(5))])
    titles = [ti for p in spine_clips(t) for ti in p.findall("title")]
    assert len(titles) == 0 or (titles[0].get("offset") == "15s")
    # 1s title anchored 0.5s before its new anchor loses its overlap -> 1s - 1s = gone
    t2 = X.apply_cuts(X.load(FIX), [(F(3, 2), F(5, 2))])  # title at 2s, 1s long
    lt = [ti for c in spine_clips(t2) for ti in c.findall("title") if ti.get("name") == "Lower Third"]
    assert len(lt) == 1
    assert (P(lt[0].get("offset")), P(lt[0].get("duration"))) == (F(5, 2), F(1, 2))


def test_sequence_info_tc_format():
    assert X.sequence_info(X.load(FIX))["drop_frame"] is False


# --- pre-test fixes (26 Nov) ---

def _one_clip(attrs, extra=""):
    return f'''<?xml version="1.0"?>
<fcpxml version="1.11"><resources><format id="r1" frameDuration="1/25s"/></resources>
<library location="file:///Users/x/Movies/Old.fcpbundle/"><event name="E"><project name="P">
<sequence format="r1" duration="10s" tcStart="3600s"><spine>
<asset-clip ref="r2" offset="3600s" name="A" {attrs} duration="10s"/>{extra}
</spine></sequence></project></event></library></fcpxml>'''


def test_start_written_on_every_piece():
    t = X.apply_cuts(X.parse_string(_one_clip("")), [(F(4), F(5))])
    assert [p.get("start") for p in spine_clips(t)] == ["0s", "5s"]


def test_library_location_removed():
    t = X.apply_cuts(X.parse_string(_one_clip('start="100s"')), [(F(4), F(5))])
    assert t.getroot().find("library").get("location") is None


def test_jl_kept_on_outer_pieces():
    # J: audio starts 1s before video; L: audio runs 2s past video end
    clip = _one_clip('start="100s" audioStart="99s" audioDuration="13s"')
    t = X.apply_cuts(X.parse_string(clip), [(F(2), F(3)), (F(6), F(7))])
    got = [(P(p.get("start")), P(p.get("audioStart")), P(p.get("audioDuration")))
           for p in spine_clips(t)]
    assert got == [
        (F(100), F(99), F(3)),    # head: keeps J (99..102)
        (F(103), F(103), F(3)),   # interior: audio == video
        (F(107), F(107), F(5)),   # tail: keeps L (107..112)
    ]


def test_jl_head_cut_drops_j():
    clip = _one_clip('start="100s" audioStart="99s" audioDuration="11s"')
    t = X.apply_cuts(X.parse_string(clip), [(F(0), F(1))])
    (p,) = spine_clips(t)
    assert (P(p.get("audioStart")), P(p.get("audioDuration"))) == (F(101), F(9))


GAPS = '''<?xml version="1.0"?>
<fcpxml version="1.11"><resources><format id="r1" frameDuration="1/25s"/></resources>
<library><event name="E"><project name="P"><sequence format="r1" duration="10s" tcStart="0s"><spine>
<gap offset="0s" name="Gap" start="3600s" duration="10s">
  <mc-clip ref="r2" lane="1" offset="3600s" name="MC" start="0s" duration="10s"/>
</gap>
</spine></sequence></project></event></library></fcpxml>'''


def test_gap_only_spine_stops():
    with pytest.raises(ValueError, match="only gaps"):
        X.apply_cuts(X.parse_string(GAPS), [(F(4), F(5))])


def test_find_dtd(tmp_path):
    for n in (11, 13):
        (tmp_path / f"FCPXMLv1_{n}.dtd").write_text("")
    g = (str(tmp_path / "FCPXMLv1_*.dtd"),)
    assert X.find_dtd("1.11", g).endswith("FCPXMLv1_11.dtd")
    assert X.find_dtd("1.12", g) is None
    (tmp_path / "FCPXMLv1_13.dtd").unlink()
    assert X.find_dtd("1.11", g) is None  # older than 1.13: skip


def test_apply_cuts_keeps_project_id_used_by_projectRef():
    # test 3: <media projectRef="p1"> points at the project; FCP needs that id kept
    import xml.etree.ElementTree as ET
    tree = X.load(FIX)
    pr = tree.getroot().find(".//project")
    pr.set("id", "p9")
    ET.SubElement(tree.getroot().find("resources"), "media", {"id": "rx", "name": "c", "projectRef": "p9"})
    out = X.apply_cuts(tree, [(F(4), F(5))], name="P cut")
    pr2 = out.getroot().find(".//project")
    assert pr2.get("id") == "p9" and pr2.get("uid") is None


def test_apply_cuts_drops_unused_project_id():
    out = X.apply_cuts(X.load(FIX), [(F(4), F(5))])
    assert out.getroot().find(".//project").get("id") is None
