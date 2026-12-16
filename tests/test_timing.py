from fractions import Fraction as F

import pytest

from fillercut.timing import parse_time, format_time, cut_ranges

FR25 = F(1, 25)


def fl(s, e, keep=False):
    return {"start": s, "end": e, "keep": keep}


@pytest.mark.parametrize("s,v", [("1001/30000s", F(1001, 30000)), ("3600s", F(3600)), ("0s", F(0))])
def test_parse_format_roundtrip(s, v):
    assert parse_time(s) == v
    assert format_time(v) == s
    assert parse_time(None) == 0


def test_cut_snaps_inward():
    assert cut_ranges([fl(1.01, 1.53)], FR25, 1, 1, 2, F(100)) == [(F(27, 25), F(37, 25))]


def test_negative_padding_widens():
    # pre=-1: start 0.96 -> ceil 24/25 ; post=-1: end 1.57 -> floor 39/25
    assert cut_ranges([fl(1.0, 1.53)], FR25, -1, -1, 0, F(100)) == [(F(24, 25), F(39, 25))]


def test_merge_and_skip_tiny():
    cuts = cut_ranges([fl(1.0, 1.2), fl(1.24, 1.4)], FR25, 0, 0, 2, F(100))
    assert cuts == [(F(1), F(35, 25))]
    assert cut_ranges([fl(2.0, 2.02)], FR25, 0, 0, 2, F(100)) == []


def test_ntsc_exact():
    fr = F(1001, 30000)
    (a, b), = cut_ranges([fl(10.0, 10.5)], fr, 1, 1, 2, F(100))
    assert (a / fr).denominator == 1 and (b / fr).denominator == 1
    assert a > 10 and b < 10.5


def test_keep_skipped():
    assert cut_ranges([fl(1.0, 1.5, keep=True)], FR25, 0, 0, 2, F(100)) == []


def test_clamped_to_timeline():
    assert cut_ranges([fl(-0.1, 0.3), fl(9.8, 10.4)], FR25, 0, 0, 0, F(10)) == [
        (F(0), F(7, 25)), (F(245, 25), F(10))]


def test_cut_starting_within_merge_gap_of_the_start_runs_from_zero():
    # a cut that leaves 1 frame at the head (Podcast 4 v2: pre-show cut from 0.04 s)
    assert cut_ranges([fl(0.04, 5.0)], FR25, 0, 0, 2, F(100)) == [(F(0), F(5))]


def test_cut_ending_within_merge_gap_of_the_end_runs_to_the_end():
    assert cut_ranges([fl(90.0, 99.96)], FR25, 0, 0, 2, F(100)) == [(F(90), F(100))]


def test_cut_further_from_the_start_stays_put():
    assert cut_ranges([fl(0.2, 5.0)], FR25, 0, 0, 2, F(100)) == [(F(1, 5), F(5))]
