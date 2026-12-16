import itertools
import json
from datetime import datetime, timedelta

import pytest

from app.store import Store


@pytest.fixture
def env(tmp_path):
    root, bin_ = tmp_path / "Filler cutter", tmp_path / "To delete" / "Filler cutter"
    root.mkdir()
    t0 = datetime(2026, 11, 28, 9, 0, 0)
    tick = itertools.count()
    clock = lambda: t0 + timedelta(minutes=next(tick))

    def make(*names):
        for n in names:
            (root / n).mkdir()
            (root / n / "Interview.wav").write_bytes(b"RIFF" + n.encode())
    return root, bin_, clock, make


def _files(path):
    return sorted(p.name for p in path.rglob("*") if p.is_file())


def test_first_four_fill_slots_in_order(env):
    root, bin_, clock, make = env
    make("A", "B", "C", "D")
    s = Store(root, bin_, now=clock)
    for n in "ABCD":
        slot, moved = s.start(n, "Jo + Kim")
        assert moved is None
    assert [x.name for x in s.slots()] == ["A", "B", "C", "D"]
    assert [x.number for x in s.slots()] == [1, 2, 3, 4]


def test_fifth_moves_oldest_and_reuses_its_slot(env):
    root, bin_, clock, make = env
    make("A", "B", "C", "D", "E")
    s = Store(root, bin_, now=clock)
    for n in "ABCD":
        s.start(n, "")
    before = len(_files(root))
    slot, moved = s.start("E", "")
    assert moved == "A"
    assert slot.number == 1
    assert (bin_ / "A" / "Interview.wav").exists()
    assert not (root / "A").exists()
    assert len(_files(root)) + len(_files(bin_)) == before  # nothing removed from disk
    assert [x.name for x in s.slots()] == ["E", "B", "C", "D"]


def test_touch_changes_which_is_oldest(env):
    root, bin_, clock, make = env
    make("A", "B", "C", "D", "E")
    s = Store(root, bin_, now=clock)
    for n in "ABCD":
        s.start(n, "")
    s.touch("A")
    slot, moved = s.start("E", "")
    assert moved == "B" and slot.number == 2


def test_clash_in_to_delete_gets_the_date(env):
    root, bin_, clock, make = env
    make("A", "B", "C", "D", "E")
    (bin_ / "A").mkdir(parents=True)
    (bin_ / "A" / "old.txt").write_text("earlier")
    s = Store(root, bin_, now=clock)
    for n in "ABCDE":
        s.start(n, "")
    assert (bin_ / "A" / "old.txt").read_text() == "earlier"
    assert (bin_ / "A (moved 2026-11-28)" / "Interview.wav").exists()


def test_state_survives_a_new_store(env):
    root, bin_, clock, make = env
    make("A", "B")
    s = Store(root, bin_, now=clock)
    s.start("A", "Jo + Kim")
    s.update("A", status="REVIEW", mic="two", host_as="Sam Host", guest_as="Guest 3")
    s.start("B", "")
    s2 = Store(root, bin_, now=clock)
    a = s2.slot("A")
    assert (a.number, a.status, a.mic, a.host_as, a.guest_as, a.people) == \
        (1, "REVIEW", "two", "Sam Host", "Guest 3", "Jo + Kim")
    assert s2.slots()[2] is None and s2.slots()[3] is None


def test_corrupt_state_is_kept_and_slots_start_empty(env):
    root, bin_, clock, make = env
    (root / ".app").mkdir()
    (root / ".app" / "state.json").write_text("{not json")
    s = Store(root, bin_, now=clock)
    assert s.slots() == [None, None, None, None]
    assert (root / ".app" / "state (unreadable).json").read_text() == "{not json"


def test_new_folders_lists_unslotted_and_skips_app_folder(env):
    root, bin_, clock, make = env
    make("A", "Test ", "Brand new")
    s = Store(root, bin_, now=clock)
    s.start("A", "")
    assert sorted(s.new_folders()) == ["Brand new", "Test "]
    assert ".app" not in s.new_folders()


def test_restarting_an_interview_keeps_its_slot(env):
    root, bin_, clock, make = env
    make("A", "B")
    s = Store(root, bin_, now=clock)
    s.start("A", "")
    s.start("B", "")
    slot, moved = s.start("A", "again")
    assert slot.number == 1 and moved is None and slot.people == "again"


def test_settings_are_saved(env):
    root, bin_, clock, make = env
    s = Store(root, bin_, now=clock)
    assert s.get("claude_on", True) is True
    s.set("theme", "system")
    assert Store(root, bin_, now=clock).get("theme") == "system"
    assert json.loads((root / ".app" / "state.json").read_text())["settings"]["theme"] == "system"


def test_to_delete_inside_the_interviews_folder_is_not_an_interview(tmp_path):
    # 16 Dec: Movies/Filler Cutter Files holds the interviews and its own "To delete"
    root = tmp_path / "Filler Cutter Files"
    make = root / "Way 2"; make.mkdir(parents=True)
    (root / "To delete" / "Old one").mkdir(parents=True)
    st = Store(root, root / "To delete")
    assert st.new_folders() == ["Way 2"]
    assert st.is_interview(root / "Way 2") and not st.is_interview(root / "To delete")
