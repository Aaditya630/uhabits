"""Exact Python port of Loop Habit Tracker's core habit statistics.

The formulas mirror the Kotlin classes in ``uhabits-core``:
``EntryList``, ``ScoreList``, ``StreakList``, ``Habit``, ``Timestamp`` and
``DateUtils``.  Days are represented as integer days since 2000-01-01, which is
the same UTC-midnight-multiple representation Loop stores in ``Repetitions``
and uploads as ``entry_date``.
"""

from __future__ import annotations

import calendar
import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Iterable, Optional

DAY_MS = 86_400_000
EPOCH_2000_MS = 946_684_800_000  # 2000-01-01T00:00:00Z

SKIP = 3
YES_MANUAL = 2
YES_AUTO = 1
NO = 0
UNKNOWN = -1

HABIT_YES_NO = 0
HABIT_NUMERICAL = 1

TARGET_AT_LEAST = 0
TARGET_AT_MOST = 1

WEEKDAY_NAMES = (
    "saturday",
    "sunday",
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
)
# java.util.Calendar constants: Sunday=1, Monday=2, ..., Saturday=7
JAVA_WEEKDAY_NUMBER = {
    "sunday": 1,
    "monday": 2,
    "tuesday": 3,
    "wednesday": 4,
    "thursday": 5,
    "friday": 6,
    "saturday": 7,
}
JAVA_WEEKDAY_TO_INDEX = {1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 0}
INDEX_TO_JAVA_WEEKDAY = {v: k for k, v in JAVA_WEEKDAY_TO_INDEX.items()}


def date_from_day(day: int) -> date:
    return date(2000, 1, 1) + timedelta(days=day)


def day_from_date(value: date) -> int:
    return (value - date(2000, 1, 1)).days


def day_from_iso(value: str) -> int:
    return day_from_date(date.fromisoformat(value))


def iso_from_day(day: int) -> str:
    return date_from_day(day).isoformat()


def weekday_index(day: int) -> int:
    """Loop's Timestamp.weekday: Saturday=0, Sunday=1, ..., Friday=6."""
    return day % 7


def java_weekday_number(day: int) -> int:
    """Sunday=1 .. Saturday=7, matching java.util.Calendar.DAY_OF_WEEK."""
    return INDEX_TO_JAVA_WEEKDAY[weekday_index(day)]


def weekday_name_for_index(index: int) -> str:
    return WEEKDAY_NAMES[index]


def parse_first_weekday(value: str | int) -> int:
    """Accepts a weekday name or Java Calendar number (Sunday=1..Saturday=7)."""
    if isinstance(value, int):
        if value in JAVA_WEEKDAY_TO_INDEX:
            return value
        raise ValueError("first_weekday number must be 1 (Sunday) through 7 (Saturday)")
    text = value.strip().lower()
    if text in JAVA_WEEKDAY_NUMBER:
        return JAVA_WEEKDAY_NUMBER[text]
    if text.isdigit() and int(text) in JAVA_WEEKDAY_TO_INDEX:
        return int(text)
    raise ValueError(f"Unknown first weekday: {value!r}")


def weekday_name_for_java_number(number: int) -> str:
    return WEEKDAY_NAMES[JAVA_WEEKDAY_TO_INDEX[number]]


def truncate_day(day: int, field: str, first_weekday: int = 1) -> int:
    """Port of DateUtils.truncate (fields: DAY, WEEK_NUMBER, MONTH, QUARTER, YEAR)."""
    field = field.upper()
    if field == "DAY":
        return day
    if field == "WEEK_NUMBER":
        # Java Calendar: weekDay - firstWeekday, wrapping negative delta by +7.
        week_day = java_weekday_number(day)
        delta = week_day - first_weekday
        if delta < 0:
            delta += 7
        return day - delta
    d = date_from_day(day)
    if field == "MONTH":
        return day_from_date(date(d.year, d.month, 1))
    if field == "QUARTER":
        quarter = (d.month - 1) // 3
        return day_from_date(date(d.year, quarter * 3 + 1, 1))
    if field == "YEAR":
        return day_from_date(date(d.year, 1, 1))
    raise ValueError(f"Unknown truncate field: {field}")


@dataclass(frozen=True)
class Entry:
    timestamp: int
    value: int
    notes: str = ""


@dataclass
class Frequency:
    numerator: int
    denominator: int

    def __post_init__(self) -> None:
        if self.numerator == self.denominator:
            self.denominator = 1
            self.numerator = 1

    def to_double(self) -> float:
        return float(self.numerator) / float(self.denominator)


@dataclass
class Score:
    timestamp: int
    value: float


def score_compute(frequency: float, previous_score: float, checkmark_value: float) -> float:
    multiplier = 0.5 ** (math.sqrt(frequency) / 13.0)
    score = previous_score * multiplier
    score += checkmark_value * (1.0 - multiplier)
    return score


@dataclass(frozen=True)
class ScoreList:
    _map: dict[int, float] = field(default_factory=dict)

    def get(self, timestamp: int) -> Score:
        return Score(timestamp, self._map.get(timestamp, 0.0))

    def get_by_interval(self, from_timestamp: int, to_timestamp: int) -> list[Score]:
        if from_timestamp > to_timestamp:
            return []
        return [self.get(t) for t in range(to_timestamp, from_timestamp - 1, -1)]

    def recompute(
        self,
        frequency: Frequency,
        is_numerical: bool,
        numerical_habit_type: int,
        target_value: float,
        computed_entries: "EntryList",
        from_timestamp: int,
        to_timestamp: int,
    ) -> None:
        self._map.clear()
        rolling_sum = 0.0
        numerator = frequency.numerator
        denominator = frequency.denominator
        freq = frequency.to_double()
        values = [e.value for e in computed_entries.get_by_interval(from_timestamp, to_timestamp)]
        is_at_most = numerical_habit_type == TARGET_AT_MOST

        if (not is_numerical) and freq < 1.0:
            numerator *= 2
            denominator *= 2

        previous_value = 1.0 if (is_numerical and is_at_most) else 0.0
        size = len(values)
        for i in range(size):
            offset = size - i - 1
            if is_numerical:
                rolling_sum += max(0, values[offset])
                if offset + denominator < size:
                    rolling_sum -= max(0, values[offset + denominator])
                normalized_rolling_sum = rolling_sum / 1000.0
                if values[offset] != SKIP:
                    if not is_at_most:
                        if target_value > 0:
                            percentage_completed = min(1.0, normalized_rolling_sum / target_value)
                        else:
                            percentage_completed = 1.0
                    else:
                        if target_value > 0:
                            ratio = (normalized_rolling_sum - target_value) / target_value
                            percentage_completed = 1.0 - ratio
                            percentage_completed = min(1.0, max(0.0, percentage_completed))
                        else:
                            percentage_completed = 0.0 if normalized_rolling_sum > 0 else 1.0
                    previous_value = score_compute(freq, previous_value, percentage_completed)
            else:
                if values[offset] == YES_MANUAL:
                    rolling_sum += 1.0
                if offset + denominator < size:
                    if values[offset + denominator] == YES_MANUAL:
                        rolling_sum -= 1.0
                if values[offset] != SKIP:
                    percentage_completed = min(1.0, rolling_sum / numerator)
                    previous_value = score_compute(freq, previous_value, percentage_completed)
            timestamp = from_timestamp + i
            self._map[timestamp] = previous_value


@dataclass(frozen=True)
class Streak:
    start: int
    end: int

    @property
    def length(self) -> int:
        return self.end - self.start + 1


class StreakList:
    def __init__(self) -> None:
        self._list: list[Streak] = []

    @property
    def streaks(self) -> list[Streak]:
        return list(self._list)

    def get_best(self, limit: int) -> list[Streak]:
        if limit <= 0:
            return []
        self._list.sort(key=lambda s: (-s.length, -s.end))
        selected = self._list[:limit]
        selected.sort(key=lambda s: -s.end)
        return selected

    def recompute(
        self,
        computed_entries: "EntryList",
        from_timestamp: int,
        to_timestamp: int,
        is_numerical: bool,
        target_value: float,
        target_type: int,
    ) -> None:
        self._list.clear()
        timestamps: list[int] = []
        for entry in computed_entries.get_by_interval(from_timestamp, to_timestamp):
            value = entry.value
            if is_numerical:
                if target_type == TARGET_AT_LEAST:
                    matches = value / 1000.0 >= target_value
                else:
                    matches = value != UNKNOWN and value / 1000.0 <= target_value
            else:
                matches = value > 0
            if matches:
                timestamps.append(entry.timestamp)
        if not timestamps:
            return
        begin = timestamps[0]
        end = timestamps[0]
        for i in range(1, len(timestamps)):
            current = timestamps[i]
            if current == begin - 1:
                begin = current
            else:
                self._list.append(Streak(begin, end))
                begin = current
                end = current
        self._list.append(Streak(begin, end))


@dataclass(frozen=True)
class Interval:
    begin: int
    center: int
    end: int

    @property
    def length(self) -> int:
        return self.end - self.begin + 1


@dataclass
class EntryList:
    _entries: dict[int, Entry] = field(default_factory=dict)

    def get(self, timestamp: int) -> Entry:
        return self._entries.get(timestamp, Entry(timestamp, UNKNOWN))

    def get_by_interval(self, from_timestamp: int, to_timestamp: int) -> list[Entry]:
        if from_timestamp > to_timestamp:
            return []
        return [self.get(t) for t in range(to_timestamp, from_timestamp - 1, -1)]

    def add(self, entry: Entry) -> None:
        self._entries[entry.timestamp] = entry

    def clear(self) -> None:
        self._entries.clear()

    def get_known(self) -> list[Entry]:
        return [self._entries[t] for t in sorted(self._entries.keys(), reverse=True)]

    def recompute_from(
        self,
        original_entries: "EntryList",
        frequency: Frequency,
        is_numerical: bool,
    ) -> None:
        self.clear()
        original = original_entries.get_known()
        if is_numerical:
            for entry in original:
                self.add(entry)
        else:
            intervals = build_intervals(frequency, original)
            snap_intervals_together(intervals)
            computed = build_entries_from_interval(original, intervals)
            for entry in computed:
                if entry.value != UNKNOWN or entry.notes != "":
                    self.add(entry)

    def compute_weekday_frequency(self, is_numerical: bool) -> dict[int, list[int]]:
        entries = self.get_known()
        result: dict[int, list[int]] = {}
        for entry in entries:
            weekday = weekday_index(entry.timestamp)
            month_start = truncate_day(entry.timestamp, "MONTH")
            counts = result.get(month_start)
            if counts is None:
                counts = [0, 0, 0, 0, 0, 0, 0]
                result[month_start] = counts
            if is_numerical:
                counts[weekday] += entry.value
            elif entry.value == YES_MANUAL:
                counts[weekday] += 1
        return result


def build_entries_from_interval(
    original: list[Entry], intervals: list[Interval]
) -> list[Entry]:
    result: list[Entry] = []
    if not original:
        return result
    from_ts = original[0].timestamp
    to_ts = original[0].timestamp
    for entry in original:
        if entry.timestamp < from_ts:
            from_ts = entry.timestamp
        if entry.timestamp > to_ts:
            to_ts = entry.timestamp
    for interval in intervals:
        if interval.begin < from_ts:
            from_ts = interval.begin
        if interval.end > to_ts:
            to_ts = interval.end

    current = to_ts
    while current >= from_ts:
        result.append(Entry(current, UNKNOWN))
        current -= 1

    for interval in intervals:
        current = interval.end
        while current >= interval.begin:
            offset = to_ts - current
            result[offset] = Entry(current, YES_AUTO)
            current -= 1

    for entry in original:
        offset = to_ts - entry.timestamp
        if result[offset].value == UNKNOWN or entry.value == SKIP or entry.value == YES_MANUAL:
            value = entry.value
        else:
            value = YES_AUTO
        result[offset] = Entry(entry.timestamp, value, entry.notes)
    return result


def snap_intervals_together(intervals: list[Interval]) -> None:
    for i in range(1, len(intervals)):
        curr = intervals[i]
        nxt = intervals[i - 1]
        gap_next_to_current = curr.end - nxt.begin
        gap_center_to_end = curr.end - curr.center
        if gap_next_to_current >= 0:
            shift = min(gap_center_to_end, gap_next_to_current + 1)
            intervals[i] = Interval(curr.begin - shift, curr.center, curr.end - shift)


def build_intervals(freq: Frequency, entries: list[Entry]) -> list[Interval]:
    filtered = [e for e in entries if e.value == YES_MANUAL]
    num = freq.numerator
    den = freq.denominator
    intervals: list[Interval] = []
    for i in range(num - 1, len(filtered)):
        begin = filtered[i].timestamp
        center = filtered[i - num + 1].timestamp
        size = den
        if den == 30 or den == 31:
            begin_date = date_from_day(begin)
            month_length = calendar.monthrange(begin_date.year, begin_date.month)[1]
            if begin_date.day == month_length:
                next_date = begin_date + timedelta(days=1)
                size = calendar.monthrange(next_date.year, next_date.month)[1]
            else:
                size = month_length
        if center - begin < size:
            end = begin + size - 1
            intervals.append(Interval(begin, center, end))
    return intervals


def grouped_sum(
    entries: list[Entry],
    truncate_field: str,
    first_weekday: int = 7,  # Calendar.SATURDAY default, like Kotlin extension
    is_numerical: bool = False,
) -> list[Entry]:
    grouped: dict[int, int] = {}
    for entry in entries:
        if is_numerical:
            if entry.value == SKIP:
                value = 0
            else:
                value = max(0, entry.value)
        else:
            value = 1000 if entry.value == YES_MANUAL else 0
        key = truncate_day(entry.timestamp, truncate_field, first_weekday)
        grouped[key] = grouped.get(key, 0) + value
    return sorted(
        (Entry(timestamp, value) for timestamp, value in grouped.items()),
        key=lambda e: -e.timestamp,
    )


def count_skipped_days(
    entries: list[Entry],
    truncate_field: str,
    first_weekday: int = 7,  # Calendar.SATURDAY default, like Kotlin extension
) -> list[Entry]:
    grouped: dict[int, int] = {}
    for entry in entries:
        value = 1 if entry.value == SKIP else 0
        key = truncate_day(entry.timestamp, truncate_field, first_weekday)
        grouped[key] = grouped.get(key, 0) + value
    return sorted(
        (Entry(timestamp, value) for timestamp, value in grouped.items()),
        key=lambda e: -e.timestamp,
    )


@dataclass
class Habit:
    uuid: str = ""
    name: str = ""
    question: str = ""
    description: str = ""
    frequency: Frequency = field(default_factory=lambda: Frequency(1, 1))
    color: int = 8
    position: int = 0
    is_archived: bool = False
    type: int = HABIT_YES_NO
    target_type: int = TARGET_AT_LEAST
    target_value: float = 0.0
    unit: str = ""
    reminder_hour: Optional[int] = None
    reminder_min: Optional[int] = None
    reminder_days: int = 0
    original_entries: EntryList = field(default_factory=EntryList)
    computed_entries: EntryList = field(default_factory=EntryList)
    scores: ScoreList = field(default_factory=ScoreList)
    streaks: StreakList = field(default_factory=StreakList)

    @property
    def is_numerical(self) -> bool:
        return self.type == HABIT_NUMERICAL

    @property
    def has_reminder(self) -> bool:
        return self.reminder_hour is not None and self.reminder_min is not None

    def recompute(self, today: int) -> None:
        self.computed_entries.recompute_from(
            original_entries=self.original_entries,
            frequency=self.frequency,
            is_numerical=self.is_numerical,
        )
        to_ts = today + 30
        entries = self.computed_entries.get_known()
        from_ts = entries[-1].timestamp if entries else today
        if from_ts > to_ts:
            from_ts = to_ts
        self.scores.recompute(
            frequency=self.frequency,
            is_numerical=self.is_numerical,
            numerical_habit_type=self.target_type,
            target_value=self.target_value,
            computed_entries=self.computed_entries,
            from_timestamp=from_ts,
            to_timestamp=to_ts,
        )
        self.streaks.recompute(
            computed_entries=self.computed_entries,
            from_timestamp=from_ts,
            to_timestamp=to_ts,
            is_numerical=self.is_numerical,
            target_value=self.target_value,
            target_type=self.target_type,
        )

    def copy(self) -> "Habit":
        copied = Habit(
            uuid=self.uuid,
            name=self.name,
            question=self.question,
            description=self.description,
            frequency=Frequency(self.frequency.numerator, self.frequency.denominator),
            color=self.color,
            position=self.position,
            is_archived=self.is_archived,
            type=self.type,
            target_type=self.target_type,
            target_value=self.target_value,
            unit=self.unit,
            reminder_hour=self.reminder_hour,
            reminder_min=self.reminder_min,
            reminder_days=self.reminder_days,
        )
        for entry in self.original_entries.get_known():
            copied.original_entries.add(entry)
        return copied


def day_from_timestamp_ms(timestamp_ms: int) -> int:
    return (timestamp_ms - EPOCH_2000_MS) // DAY_MS


def timestamp_ms_from_day(day: int) -> int:
    return EPOCH_2000_MS + day * DAY_MS
