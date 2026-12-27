"""Tests for the Loop detail-screen state builders."""

from __future__ import annotations

from loop_mcp import states
from loop_mcp.statistics import (
    HABIT_NUMERICAL,
    NO,
    SKIP,
    TARGET_AT_LEAST,
    TARGET_AT_MOST,
    UNKNOWN,
    YES_AUTO,
    YES_MANUAL,
    Entry,
    Frequency,
    Habit,
    day_from_iso,
)


def daily_habit(**kwargs) -> Habit:
    params = {
        "uuid": "h1",
        "name": "Meditate",
        "frequency": Frequency(1, 1),
    }
    params.update(kwargs)
    return Habit(**params)


def test_subtitle_and_reminder_bitmask():
    habit = daily_habit(
        question="Did you meditate?",
        description="Ten minutes",
        color=3,
        target_type=TARGET_AT_MOST,
        target_value=2.5,
        unit="minutes",
        reminder_hour=8,
        reminder_min=30,
        # Saturday + Sunday + Friday, from Loop's Reminder bitmask.
        reminder_days=(1 << 0) | (1 << 1) | (1 << 6),
    )
    subtitle = states.build_subtitle(habit)
    assert subtitle["frequency"] == {
        "numerator": 1,
        "denominator": 1,
        "value": 1.0,
    }
    assert subtitle["is_numerical"] is False
    assert subtitle["question"] == "Did you meditate?"
    assert subtitle["target_type_name"] == "at_most"
    assert subtitle["target_value"] == 2.5
    assert subtitle["reminder"] == {
        "hour": 8,
        "minute": 30,
        "days_bitmask": (1 << 0) | (1 << 1) | (1 << 6),
        "weekdays": ["saturday", "sunday", "friday"],
    }
    assert states.build_subtitle(daily_habit())["reminder"] is None


def test_overview_counts_only_manual_yes_from_original_entries():
    today = day_from_iso("2026-12-27")
    habit = daily_habit(frequency=Frequency(1, 7))
    habit.original_entries.add(Entry(today, YES_MANUAL))
    habit.original_entries.add(Entry(today - 1, YES_MANUAL))
    habit.original_entries.add(Entry(today - 2, SKIP))
    habit.original_entries.add(Entry(today - 3, NO))
    habit.recompute(today)
    overview = states.build_overview(habit, today)
    assert overview["total_count"] == 2
    assert overview["score_today"] == habit.scores.get(today).value
    assert overview["score_month_diff"] == (
        habit.scores.get(today).value - habit.scores.get(today - 30).value
    )
    assert overview["score_year_diff"] == (
        habit.scores.get(today).value - habit.scores.get(today - 365).value
    )


def test_boolean_and_numerical_history_squares():
    bool_habit = daily_habit()
    assert states.history_square(bool_habit, YES_MANUAL) == "ON"
    assert states.history_square(bool_habit, YES_AUTO) == "DIMMED"
    assert states.history_square(bool_habit, SKIP) == "HATCHED"
    assert states.history_square(bool_habit, NO) == "OFF"
    assert states.history_square(bool_habit, UNKNOWN) == "OFF"

    at_least = daily_habit(
        type=HABIT_NUMERICAL,
        target_type=TARGET_AT_LEAST,
        target_value=2.0,
        unit="glasses",
    )
    assert states.history_square(at_least, 2000) == "ON"
    assert states.history_square(at_least, 2500) == "ON"
    assert states.history_square(at_least, 1999) == "GREY"
    assert states.history_square(at_least, 0) == "GREY"
    assert states.history_square(at_least, UNKNOWN) == "OFF"
    assert states.history_square(at_least, SKIP) == "HATCHED"

    at_most = daily_habit(
        type=HABIT_NUMERICAL,
        target_type=TARGET_AT_MOST,
        target_value=2.0,
        unit="servings",
    )
    assert states.history_square(at_most, 0) == "ON"
    assert states.history_square(at_most, 2000) == "ON"
    assert states.history_square(at_most, 2001) == "GREY"
    assert states.history_square(at_most, UNKNOWN) == "OFF"
    assert states.history_square(at_most, SKIP) == "HATCHED"


def test_history_calendar_starts_at_first_weekday_and_stops_at_today():
    today = day_from_iso("2015-01-25")  # Sunday
    habit = daily_habit(type=HABIT_NUMERICAL, target_value=2.0)
    habit.original_entries.add(Entry(day_from_iso("2015-01-01"), 1000))
    habit.original_entries.add(Entry(day_from_iso("2015-01-10"), SKIP))
    habit.recompute(today)

    sunday = states.build_history(habit, today, first_weekday_java=1)
    assert sunday["today"] == "2015-01-25"
    assert sunday["oldest_date"] == "2015-01-01"
    assert sunday["first_weekday"] == "sunday"
    assert sunday["default_square"] == "OFF"
    assert len(sunday["series"]) == 25
    assert sunday["series"][0]["date"] == "2015-01-25"
    assert sunday["series"][-1]["date"] == "2015-01-01"
    assert sunday["calendar"]["weekday_order"] == [
        "sunday",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
    ]
    weeks = sunday["calendar"]["weeks"]
    assert [w["week_start"] for w in weeks] == [
        "2014-12-28",
        "2015-01-04",
        "2015-01-11",
        "2015-01-18",
        "2015-01-25",
    ]
    assert weeks[0]["days"][:4] == [None, None, None, None]
    assert weeks[0]["days"][4] == {
        "date": "2015-01-01",
        "square": "GREY",
        "has_notes": False,
    }
    assert weeks[1]["days"][6]["date"] == "2015-01-10"
    assert weeks[1]["days"][6]["square"] == "HATCHED"
    assert weeks[-1]["days"][0]["date"] == "2015-01-25"
    assert weeks[-1]["days"][1:] == [None, None, None, None, None, None]

    monday = states.build_history(habit, today, first_weekday_java=2)
    assert monday["first_weekday"] == "monday"
    assert monday["calendar"]["weekday_order"] == [
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
    ]
    week_starts = [w["week_start"] for w in monday["calendar"]["weeks"]]
    assert week_starts == ["2014-12-29", "2015-01-05", "2015-01-12", "2015-01-19"]
    first_week = monday["calendar"]["weeks"][0]["days"]
    assert first_week[:3] == [None, None, None]
    assert first_week[3]["date"] == "2015-01-01"
    last_week = monday["calendar"]["weeks"][-1]["days"]
    assert last_week[0]["date"] == "2015-01-19"
    assert last_week[6]["date"] == "2015-01-25"


def test_empty_habit_still_produces_detail_screen_states():
    today = day_from_iso("2026-12-27")
    habit = daily_habit(name="Empty", question="Anything?")
    habit.recompute(today)
    detail = states.build_habit_detail(habit, today, first_weekday_java=1)
    assert detail["title"] == "Empty"
    assert detail["overview"]["total_count"] == 0
    assert detail["overview"]["score_today"] == 0.0
    assert detail["history"]["oldest_date"] == "2026-12-27"
    assert len(detail["history"]["series"]) == 1
    assert detail["history"]["series"][0]["square"] == "OFF"
    assert detail["streaks"]["best_streaks"] == []
    assert detail["target"]["values"] == [0.0, 0.0, 0.0, 0.0, 0.0]
    assert detail["target"]["intervals"] == [1, 7, 30, 91, 365]
    assert detail["scores"]["scores"] == [{"date": "2026-12-01", "value": 0.0}]
    assert detail["frequency"]["months"] == []
    assert detail["bar"]["entries"] == [
        {
            "start_date": "2026-12-27",
            "value": 0,
            "display_value": 0.0,
        }
    ]
    assert detail["notes"] == {"description": ""}


def test_frequency_and_scores_group_by_calendar_buckets():
    today = day_from_iso("2015-01-25")
    habit = daily_habit(frequency=Frequency(3, 7))
    habit.original_entries.add(Entry(day_from_iso("2015-01-03"), YES_MANUAL))  # Sat
    habit.original_entries.add(Entry(day_from_iso("2015-01-04"), YES_MANUAL))  # Sun
    habit.original_entries.add(Entry(day_from_iso("2015-01-05"), SKIP))
    habit.recompute(today)
    frequency = states.build_frequency(habit, first_weekday_java=1)
    assert frequency["months"] == [
        {"month_start": "2015-01-01", "counts": [1, 1, 0, 0, 0, 0, 0]}
    ]

    scores = states.build_scores(habit, today, first_weekday_java=1, spinner_position=1)
    assert scores["bucket_size"] == 7
    assert scores["spinner_position"] == 1
    assert all(
        score["date"]
        in ("2014-12-28", "2015-01-04", "2015-01-11", "2015-01-18", "2015-01-25")
        for score in scores["scores"]
    )
    assert [s["date"] for s in scores["scores"]] == sorted(
        [s["date"] for s in scores["scores"]], reverse=True
    )


def test_bar_buckets_use_boolean_and_numerical_spinner_lists():
    today = day_from_iso("2015-01-25")
    bool_today = day_from_iso("2015-01-24")  # Saturday, same Sun-Sat week
    bool_habit = daily_habit()
    bool_habit.original_entries.add(Entry(bool_today, YES_MANUAL))
    bool_habit.original_entries.add(Entry(bool_today - 1, YES_MANUAL))
    bool_habit.recompute(bool_today)
    bar = states.build_bar(
        bool_habit,
        bool_today,
        first_weekday_java=1,
        numerical_spinner_position=0,
        bool_spinner_position=0,
    )
    assert bar["bucket_size"] == 7
    assert bar["is_numerical"] is False
    assert bar["entries"][0]["start_date"] == "2015-01-18"
    assert bar["entries"][0]["value"] == 2000

    numerical = daily_habit(type=HABIT_NUMERICAL)
    numerical.original_entries.add(Entry(today, 1500))
    numerical.recompute(today)
    bar = states.build_bar(
        numerical,
        today,
        first_weekday_java=1,
        numerical_spinner_position=0,
        bool_spinner_position=0,
    )
    assert bar["bucket_size"] == 1
    assert bar["is_numerical"] is True
    assert bar["entries"][0]["start_date"] == "2015-01-25"
    assert bar["entries"][0]["value"] == 1500
    assert bar["entries"][0]["display_value"] == 1.5
