"""Builds Loop's habit detail-screen state from the exact statistics port."""

from __future__ import annotations

import calendar
from datetime import date
from typing import Any

from .statistics import (
    TARGET_AT_MOST as AT_MOST,
    TARGET_AT_LEAST as AT_LEAST,
    UNKNOWN,
    SKIP,
    YES_MANUAL,
    YES_AUTO,
    Habit,
    count_skipped_days,
    date_from_day,
    grouped_sum,
    iso_from_day,
    truncate_day,
    weekday_name_for_index,
    WEEKDAY_NAMES,
)

PALETTE_HEX = [
    "#D32F2F",
    "#E64A19",
    "#F57C00",
    "#FF8F00",
    "#F9A825",
    "#AFB42B",
    "#7CB342",
    "#388E3C",
    "#00897B",
    "#00ACC1",
    "#039BE5",
    "#1976D2",
    "#303F9F",
    "#5E35B1",
    "#8E24AA",
    "#D81B60",
    "#5D4037",
    "#303030",
    "#757575",
    "#aaaaaa",
]

SCORE_BUCKET_SIZES = [1, 7, 31, 92, 365]
BAR_NUMERICAL_BUCKET_SIZES = [1, 7, 31, 92, 365]
BAR_BOOL_BUCKET_SIZES = [7, 31, 92, 365]


def get_truncate_field(bucket_size: int) -> str:
    if bucket_size == 1:
        return "DAY"
    if bucket_size == 7:
        return "WEEK_NUMBER"
    if bucket_size == 31:
        return "MONTH"
    if bucket_size == 92:
        return "QUARTER"
    if bucket_size == 365:
        return "YEAR"
    return "MONTH"


def _weekday_indices_from_java(first_weekday_java: int) -> list[int]:
    """Java number 1=Sun..7=Sat -> Loop array index 0=Sat..6=Fri."""
    sequence = [first_weekday_java]
    for i in range(1, 7):
        sequence.append((first_weekday_java - 1 + i) % 7 + 1)
    return [n % 7 for n in sequence]


def build_subtitle(habit: Habit) -> dict[str, Any]:
    reminder = None
    if habit.has_reminder:
        days_bitmask = habit.reminder_days
        days = [WEEKDAY_NAMES[i] for i in range(7) if days_bitmask & (1 << i)]
        reminder = {
            "hour": habit.reminder_hour,
            "minute": habit.reminder_min,
            "days_bitmask": days_bitmask,
            "weekdays": days,
        }
    return {
        "frequency": {
            "numerator": habit.frequency.numerator,
            "denominator": habit.frequency.denominator,
            "value": habit.frequency.to_double(),
        },
        "is_numerical": habit.is_numerical,
        "question": habit.question,
        "reminder": reminder,
        "target_value": habit.target_value,
        "target_type": habit.target_type,
        "target_type_name": "at_most" if habit.target_type == AT_MOST else "at_least",
        "unit": habit.unit,
    }


def build_overview(habit: Habit, today: int) -> dict[str, Any]:
    score_today = habit.scores.get(today).value
    score_last_month = habit.scores.get(today - 30).value
    score_last_year = habit.scores.get(today - 365).value
    total_count = sum(
        1 for entry in habit.original_entries.get_known() if entry.value == YES_MANUAL
    )
    return {
        "score_today": float(score_today),
        "score_month_diff": float(score_today - score_last_month),
        "score_year_diff": float(score_today - score_last_year),
        "total_count": total_count,
    }


def build_target(habit: Habit, today: int, first_weekday_java: int) -> dict[str, Any]:
    oldest_entry = habit.computed_entries.get_known()
    oldest = oldest_entry[-1].timestamp if oldest_entry else today
    entries = habit.computed_entries.get_by_interval(oldest, today)
    is_numerical = habit.is_numerical

    def first_sum(field: str) -> int:
        sums = grouped_sum(entries, field, first_weekday_java, is_numerical)
        return sums[0].value if sums else 0

    def first_skip(field: str) -> int:
        counts = count_skipped_days(entries, field, first_weekday_java)
        return counts[0].value if counts else 0

    value_today = first_sum("DAY")
    skipped_day_today = first_skip("DAY")
    value_this_week = first_sum("WEEK_NUMBER")
    skipped_days_this_week = first_skip("WEEK_NUMBER")
    value_this_month = first_sum("MONTH")
    skipped_days_this_month = first_skip("MONTH")
    value_this_quarter = first_sum("QUARTER")
    skipped_days_this_quarter = first_skip("QUARTER")
    value_this_year = first_sum("YEAR")
    skipped_days_this_year = first_skip("YEAR")

    today_date = date_from_day(today)
    days_in_month = calendar.monthrange(today_date.year, today_date.month)[1]
    is_leap = calendar.isleap(today_date.year)
    days_in_week = 7
    days_in_quarter = 91
    days_in_year = 366 if is_leap else 365
    weeks_in_month = days_in_month // 7
    weeks_in_quarter = 13
    weeks_in_year = 52
    months_in_quarter = 3
    months_in_year = 12

    denominator = habit.frequency.denominator
    daily_target = habit.target_value / denominator
    target_today = daily_target
    target_this_week = (
        habit.target_value if denominator == 7 else daily_target * days_in_week
    )
    if denominator == 30:
        target_this_month = habit.target_value
    elif denominator == 7:
        target_this_month = habit.target_value * weeks_in_month
    else:
        target_this_month = daily_target * days_in_month
    if denominator == 30:
        target_this_quarter = habit.target_value * months_in_quarter
    elif denominator == 7:
        target_this_quarter = habit.target_value * weeks_in_quarter
    else:
        target_this_quarter = daily_target * days_in_quarter
    if denominator == 30:
        target_this_year = habit.target_value * months_in_year
    elif denominator == 7:
        target_this_year = habit.target_value * weeks_in_year
    else:
        target_this_year = daily_target * days_in_year

    target_today = max(0.0, target_today - daily_target * skipped_day_today)
    target_this_week = max(
        0.0, target_this_week - daily_target * skipped_days_this_week
    )
    target_this_month = max(
        0.0, target_this_month - daily_target * skipped_days_this_month
    )
    target_this_quarter = max(
        0.0, target_this_quarter - daily_target * skipped_days_this_quarter
    )
    target_this_year = max(
        0.0, target_this_year - daily_target * skipped_days_this_year
    )

    values: list[float] = []
    if habit.frequency.denominator <= 1:
        values.append(value_today / 1e3)
    if habit.frequency.denominator <= 7:
        values.append(value_this_week / 1e3)
    values.append(value_this_month / 1e3)
    values.append(value_this_quarter / 1e3)
    values.append(value_this_year / 1e3)

    targets: list[float] = []
    if habit.frequency.denominator <= 1:
        targets.append(target_today)
    if habit.frequency.denominator <= 7:
        targets.append(target_this_week)
    targets.append(target_this_month)
    targets.append(target_this_quarter)
    targets.append(target_this_year)

    intervals: list[int] = []
    if habit.frequency.denominator <= 1:
        intervals.append(1)
    if habit.frequency.denominator <= 7:
        intervals.append(7)
    intervals.extend([30, 91, 365])

    return {
        "values": values,
        "targets": targets,
        "intervals": intervals,
    }


def build_streaks(habit: Habit) -> dict[str, Any]:
    return {
        "best_streaks": [
            {
                "start": iso_from_day(streak.start),
                "end": iso_from_day(streak.end),
                "length": streak.length,
            }
            for streak in habit.streaks.get_best(10)
        ]
    }


def build_scores(
    habit: Habit, today: int, first_weekday_java: int, spinner_position: int
) -> dict[str, Any]:
    bucket_size = SCORE_BUCKET_SIZES[spinner_position]
    oldest_entries = habit.computed_entries.get_known()
    oldest = oldest_entries[-1].timestamp if oldest_entries else today
    field = get_truncate_field(bucket_size)
    score_values = habit.scores.get_by_interval(oldest, today)
    groups: dict[int, list[float]] = {}
    for score in score_values:
        key = truncate_day(score.timestamp, field, first_weekday_java)
        groups.setdefault(key, []).append(score.value)
    scores = []
    for key in sorted(groups.keys(), reverse=True):
        values = groups[key]
        scores.append(
            {
                "date": iso_from_day(key),
                "value": sum(values) / len(values),
            }
        )
    return {
        "bucket_size": bucket_size,
        "spinner_position": spinner_position,
        "scores": scores,
    }


def build_frequency(habit: Habit, first_weekday_java: int) -> dict[str, Any]:
    frequency = habit.original_entries.compute_weekday_frequency(habit.is_numerical)
    months = []
    for month_start in sorted(frequency.keys(), reverse=True):
        counts = frequency[month_start]
        months.append(
            {
                "month_start": iso_from_day(month_start),
                "counts": list(counts),
            }
        )
    return {
        "first_weekday": weekday_name_for_index(first_weekday_java % 7),
        "weekday_order": list(WEEKDAY_NAMES),
        "months": months,
    }


def history_square(habit: Habit, value: int) -> str:
    if habit.is_numerical:
        if value == UNKNOWN:
            return "OFF"
        if value == SKIP:
            return "HATCHED"
        scaled = value / 1000.0
        if habit.target_type == AT_MOST and scaled <= habit.target_value:
            return "ON"
        if habit.target_type == AT_LEAST and scaled >= habit.target_value:
            return "ON"
        return "GREY"
    if value == YES_MANUAL:
        return "ON"
    if value == YES_AUTO:
        return "DIMMED"
    if value == SKIP:
        return "HATCHED"
    return "OFF"


def build_history(
    habit: Habit, today: int, first_weekday_java: int
) -> dict[str, Any]:
    oldest_entries = habit.computed_entries.get_known()
    oldest = oldest_entries[-1].timestamp if oldest_entries else today
    entries = habit.computed_entries.get_by_interval(oldest, today)
    series = []
    by_day: dict[int, dict[str, Any]] = {}
    for entry in entries:
        item = {
            "date": iso_from_day(entry.timestamp),
            "square": history_square(habit, entry.value),
            "has_notes": entry.notes != "",
        }
        series.append(item)
        by_day[entry.timestamp] = item

    first_week_start = truncate_day(oldest, "WEEK_NUMBER", first_weekday_java)
    last_week_start = truncate_day(today, "WEEK_NUMBER", first_weekday_java)
    weeks = []
    week_start = first_week_start
    while week_start <= last_week_start:
        days = []
        for offset in range(7):
            day = week_start + offset
            if day < oldest or day > today:
                days.append(None)
            else:
                item = by_day.get(day)
                if item is None:
                    days.append(
                        {
                            "date": iso_from_day(day),
                            "square": "OFF",
                            "has_notes": False,
                        }
                    )
                else:
                    days.append(dict(item))
        weeks.append(
            {
                "week_start": iso_from_day(week_start),
                "days": days,
            }
        )
        week_start += 7

    return {
        "today": iso_from_day(today),
        "oldest_date": iso_from_day(oldest),
        "first_weekday": weekday_name_for_index(first_weekday_java % 7),
        "default_square": "OFF",
        "series": series,
        "calendar": {
            "weekday_order": [
                WEEKDAY_NAMES[index]
                for index in _weekday_indices_from_java(first_weekday_java)
            ],
            "weeks": weeks,
        },
    }


def build_bar(
    habit: Habit,
    today: int,
    first_weekday_java: int,
    numerical_spinner_position: int,
    bool_spinner_position: int,
) -> dict[str, Any]:
    if habit.is_numerical:
        bucket_size = BAR_NUMERICAL_BUCKET_SIZES[numerical_spinner_position]
    else:
        bucket_size = BAR_BOOL_BUCKET_SIZES[bool_spinner_position]
    oldest_entries = habit.computed_entries.get_known()
    oldest = oldest_entries[-1].timestamp if oldest_entries else today
    entries = habit.computed_entries.get_by_interval(oldest, today)
    grouped = grouped_sum(
        entries,
        get_truncate_field(bucket_size),
        first_weekday_java,
        habit.is_numerical,
    )
    return {
        "bucket_size": bucket_size,
        "is_numerical": habit.is_numerical,
        "numerical_spinner_position": numerical_spinner_position,
        "bool_spinner_position": bool_spinner_position,
        "entries": [
            {
                "start_date": iso_from_day(entry.timestamp),
                "value": entry.value,
                "display_value": entry.value / 1000.0,
            }
            for entry in grouped
        ],
    }


def build_habit_detail(
    habit: Habit,
    today: int,
    first_weekday_java: int,
    score_spinner_position: int = 2,
    bar_bool_spinner_position: int = 0,
    bar_numerical_spinner_position: int = 0,
) -> dict[str, Any]:
    color_index = habit.color
    color_hex = PALETTE_HEX[color_index] if 0 <= color_index < len(PALETTE_HEX) else None
    return {
        "title": habit.name,
        "uuid": habit.uuid,
        "is_numerical": habit.is_numerical,
        "color": {"palette_index": color_index, "hex": color_hex},
        "subtitle": build_subtitle(habit),
        "overview": build_overview(habit, today),
        "notes": {"description": habit.description},
        "target": build_target(habit, today, first_weekday_java),
        "streaks": build_streaks(habit),
        "scores": build_scores(habit, today, first_weekday_java, score_spinner_position),
        "frequency": build_frequency(habit, first_weekday_java),
        "history": build_history(habit, today, first_weekday_java),
        "bar": build_bar(
            habit,
            today,
            first_weekday_java,
            bar_numerical_spinner_position,
            bar_bool_spinner_position,
        ),
    }
