"""Read-only habit service used by the MCP tools."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone as dt_timezone
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

from .config import Config
from .states import (
    BAR_BOOL_BUCKET_SIZES,
    BAR_NUMERICAL_BUCKET_SIZES,
    PALETTE_HEX,
    SCORE_BUCKET_SIZES,
    build_habit_detail,
    history_square,
)
from .statistics import (
    HABIT_NUMERICAL,
    YES_AUTO,
    Entry,
    Frequency,
    Habit,
    day_from_date,
    day_from_iso,
    iso_from_day,
    parse_first_weekday,
    weekday_name_for_java_number,
)
from .supabase import SupabaseClient


def parse_now(now: Optional[datetime] = None) -> datetime:
    if now is None:
        return datetime.now(dt_timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=dt_timezone.utc)
    return now


def compute_today(
    now: Optional[datetime],
    timezone_name: str,
    midnight_delay: bool,
) -> int:
    zone = ZoneInfo(timezone_name)
    local = parse_now(now).astimezone(zone)
    if midnight_delay:
        local = local - timedelta(hours=3)
    return day_from_date(local.date())


def _is_deleted(row: dict[str, Any]) -> bool:
    value = row.get("deleted_at")
    return value is not None and str(value).strip() != ""


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes")
    return False


def _as_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    return int(value)


def _as_float(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    return float(value)


def _as_text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value)


class LoopService:
    def __init__(
        self,
        config: Config,
        client: Optional[SupabaseClient] = None,
        now_fn: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self.config = config
        self._owns_client = client is None
        self.client = client or SupabaseClient(
            url=config.supabase_url,
            publishable_key=config.supabase_publishable_key,
            email=config.supabase_email,
            password=config.supabase_password,
        )
        self._now_fn = now_fn or (lambda: datetime.now(dt_timezone.utc))

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    # ---- Settings/time --------------------------------------------------
    def _resolve_first_weekday(self, override: Optional[str]) -> tuple[int, str]:
        if override is None or str(override).strip() == "":
            number = self.config.first_weekday_java
        else:
            number = parse_first_weekday(override)
        return number, weekday_name_for_java_number(number)

    def _resolve_midnight_delay(self, override: Optional[bool]) -> bool:
        if override is None:
            return bool(self.config.midnight_delay)
        return bool(override)

    def _today(self, midnight_delay: bool) -> int:
        return compute_today(
            self._now_fn(), self.config.timezone, midnight_delay
        )

    def settings_warnings(
        self,
        first_weekday_name: str,
        midnight_delay: bool,
    ) -> list[str]:
        score_days = SCORE_BUCKET_SIZES[self.config.score_bucket_index]
        bool_days = BAR_BOOL_BUCKET_SIZES[self.config.bar_bool_spinner]
        num_days = BAR_NUMERICAL_BUCKET_SIZES[self.config.bar_numerical_spinner]
        warnings = [
            f"Today is computed in {self.config.timezone}, not from the VPS system clock.",
            (
                f"First weekday is {first_weekday_name}. Loop normally uses the phone "
                "locale/setting; changing it changes weekly score/bar buckets, target "
                "week totals, and the history calendar."
            ),
            (
                "Midnight delay is ON: the day starts 3 hours late, matching Loop's "
                "midnight-delay setting."
                if midnight_delay
                else (
                    "Midnight delay is OFF. If enabled on the phone, days between "
                    "midnight and 3am count toward the previous day, so numbers can differ."
                )
            ),
            (
                f"Score chart bucket = {score_days} day(s) "
                f"(phone setting pref_score_view_interval / index {self.config.score_bucket_index})."
            ),
            (
                f"Bar chart bucket: boolean {bool_days} day(s), numerical {num_days} day(s) "
                "(phone bar spinner settings)."
            ),
            (
                "Data comes from Supabase cloud only, with all pages fetched. "
                "Soft-deleted rows are always skipped; archived habits are hidden from "
                "list_habits unless include_archived=true."
            ),
        ]
        return warnings

    def get_server_settings(self) -> dict[str, Any]:
        first_java, first_name = self._resolve_first_weekday(None)
        midnight = self._resolve_midnight_delay(None)
        today = self._today(midnight)
        return {
            "read_only": True,
            "today": iso_from_day(today),
            "timezone": self.config.timezone,
            "first_weekday": first_name,
            "first_weekday_java_number": first_java,
            "midnight_delay": midnight,
            "score_bucket_index": self.config.score_bucket_index,
            "score_bucket_days": SCORE_BUCKET_SIZES[self.config.score_bucket_index],
            "bar_bool_spinner": self.config.bar_bool_spinner,
            "bar_bool_bucket_days": BAR_BOOL_BUCKET_SIZES[self.config.bar_bool_spinner],
            "bar_numerical_spinner": self.config.bar_numerical_spinner,
            "bar_numerical_bucket_days": BAR_NUMERICAL_BUCKET_SIZES[
                self.config.bar_numerical_spinner
            ],
            "data_source": "Supabase cloud (read-only, full pagination)",
            "tools": [
                "list_habits",
                "get_habit",
                "get_habit_history",
                "get_server_settings",
            ],
            "warnings": self.settings_warnings(first_name, midnight),
        }

    # ---- Cloud -> models ------------------------------------------------
    def _active_habit_rows(self) -> list[dict[str, Any]]:
        rows = self.client.fetch_habits()
        active = []
        for row in rows:
            if _is_deleted(row):
                continue
            uuid = _as_text(row.get("habit_uuid")).strip()
            if not uuid:
                continue
            active.append(row)
        active.sort(
            key=lambda r: (
                _as_int(r.get("position"), 0),
                _as_text(r.get("name")).casefold(),
                _as_text(r.get("habit_uuid")),
            )
        )
        return active

    def _build_habit(self, row: dict[str, Any], entry_rows: list[dict[str, Any]]) -> Habit:
        uuid = _as_text(row.get("habit_uuid")).strip()
        reminder_hour = row.get("reminder_hour")
        reminder_min = row.get("reminder_min")
        has_reminder = reminder_hour is not None and reminder_min is not None
        habit = Habit(
            uuid=uuid,
            name=_as_text(row.get("name")),
            question=_as_text(row.get("question")),
            description=_as_text(row.get("description")),
            frequency=Frequency(
                _as_int(row.get("freq_num"), 1),
                _as_int(row.get("freq_den"), 1),
            ),
            color=_as_int(row.get("color"), 8),
            position=_as_int(row.get("position"), 0),
            is_archived=_as_bool(row.get("archived")),
            type=_as_int(row.get("type"), 0),
            target_type=_as_int(row.get("target_type"), 0),
            target_value=_as_float(row.get("target_value"), 0.0),
            unit=_as_text(row.get("unit")),
            reminder_hour=_as_int(reminder_hour) if has_reminder else None,
            reminder_min=_as_int(reminder_min) if has_reminder else None,
            reminder_days=_as_int(row.get("reminder_days"), 0) if has_reminder else 0,
        )
        for entry_row in entry_rows:
            if _is_deleted(entry_row):
                continue
            if _as_text(entry_row.get("habit_uuid")).strip() != uuid:
                continue
            raw_date = _as_text(entry_row.get("entry_date")).strip()
            if not raw_date:
                continue
            try:
                day = day_from_iso(raw_date[:10])
            except ValueError:
                continue
            value = _as_int(entry_row.get("value"), -1)
            if value == YES_AUTO:
                # Schema blocks this, but never treat an erroneously uploaded auto
                # value as a user entry.
                continue
            notes = _as_text(entry_row.get("notes"))
            habit.original_entries.add(Entry(day, value, notes))
        return habit

    def _find_habit_row(
        self, rows: list[dict[str, Any]], habit_query: str
    ) -> dict[str, Any]:
        query = habit_query.strip()
        if not query:
            raise ValueError("habit must be a habit name or UUID")
        uuid_exact = [r for r in rows if _as_text(r.get("habit_uuid")).strip() == query]
        if len(uuid_exact) == 1:
            return uuid_exact[0]
        uuid_ci = [
            r
            for r in rows
            if _as_text(r.get("habit_uuid")).strip().casefold() == query.casefold()
        ]
        if len(uuid_ci) == 1:
            return uuid_ci[0]

        name_exact = [
            r
            for r in rows
            if _as_text(r.get("name")).strip().casefold() == query.casefold()
        ]
        if len(name_exact) == 1:
            return name_exact[0]
        if len(name_exact) > 1:
            candidates = ", ".join(
                f"{_as_text(r.get('name'))} ({_as_text(r.get('habit_uuid'))})"
                for r in name_exact
            )
            raise ValueError(
                f"Multiple habits are named {query!r}; pass a UUID instead: {candidates}"
            )

        substring = [
            r
            for r in rows
            if query.casefold() in _as_text(r.get("name")).casefold()
        ]
        if len(substring) == 1:
            return substring[0]
        if len(substring) > 1:
            candidates = ", ".join(
                f"{_as_text(r.get('name'))} ({_as_text(r.get('habit_uuid'))})"
                for r in substring[:12]
            )
            raise ValueError(
                f"Ambiguous habit {query!r}; candidates: {candidates}"
            )
        raise ValueError(f"Habit not found: {query!r}")

    def _load_habit(self, habit_query: str) -> tuple[Habit, int, dict[str, Any]]:
        rows = self._active_habit_rows()
        row = self._find_habit_row(rows, habit_query)
        entry_rows = self.client.fetch_entries()
        habit = self._build_habit(row, entry_rows)
        return habit, len(rows), row

    # ---- Helpers --------------------------------------------------------
    @staticmethod
    def _reminder_json(habit: Habit, row_reminder_hour: Optional[int] = None) -> Optional[dict[str, Any]]:
        if not habit.has_reminder:
            return None
        from .statistics import WEEKDAY_NAMES

        days = [
            WEEKDAY_NAMES[i]
            for i in range(7)
            if habit.reminder_days & (1 << i)
        ]
        return {
            "hour": habit.reminder_hour,
            "minute": habit.reminder_min,
            "days_bitmask": habit.reminder_days,
            "weekdays": days,
        }

    @staticmethod
    def _entry_value_name(habit: Habit, value: int) -> str:
        if value == -1:
            return "UNKNOWN"
        if value == 0:
            return "NO"
        if value == 2:
            return "YES_MANUAL"
        if value == 3:
            return "SKIP"
        if value == 1:
            return "YES_AUTO"
        if habit.is_numerical:
            return str(value / 1000.0)
        return str(value)

    # ---- MCP operations -------------------------------------------------
    def list_habits(self, include_archived: bool = False) -> dict[str, Any]:
        first_java, first_name = self._resolve_first_weekday(None)
        midnight = self._resolve_midnight_delay(None)
        today = self._today(midnight)
        rows = self._active_habit_rows()
        items = []
        for row in rows:
            archived = _as_bool(row.get("archived"))
            if archived and not include_archived:
                continue
            habit = self._build_habit(row, [])
            color_index = habit.color
            items.append(
                {
                    "uuid": habit.uuid,
                    "name": habit.name,
                    "question": habit.question,
                    "description": habit.description,
                    "is_numerical": habit.is_numerical,
                    "type": "numerical" if habit.is_numerical else "yes_no",
                    "frequency": {
                        "numerator": habit.frequency.numerator,
                        "denominator": habit.frequency.denominator,
                        "value": habit.frequency.to_double(),
                    },
                    "target_type": "at_most"
                    if habit.target_type == 1
                    else "at_least",
                    "target_value": habit.target_value,
                    "unit": habit.unit,
                    "color": {
                        "palette_index": color_index,
                        "hex": PALETTE_HEX[color_index]
                        if 0 <= color_index < len(PALETTE_HEX)
                        else None,
                    },
                    "position": habit.position,
                    "archived": archived,
                    "reminder": self._reminder_json(habit),
                }
            )
        return {
            "read_only": True,
            "today": iso_from_day(today),
            "timezone": self.config.timezone,
            "first_weekday": first_name,
            "midnight_delay": midnight,
            "include_archived": bool(include_archived),
            "count": len(items),
            "habits": items,
            "warnings": self.settings_warnings(first_name, midnight),
        }

    def get_habit(
        self,
        habit: str,
        first_weekday: Optional[str] = None,
        midnight_delay: Optional[bool] = None,
    ) -> dict[str, Any]:
        first_java, first_name = self._resolve_first_weekday(first_weekday)
        effective_midnight = self._resolve_midnight_delay(midnight_delay)
        today = self._today(effective_midnight)
        habit_row = self._find_habit_row(self._active_habit_rows(), habit)
        entry_rows = self.client.fetch_entries()
        model = self._build_habit(habit_row, entry_rows)
        model.recompute(today)
        state = build_habit_detail(
            habit=model,
            today=today,
            first_weekday_java=first_java,
            score_spinner_position=self.config.score_bucket_index,
            bar_bool_spinner_position=self.config.bar_bool_spinner,
            bar_numerical_spinner_position=self.config.bar_numerical_spinner,
        )
        state["meta"] = {
            "read_only": True,
            "today": iso_from_day(today),
            "timezone": self.config.timezone,
            "first_weekday": first_name,
            "first_weekday_java_number": first_java,
            "midnight_delay": effective_midnight,
            "score_bucket_index": self.config.score_bucket_index,
            "score_bucket_days": SCORE_BUCKET_SIZES[self.config.score_bucket_index],
            "bar_bool_spinner": self.config.bar_bool_spinner,
            "bar_numerical_spinner": self.config.bar_numerical_spinner,
            "warnings": self.settings_warnings(first_name, effective_midnight),
        }
        return state

    def get_habit_history(
        self,
        habit: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        first_weekday: Optional[str] = None,
        midnight_delay: Optional[bool] = None,
    ) -> dict[str, Any]:
        first_java, first_name = self._resolve_first_weekday(first_weekday)
        effective_midnight = self._resolve_midnight_delay(midnight_delay)
        today = self._today(effective_midnight)
        habit_row = self._find_habit_row(self._active_habit_rows(), habit)
        entry_rows = self.client.fetch_entries()
        model = self._build_habit(habit_row, entry_rows)
        model.recompute(today)

        known = model.computed_entries.get_known()
        default_start = known[-1].timestamp if known else today
        start_day = day_from_iso(start_date) if start_date else default_start
        end_day = day_from_iso(end_date) if end_date else today
        if start_day > end_day:
            raise ValueError("start_date must be on or before end_date")

        days = []
        for day in range(end_day, start_day - 1, -1):
            computed = model.computed_entries.get(day)
            original = model.original_entries.get(day)
            days.append(
                {
                    "date": iso_from_day(day),
                    "computed_value": computed.value,
                    "computed_value_name": self._entry_value_name(model, computed.value),
                    "computed_notes": computed.notes,
                    "original_value": original.value,
                    "original_value_name": self._entry_value_name(model, original.value),
                    "original_notes": original.notes,
                    "square": history_square(model, computed.value),
                    "score": model.scores.get(day).value,
                    "has_notes": computed.notes != "",
                }
            )
        return {
            "read_only": True,
            "uuid": model.uuid,
            "title": model.name,
            "is_numerical": model.is_numerical,
            "start_date": iso_from_day(start_day),
            "end_date": iso_from_day(end_day),
            "today": iso_from_day(today),
            "first_weekday": first_name,
            "midnight_delay": effective_midnight,
            "count": len(days),
            "days": days,
            "warnings": self.settings_warnings(first_name, effective_midnight),
        }
