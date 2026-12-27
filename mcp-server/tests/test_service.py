"""Tests for the read-only LoopService and its MCP-facing operations."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from loop_mcp.config import Config
from loop_mcp.service import LoopService, compute_today
from loop_mcp.statistics import day_from_iso


def make_config(**kwargs) -> Config:
    values = {
        "supabase_url": "https://example.supabase.co",
        "supabase_publishable_key": "sb_publishable_test",
        "supabase_email": "user@example.com",
        "supabase_password": "pw-secret-value",
    }
    values.update(kwargs)
    return Config(**values)


class FakeClient:
    def __init__(self, habits, entries):
        self.habits = list(habits)
        self.entries = list(entries)
        self.closed = False
        self.fetch_habits_calls = 0
        self.fetch_entries_calls = 0

    def fetch_habits(self):
        self.fetch_habits_calls += 1
        return list(self.habits)

    def fetch_entries(self):
        self.fetch_entries_calls += 1
        return list(self.entries)

    def close(self):
        self.closed = True


def habit_row(
    uuid,
    name,
    *,
    position=0,
    archived=False,
    deleted_at=None,
    freq_num=1,
    freq_den=1,
    color=8,
    type=0,
    target_type=0,
    target_value=0.0,
    unit="",
    question="",
    description="",
    reminder=None,
):
    row = {
        "habit_uuid": uuid,
        "name": name,
        "question": question,
        "description": description,
        "freq_num": freq_num,
        "freq_den": freq_den,
        "color": color,
        "position": position,
        "archived": archived,
        "type": type,
        "target_type": target_type,
        "target_value": target_value,
        "unit": unit,
        "reminder_hour": None,
        "reminder_min": None,
        "reminder_days": None,
        "deleted_at": deleted_at,
    }
    if reminder is not None:
        hour, minute, days = reminder
        row["reminder_hour"] = hour
        row["reminder_min"] = minute
        row["reminder_days"] = days
    return row


def entry_row(uuid, date, value, notes="", deleted_at=None):
    return {
        "habit_uuid": uuid,
        "entry_date": date,
        "value": value,
        "notes": notes,
        "deleted_at": deleted_at,
    }


NOW = datetime(2026, 12, 26, 20, 0, tzinfo=timezone.utc)  # 2026-12-27 01:30 IST


@pytest.fixture
def fake_client():
    habits = [
        habit_row(
            "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "Meditate",
            position=1,
            color=3,
            question="Did you meditate?",
            description="Ten minutes",
            reminder=(8, 30, (1 << 0) | (1 << 1) | (1 << 6)),
        ),
        habit_row(
            "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            "Water",
            position=0,
            color=10,
            freq_num=2,
            freq_den=7,
            type=1,
            target_type=0,
            target_value=8.0,
            unit="glasses",
            question="How many glasses?",
        ),
        habit_row("cccccccccccccccccccccccccccccccc", "Old", position=3, archived=True),
        habit_row(
            "dddddddddddddddddddddddddddddddd",
            "Gone",
            position=-1,
            deleted_at="2026-12-20T00:00:00Z",
        ),
    ]
    entries = [
        entry_row("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2026-12-27", 2, "morning"),
        entry_row("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2026-12-26", 2),
        entry_row("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2026-12-25", 3, "sick"),
        entry_row("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2026-12-24", 0),
        # Ignored: deleted row and forbidden auto value uploaded by mistake.
        entry_row(
            "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "2026-12-23",
            2,
            deleted_at="2026-12-23T10:00:00Z",
        ),
        entry_row("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2026-12-21", 1),
        entry_row("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2026-12-22", 2, "back"),
        entry_row("bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "2026-12-27", 10000, "hot"),
        entry_row("bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "2026-12-26", 5000),
        entry_row("bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "2026-12-25", 3),
        entry_row("bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "2026-12-24", 8000),
        entry_row("cccccccccccccccccccccccccccccccc", "2026-12-20", 2),
        entry_row("dddddddddddddddddddddddddddddddd", "2026-12-20", 2),
    ]
    return FakeClient(habits, entries)


@pytest.fixture
def service(fake_client):
    return LoopService(make_config(), client=fake_client, now_fn=lambda: NOW)


def test_list_habits_hides_archived_and_deleted_by_default(service, fake_client):
    result = service.list_habits()
    assert result["read_only"] is True
    assert result["today"] == "2026-12-27"
    assert result["timezone"] == "Asia/Kolkata"
    assert result["first_weekday"] == "sunday"
    assert result["midnight_delay"] is False
    assert result["include_archived"] is False
    assert result["count"] == 2
    assert [h["name"] for h in result["habits"]] == ["Water", "Meditate"]
    assert fake_client.fetch_entries_calls == 0

    meditate = result["habits"][1]
    assert meditate["question"] == "Did you meditate?"
    assert meditate["color"] == {"palette_index": 3, "hex": "#FF8F00"}
    assert meditate["reminder"] == {
        "hour": 8,
        "minute": 30,
        "days_bitmask": (1 << 0) | (1 << 1) | (1 << 6),
        "weekdays": ["saturday", "sunday", "friday"],
    }
    water = result["habits"][0]
    assert water["is_numerical"] is True
    assert water["type"] == "numerical"
    assert water["frequency"]["numerator"] == 2
    assert water["frequency"]["denominator"] == 7
    assert water["target_type"] == "at_least"
    assert water["target_value"] == 8.0
    assert water["unit"] == "glasses"

    with_archived = service.list_habits(include_archived=True)
    assert with_archived["include_archived"] is True
    assert [h["name"] for h in with_archived["habits"]] == [
        "Water",
        "Meditate",
        "Old",
    ]
    assert all(h["name"] != "Gone" for h in with_archived["habits"])


def test_get_habit_resolves_uuid_name_and_substring(service):
    by_uuid = service.get_habit("AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
    assert by_uuid["uuid"] == "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    assert by_uuid["title"] == "Meditate"
    assert by_uuid["is_numerical"] is False
    assert by_uuid["notes"] == {"description": "Ten minutes"}
    assert by_uuid["overview"]["total_count"] == 3
    assert by_uuid["subtitle"]["reminder"]["weekdays"] == [
        "saturday",
        "sunday",
        "friday",
    ]

    by_name = service.get_habit("meditate")
    assert by_name["uuid"] == by_uuid["uuid"]
    by_substring = service.get_habit("Wat")
    assert by_substring["title"] == "Water"
    assert by_substring["is_numerical"] is True
    assert by_substring["subtitle"]["target_type_name"] == "at_least"
    assert by_substring["target"]["intervals"] == [7, 30, 91, 365]

    for key in (
        "subtitle",
        "overview",
        "notes",
        "target",
        "streaks",
        "scores",
        "frequency",
        "history",
        "bar",
        "meta",
    ):
        assert key in by_uuid
    assert by_uuid["meta"]["read_only"] is True
    assert by_uuid["meta"]["today"] == "2026-12-27"
    assert by_uuid["meta"]["first_weekday"] == "sunday"
    assert by_uuid["meta"]["score_bucket_days"] == 31
    assert by_uuid["meta"]["bar_bool_spinner"] == 0
    assert by_uuid["meta"]["bar_numerical_spinner"] == 0

    rendered = json.dumps(by_uuid)
    assert "pw-secret-value" not in rendered
    assert "sb_publishable_test" not in rendered
    assert "https://example.supabase.co" not in rendered


def test_get_habit_filters_deleted_and_unknown_entries():
    row = habit_row(
        "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
        "Every day",
        position=0,
    )
    entries = [
        entry_row("eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee", "2026-12-27", 2, "yes"),
        entry_row("eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee", "2026-12-26", 1),
        entry_row("eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee", "2026-12-25", -1, "note"),
        entry_row(
            "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
            "2026-12-24",
            2,
            deleted_at="2026-12-24T12:00:00Z",
        ),
        entry_row("eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee", "2026-12-23", 0),
    ]
    client = FakeClient([row], entries)
    service = LoopService(make_config(), client=client, now_fn=lambda: NOW)
    history = service.get_habit_history("Every day")
    by_date = {day["date"]: day for day in history["days"]}
    assert by_date["2026-12-27"]["original_value"] == 2
    assert by_date["2026-12-27"]["original_value_name"] == "YES_MANUAL"
    assert by_date["2026-12-25"]["original_value"] == -1
    assert by_date["2026-12-25"]["original_value_name"] == "UNKNOWN"
    assert by_date["2026-12-25"]["original_notes"] == "note"
    assert by_date["2026-12-25"]["square"] == "OFF"
    assert by_date["2026-12-24"]["original_value"] == -1
    assert "2026-12-23" in by_date


def test_resolution_errors_for_deleted_missing_and_ambiguous_habits(fake_client):
    service = LoopService(make_config(), client=fake_client, now_fn=lambda: NOW)
    with pytest.raises(ValueError, match="not found"):
        service.get_habit("Gone")
    with pytest.raises(ValueError, match="not found"):
        service.get_habit("No such habit")
    with pytest.raises(ValueError, match="must be"):
        service.get_habit("   ")
    with pytest.raises(ValueError, match="not found"):
        service.get_habit_history("Gone")

    duplicate_rows = [
        habit_row("11111111111111111111111111111111", "Run", position=0),
        habit_row("22222222222222222222222222222222", "Run", position=1),
        habit_row("33333333333333333333333333333333", "Running", position=2),
    ]
    dup_service = LoopService(
        make_config(), client=FakeClient(duplicate_rows, []), now_fn=lambda: NOW
    )
    with pytest.raises(ValueError, match="Multiple habits"):
        dup_service.get_habit("Run")
    assert dup_service.get_habit("22222222222222222222222222222222")["uuid"] == (
        "22222222222222222222222222222222"
    )

    similar_rows = [
        habit_row("44444444444444444444444444444444", "Morning Run", position=0),
        habit_row("55555555555555555555555555555555", "Evening Run", position=1),
    ]
    similar_service = LoopService(
        make_config(), client=FakeClient(similar_rows, []), now_fn=lambda: NOW
    )
    with pytest.raises(ValueError, match="Ambiguous habit"):
        similar_service.get_habit("Run")
    # Archived habits are still reachable by exact name.
    assert service.get_habit("Old")["title"] == "Old"


def test_get_habit_history_returns_newest_first_and_squares(service):
    history = service.get_habit_history("Meditate")
    assert history["read_only"] is True
    assert history["uuid"] == "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    assert history["title"] == "Meditate"
    assert history["is_numerical"] is False
    assert history["start_date"] == "2026-12-22"
    assert history["end_date"] == "2026-12-27"
    assert history["today"] == "2026-12-27"
    assert history["count"] == 6
    assert [d["date"] for d in history["days"]] == [
        "2026-12-27",
        "2026-12-26",
        "2026-12-25",
        "2026-12-24",
        "2026-12-23",
        "2026-12-22",
    ]
    days = {d["date"]: d for d in history["days"]}
    today = days["2026-12-27"]
    assert today["computed_value"] == 2
    assert today["computed_value_name"] == "YES_MANUAL"
    assert today["computed_notes"] == "morning"
    assert today["original_value"] == 2
    assert today["square"] == "ON"
    assert today["has_notes"] is True
    assert today["score"] > 0.0
    assert days["2026-12-25"]["computed_value"] == 3
    assert days["2026-12-25"]["square"] == "HATCHED"
    assert days["2026-12-24"]["computed_value"] == 0
    assert days["2026-12-24"]["square"] == "OFF"
    assert days["2026-12-23"]["computed_value"] == -1
    assert days["2026-12-23"]["computed_value_name"] == "UNKNOWN"
    assert days["2026-12-23"]["square"] == "OFF"

    partial = service.get_habit_history(
        "Meditate", start_date="2026-12-23", end_date="2026-12-25"
    )
    assert [d["date"] for d in partial["days"]] == [
        "2026-12-25",
        "2026-12-24",
        "2026-12-23",
    ]
    assert partial["count"] == 3

    with pytest.raises(ValueError, match="start_date"):
        service.get_habit_history(
            "Meditate", start_date="2026-12-26", end_date="2026-12-24"
        )
    with pytest.raises(ValueError):
        service.get_habit_history("Meditate", start_date="not-a-date")


def test_numerical_history_and_squares():
    client = FakeClient(
        [
            habit_row(
                "ffffffffffffffffffffffffffffffff",
                "Junk",
                type=1,
                target_type=1,
                target_value=2.0,
                unit="servings",
            )
        ],
        [
            entry_row("ffffffffffffffffffffffffffffffff", "2026-12-27", 1500),
            entry_row("ffffffffffffffffffffffffffffffff", "2026-12-26", 0),
            entry_row("ffffffffffffffffffffffffffffffff", "2026-12-25", 3000),
            entry_row("ffffffffffffffffffffffffffffffff", "2026-12-24", 3, "skip"),
        ],
    )
    service = LoopService(make_config(), client=client, now_fn=lambda: NOW)
    history = service.get_habit_history("Junk")
    days = {d["date"]: d for d in history["days"]}
    assert history["is_numerical"] is True
    assert days["2026-12-27"]["computed_value_name"] == "1.5"
    assert days["2026-12-27"]["square"] == "ON"
    assert days["2026-12-25"]["square"] == "GREY"
    assert days["2026-12-24"]["square"] == "HATCHED"


def test_midnight_delay_and_first_weekday_overrides():
    assert compute_today(NOW, "Asia/Kolkata", False) == day_from_iso("2026-12-27")
    assert compute_today(NOW, "Asia/Kolkata", True) == day_from_iso("2026-12-26")
    assert compute_today(datetime(2026, 12, 27, 18, 0), "UTC", False) == (
        day_from_iso("2026-12-27")
    )

    client = FakeClient(
        [
            habit_row(
                "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                "Meditate",
                position=1,
                reminder=(8, 30, 0b0011111),
            )
        ],
        [
            entry_row("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2026-12-27", 2),
            entry_row("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2026-12-26", 2),
        ],
    )
    service = LoopService(make_config(), client=client, now_fn=lambda: NOW)
    result = service.get_habit(
        "Meditate", first_weekday="monday", midnight_delay=True
    )
    assert result["meta"]["today"] == "2026-12-26"
    assert result["meta"]["first_weekday"] == "monday"
    assert result["meta"]["first_weekday_java_number"] == 2
    assert result["meta"]["midnight_delay"] is True
    assert any("Midnight delay is ON" in w for w in result["meta"]["warnings"])
    assert result["history"]["today"] == "2026-12-26"
    assert result["history"]["first_weekday"] == "monday"

    with pytest.raises(ValueError):
        service.get_habit("Meditate", first_weekday="funday")


def test_get_server_settings_reports_phone_settings_and_warnings(service):
    settings = service.get_server_settings()
    assert settings["read_only"] is True
    assert settings["today"] == "2026-12-27"
    assert settings["timezone"] == "Asia/Kolkata"
    assert settings["first_weekday"] == "sunday"
    assert settings["first_weekday_java_number"] == 1
    assert settings["midnight_delay"] is False
    assert settings["score_bucket_index"] == 2
    assert settings["score_bucket_days"] == 31
    assert settings["bar_bool_spinner"] == 0
    assert settings["bar_bool_bucket_days"] == 7
    assert settings["bar_numerical_spinner"] == 0
    assert settings["bar_numerical_bucket_days"] == 1
    assert settings["tools"] == [
        "list_habits",
        "get_habit",
        "get_habit_history",
        "get_server_settings",
    ]
    warnings = "\n".join(settings["warnings"])
    assert "Asia/Kolkata" in warnings
    assert "First weekday is sunday" in warnings
    assert "Midnight delay is OFF" in warnings
    assert "31 day" in warnings
    assert "boolean 7 day" in warnings
    assert "numerical 1 day" in warnings
    assert "Soft-deleted rows are always skipped" in warnings
    rendered = json.dumps(settings)
    assert "pw-secret-value" not in rendered
    assert "sb_publishable_test" not in rendered


def test_service_does_not_close_a_client_it_does_not_own(service, fake_client):
    service.close()
    assert fake_client.closed is False
