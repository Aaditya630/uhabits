"""Ports of Loop's existing Kotlin statistics tests and date helpers."""

from __future__ import annotations

import math
from datetime import date

import pytest

from loop_mcp import states, statistics
from loop_mcp.statistics import (
    NO,
    SKIP,
    UNKNOWN,
    YES_AUTO,
    YES_MANUAL,
    Entry,
    EntryList,
    Frequency,
    Habit,
    Interval,
    build_entries_from_interval,
    build_intervals,
    day_from_date,
    day_from_iso,
    grouped_sum,
    iso_from_day,
    snap_intervals_together,
    truncate_day,
)

TODAY = 0  # arbitrary fixed day index; names below are relative days ago
EPS = 1e-6


def ago(days_ago: int) -> int:
    return TODAY - days_ago


def habit(**kwargs) -> Habit:
    return Habit(**kwargs)


def check_scores(habit: Habit, expected: list[float]) -> None:
    for i, want in enumerate(expected):
        got = habit.scores.get(TODAY - i).value
        assert math.isclose(got, want, rel_tol=0, abs_tol=EPS), (i, got, want)


def test_entry_list_basics_and_get_by_interval():
    entries = EntryList()
    assert entries.get(TODAY) == Entry(TODAY, UNKNOWN)
    entries.add(Entry(TODAY, 10))
    entries.add(Entry(TODAY, 15))
    entries.add(Entry(TODAY - 5, 20))
    entries.add(Entry(TODAY - 8, 30))
    assert entries.get(TODAY).value == 15
    known = entries.get_known()
    assert [e.timestamp for e in known] == [TODAY, TODAY - 5, TODAY - 8]
    interval = entries.get_by_interval(TODAY - 5, TODAY)
    assert len(interval) == 6
    assert interval[0] == Entry(TODAY, 15)
    assert interval[1] == Entry(TODAY - 1, UNKNOWN)
    assert interval[5] == Entry(TODAY - 5, 20)


def test_compute_boolean_matches_kotlin_test():
    # Port of EntryListTest.testComputeBoolean
    original = EntryList()
    original.add(Entry(ago(4), YES_MANUAL))
    original.add(Entry(ago(9), YES_MANUAL))
    original.add(Entry(ago(10), YES_MANUAL))
    computed = EntryList()
    computed.recompute_from(original, Frequency(1, 3), is_numerical=False)
    expected = [
        Entry(ago(2), YES_AUTO),
        Entry(ago(3), YES_AUTO),
        Entry(ago(4), YES_MANUAL),
        Entry(ago(7), YES_AUTO),
        Entry(ago(8), YES_AUTO),
        Entry(ago(9), YES_MANUAL),
        Entry(ago(10), YES_MANUAL),
        Entry(ago(11), YES_AUTO),
        Entry(ago(12), YES_AUTO),
    ]
    assert computed.get_known() == expected
    computed.recompute_from(EntryList(), Frequency(1, 3), is_numerical=False)
    assert computed.get_known() == []


def test_compute_numerical_matches_kotlin_test():
    original = EntryList()
    original.add(Entry(ago(4), 100))
    original.add(Entry(ago(9), 200))
    original.add(Entry(ago(10), 300))
    computed = EntryList()
    computed.recompute_from(original, Frequency(1, 1), is_numerical=True)
    assert computed.get_known() == [
        Entry(ago(4), 100),
        Entry(ago(9), 200),
        Entry(ago(10), 300),
    ]


def test_build_entries_from_interval_matches_kotlin_test():
    # day(offset) = today - offset, exactly like EntryListTest.
    def day(offset: int) -> int:
        return TODAY - offset

    entries = [
        Entry(day(1), YES_MANUAL),
        Entry(day(2), NO, "Test"),
        Entry(day(4), NO),
        Entry(day(5), YES_MANUAL),
        Entry(day(10), YES_MANUAL),
        Entry(day(11), NO),
    ]
    intervals = [
        Interval(day(2), day(2), day(1)),
        Interval(day(6), day(5), day(4)),
        Interval(day(10), day(8), day(8)),
    ]
    expected = [
        Entry(day(1), YES_MANUAL),
        Entry(day(2), YES_AUTO, "Test"),
        Entry(day(3), UNKNOWN),
        Entry(day(4), YES_AUTO),
        Entry(day(5), YES_MANUAL),
        Entry(day(6), YES_AUTO),
        Entry(day(7), UNKNOWN),
        Entry(day(8), YES_AUTO),
        Entry(day(9), YES_AUTO),
        Entry(day(10), YES_MANUAL),
        Entry(day(11), NO),
    ]
    assert build_entries_from_interval(entries, intervals) == expected


def test_snap_intervals_matches_kotlin_tests():
    # Port of EntryListTest.testSnapIntervalsTogether1 (day() = today - offset).
    def day(offset: int) -> int:
        return TODAY - offset

    original = [
        Interval(day(8), day(8), day(2)),
        Interval(day(12), day(12), day(6)),
        Interval(day(20), day(20), day(14)),
        Interval(day(27), day(27), day(21)),
    ]
    snap_intervals_together(original)
    assert original == [
        Interval(day(8), day(8), day(2)),
        Interval(day(15), day(12), day(9)),
        Interval(day(22), day(20), day(16)),
        Interval(day(29), day(27), day(23)),
    ]

    original2 = [
        Interval(day(6), day(4), day(0)),
        Interval(day(11), day(8), day(5)),
    ]
    snap_intervals_together(original2)
    assert original2 == [
        Interval(day(6), day(4), day(0)),
        Interval(day(13), day(8), day(7)),
    ]


def test_build_intervals_matches_kotlin_tests():
    def day(offset: int) -> int:
        return TODAY - offset

    entries = [Entry(day(8), YES_MANUAL), Entry(day(18), YES_MANUAL), Entry(day(23), YES_MANUAL)]
    assert build_intervals(Frequency(1, 7), entries) == [
        Interval(day(8), day(8), day(2)),
        Interval(day(18), day(18), day(12)),
        Interval(day(23), day(23), day(17)),
    ]
    assert build_intervals(Frequency(1, 1), entries) == [
        Interval(day(8), day(8), day(8)),
        Interval(day(18), day(18), day(18)),
        Interval(day(23), day(23), day(23)),
    ]
    entries2 = [
        Entry(day(8), YES_MANUAL),
        Entry(day(15), YES_MANUAL),
        Entry(day(18), YES_MANUAL),
        Entry(day(22), YES_MANUAL),
        Entry(day(23), YES_MANUAL),
    ]
    assert build_intervals(Frequency(2, 7), entries2) == [
        Interval(day(18), day(15), day(12)),
        Interval(day(22), day(18), day(16)),
        Interval(day(23), day(22), day(17)),
    ]
    entries3 = [Entry(day(10), YES_MANUAL), Entry(day(20), SKIP), Entry(day(30), YES_MANUAL)]
    assert build_intervals(Frequency(1, 3), entries3) == [
        Interval(day(10), day(10), day(8)),
        Interval(day(30), day(30), day(28)),
    ]


def test_grouped_sum_matches_kotlin_tests():
    offsets = [
        0, 5, 9, 15, 17, 21, 23, 27, 28, 35, 41, 45, 47, 53, 56, 62, 70, 73, 78,
        83, 86, 94, 101, 106, 113, 114, 120, 126, 130, 133, 141, 143, 148, 151,
        157, 164, 166, 171, 173, 176, 179, 183, 191, 259, 264, 268, 270, 275, 282,
        284, 289, 295, 302, 306, 310, 315, 323, 325, 328, 335, 343, 349, 351, 353,
        357, 359, 360, 367, 372, 376, 380, 385, 393, 400, 404, 412, 415, 418, 422,
        425, 433, 437, 444, 449, 455, 460, 462, 465, 470, 471, 479, 481, 485, 489,
        494, 495, 500, 501, 503, 507,
    ]
    values = [
        230, 306, 148, 281, 134, 285, 104, 158, 325, 236, 303, 210, 118, 124, 301,
        201, 156, 376, 347, 367, 396, 134, 160, 381, 155, 354, 231, 134, 164, 354,
        236, 398, 199, 221, 208, 397, 253, 276, 214, 341, 299, 221, 353, 250, 341,
        168, 374, 205, 182, 217, 297, 321, 104, 237, 294, 110, 136, 229, 102, 271,
        250, 294, 158, 319, 379, 126, 282, 155, 288, 159, 215, 247, 207, 226, 244,
        158, 371, 219, 272, 228, 350, 153, 356, 279, 394, 202, 213, 214, 112, 248,
        139, 245, 165, 256, 370, 187, 208, 231, 341, 312,
    ]
    reference = day_from_iso("2014-06-01")
    num_entries = [Entry(reference - off, val) for off, val in zip(offsets, values)]
    bool_entries = [Entry(reference - off, YES_MANUAL) for off in offsets]

    by_month = grouped_sum(num_entries, "MONTH", is_numerical=True)
    assert len(by_month) == 17
    assert by_month[0] == Entry(day_from_iso("2014-06-01"), 230)
    assert by_month[6] == Entry(day_from_iso("2013-12-01"), 1988)
    assert by_month[12] == Entry(day_from_iso("2013-05-01"), 1271)

    by_quarter = grouped_sum(num_entries, "QUARTER", is_numerical=True)
    assert len(by_quarter) == 6
    assert by_quarter[0] == Entry(day_from_iso("2014-04-01"), 3263)
    assert by_quarter[3] == Entry(day_from_iso("2013-07-01"), 3838)
    assert by_quarter[5] == Entry(day_from_iso("2013-01-01"), 4975)

    by_year = grouped_sum(num_entries, "YEAR", is_numerical=True)
    assert by_year == [
        Entry(day_from_iso("2014-01-01"), 8227),
        Entry(day_from_iso("2013-01-01"), 16172),
    ]

    by_month_bool = grouped_sum(bool_entries, "MONTH", is_numerical=False)
    assert len(by_month_bool) == 17
    assert by_month_bool[0] == Entry(day_from_iso("2014-06-01"), 1000)
    assert by_month_bool[6] == Entry(day_from_iso("2013-12-01"), 7000)
    assert by_month_bool[12] == Entry(day_from_iso("2013-05-01"), 6000)
    assert grouped_sum(bool_entries, "QUARTER", is_numerical=False)[0].value == 15000
    assert grouped_sum(bool_entries, "YEAR", is_numerical=False) == [
        Entry(day_from_iso("2014-01-01"), 34000),
        Entry(day_from_iso("2013-01-01"), 66000),
    ]


def test_weekday_frequency_counts_skips_for_numerical_like_kotlin():
    entries = EntryList()
    entries.add(Entry(day_from_iso("2015-01-03"), YES_MANUAL))  # Saturday
    entries.add(Entry(day_from_iso("2015-01-04"), YES_MANUAL))  # Sunday
    entries.add(Entry(day_from_iso("2015-01-05"), SKIP))
    bool_counts = entries.compute_weekday_frequency(is_numerical=False)
    num_counts = entries.compute_weekday_frequency(is_numerical=True)
    jan = day_from_iso("2015-01-01")
    assert bool_counts[jan] == [1, 1, 0, 0, 0, 0, 0]
    assert num_counts[jan] == [2, 2, 3, 0, 0, 0, 0]


def test_daily_yes_no_score_matches_kotlin_test():
    # Port of YesNoScoreListTest.test_getValue: check(0, 20).
    h = habit(frequency=Frequency(1, 1))
    for days_ago in range(0, 20):
        h.original_entries.add(Entry(TODAY - days_ago, YES_MANUAL))
    h.recompute(TODAY)
    expected = [
        0.655747, 0.636894, 0.617008, 0.596033, 0.573910, 0.550574, 0.525961,
        0.500000, 0.472617, 0.443734, 0.413270, 0.381137, 0.347244, 0.311495,
        0.273788, 0.234017, 0.192067, 0.147820, 0.101149, 0.051922, 0.000000,
        0.000000, 0.000000,
    ]
    check_scores(h, expected)


def test_imperfect_non_daily_score_matches_kotlin_test():
    # Port of YesNoScoreListTest.test_imperfectNonDaily.
    h = habit(frequency=Frequency(3, 7))
    values: list[int] = []
    for _ in range(100):
        values.extend([YES_MANUAL, YES_MANUAL, NO, NO, NO, NO, NO])
    for index, value in enumerate(values):
        h.original_entries.add(Entry(index, value))
    today = len(values) - 1
    h.recompute(today)
    assert math.isclose(h.scores.get(today).value, 2 / 3.0, rel_tol=0, abs_tol=EPS)
    h.frequency = Frequency(4, 7)
    h.recompute(today)
    assert math.isclose(h.scores.get(today).value, 0.5, rel_tol=0, abs_tol=EPS)


def test_irregular_non_daily_score_matches_kotlin_test():
    values: list[int] = []
    for _ in range(100):
        values.extend([YES_MANUAL, NO, NO, NO, NO, NO, NO])
        values.extend([NO, NO, NO, NO, NO, NO, YES_MANUAL])
    h = habit(frequency=Frequency(1, 7))
    for index, value in enumerate(values):
        h.original_entries.add(Entry(index, value))
    today = len(values) - 1
    h.recompute(today)
    assert math.isclose(h.scores.get(today).value, 1.0, rel_tol=0, abs_tol=1e-3)


def test_numerical_at_least_score_matches_kotlin_test():
    h = habit(
        frequency=Frequency(1, 1),
        type=1,
        target_type=0,
        target_value=2000 / 1000.0,
    )
    for days_ago in range(0, 10):
        h.original_entries.add(Entry(ago(days_ago), 2000))
    for days_ago in range(10, 11):
        h.original_entries.add(Entry(ago(days_ago), SKIP))
    for days_ago in range(11, 15):
        h.original_entries.add(Entry(ago(days_ago), 2000))
    h.original_entries.add(Entry(ago(15), SKIP))
    for days_ago in range(16, 20):
        h.original_entries.add(Entry(ago(days_ago), 2000))
    h.recompute(TODAY)
    expected = [
        0.617008, 0.596033, 0.573910, 0.550574, 0.525961, 0.500000, 0.472617,
        0.443734, 0.413270, 0.381137, 0.347244, 0.347244, 0.311495, 0.273788,
        0.234017, 0.192067, 0.192067, 0.147820, 0.101149, 0.051922, 0.000000,
        0.000000, 0.000000,
    ]
    check_scores(h, expected)


def test_numerical_at_most_score_matches_kotlin_test():
    h = habit(
        frequency=Frequency(1, 1),
        type=1,
        target_type=1,
        target_value=2.0,
    )
    h.original_entries.add(Entry(ago(20), 1000))
    for days_ago in range(0, 20):
        h.original_entries.add(Entry(ago(days_ago), 5000))
    h.recompute(TODAY)
    expected = [
        0.344253, 0.363106, 0.382992, 0.403967, 0.426090, 0.449426, 0.474039,
        0.500000, 0.527383, 0.556266, 0.586730, 0.618863, 0.652756, 0.688505,
        0.726212, 0.765983, 0.807933, 0.852180, 0.898851, 0.948078, 1.0,
        0.0, 0.0,
    ]
    check_scores(h, expected)


def test_truncation_week_first_weekday():
    # 2015-01-25 is Sunday.
    sun = day_from_iso("2015-01-25")
    assert iso_from_day(truncate_day(sun, "WEEK_NUMBER", 1)) == "2015-01-25"
    assert iso_from_day(truncate_day(sun, "WEEK_NUMBER", 2)) == "2015-01-19"
    assert iso_from_day(truncate_day(sun, "WEEK_NUMBER", 7)) == "2015-01-24"
    assert iso_from_day(truncate_day(sun, "MONTH", 1)) == "2015-01-01"
    assert iso_from_day(truncate_day(sun, "QUARTER", 1)) == "2015-01-01"
    assert iso_from_day(truncate_day(sun, "YEAR", 1)) == "2015-01-01"
    assert iso_from_day(truncate_day(day_from_iso("2015-03-31"), "QUARTER", 1)) == "2015-01-01"
    assert iso_from_day(truncate_day(day_from_iso("2015-04-01"), "QUARTER", 1)) == "2015-04-01"


def test_frequency_normalizes_equal_to_one_over_one():
    f = Frequency(5, 5)
    assert (f.numerator, f.denominator) == (1, 1)
    assert f.to_double() == 1.0


def test_score_list_skip_keeps_previous_value():
    # Port of NumericalScoreListTest.skipsShouldNotAffectScore shape.
    h = habit(
        frequency=Frequency(1, 1),
        type=1,
        target_type=0,
        target_value=1.0,
    )
    for day in range(0, 100):
        h.original_entries.add(Entry(day, 1000))
    today = 99
    h.recompute(today)
    initial = h.scores.get(today).value
    for day in range(100, 200):
        h.original_entries.add(Entry(day, SKIP))
    h.recompute(today)
    assert math.isclose(h.scores.get(today).value, initial, rel_tol=0, abs_tol=1e-12)
