"""Tests for the read-only phone-history vs Supabase verifier."""

from __future__ import annotations

import argparse
import json
import sqlite3

import verify_history
from loop_mcp.config import Config
from loop_mcp.statistics import (
    day_from_iso,
    timestamp_ms_from_day,
)

from verify_history import _read_phone_db, _today_for, verify


class FakeClient:
    def __init__(self, habits, entries):
        self.habits = habits
        self.entries = entries
        self.closed = False

    def fetch_habits(self):
        return list(self.habits)

    def fetch_entries(self):
        return list(self.entries)

    def close(self):
        self.closed = True


def make_config() -> Config:
    return Config(
        supabase_url="https://example.supabase.co",
        supabase_publishable_key="sb_publishable_test",
        supabase_email="user@example.com",
        supabase_password="pw-secret",
        timezone="Asia/Kolkata",
    )


def make_phone_db(path, habits, repetitions):
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        create table Habits (
            id integer primary key,
            uuid text,
            name text,
            archived integer not null default 0
        );
        create table Repetitions (
            id integer primary key,
            habit integer not null,
            timestamp integer not null,
            value integer not null,
            notes text not null default ''
        );
        """
    )
    for habit_id, uuid, name, archived in habits:
        conn.execute(
            "insert into Habits(id, uuid, name, archived) values (?, ?, ?, ?)",
            (habit_id, uuid, name, archived),
        )
    for habit_id, date_str, value, notes in repetitions:
        ts = timestamp_ms_from_day(day_from_iso(date_str))
        conn.execute(
            "insert into Repetitions(habit, timestamp, value, notes) values (?, ?, ?, ?)",
            (habit_id, ts, value, notes),
        )
    conn.commit()
    conn.close()


def cloud_habit(uuid, name, deleted_at=None):
    return {
        "habit_uuid": uuid,
        "name": name,
        "deleted_at": deleted_at,
    }


def cloud_entry(uuid, date, value, notes="", deleted_at=None):
    return {
        "habit_uuid": uuid,
        "entry_date": date,
        "value": value,
        "notes": notes,
        "deleted_at": deleted_at,
    }


def run_verify(tmp_path, monkeypatch, phone_habits, phone_reps, cloud_habits, cloud_entries, *, as_json=True):
    db_path = tmp_path / "uhabits.db"
    make_phone_db(db_path, phone_habits, phone_reps)
    fake = FakeClient(cloud_habits, cloud_entries)
    config = make_config()
    monkeypatch.setattr(
        verify_history,
        "_make_client",
        lambda args: (fake, config),
    )
    args = argparse.Namespace(
        uhabits_db=str(db_path),
        env_file=None,
        json=as_json,
    )
    code = verify(args)
    return code, fake, config


def test_read_phone_db_maps_and_reports_duplicates(tmp_path):
    db_path = tmp_path / "uhabits.db"
    make_phone_db(
        db_path,
        [
            (1, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "Walk", 0),
            (2, "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "Old", 1),
            (3, "", "No uuid", 0),
        ],
        [
            (1, "2020-01-01", 2, "first"),
            (1, "2020-01-01", 0, "replacement"),
            (2, "2020-01-02", 3, ""),
            (3, "2020-01-03", 2, ""),
        ],
    )
    habits, entries, stats = _read_phone_db(db_path)
    assert [h["name"] for h in habits] == ["Walk", "Old", "No uuid"]
    assert len(entries) == 2
    assert entries[("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2020-01-01")]["value"] == 0
    assert entries[("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2020-01-01")]["notes"] == "replacement"
    assert entries[("bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "2020-01-02")]["value"] == 3
    assert stats["table_rep_rows"] == 4
    assert stats["duplicate_key_rows"] == 1
    assert stats["missing_uuid_rows"] == 1
    assert len(stats["unresolved_habits"]) == 1


def test_verify_ok_with_full_old_history(tmp_path, monkeypatch, capsys):
    phone_habits = [
        (1, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "Walk", 0),
        (2, "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "Old", 1),
    ]
    phone_reps = [
        (1, "2020-01-01", 2, "good"),
        (1, "2020-01-02", 3, "sick"),
        (1, "2020-01-03", 0, ""),
        (2, "2020-01-04", 2, ""),
    ]
    cloud_habits = [
        cloud_habit("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "Walk"),
        cloud_habit("bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "Old renamed"),
    ]
    cloud_entries = [
        cloud_entry("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2020-01-01", 2, "good"),
        cloud_entry("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2020-01-02", 3, "sick"),
        cloud_entry("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2020-01-03", 0),
        cloud_entry("bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "2020-01-04", 2),
        # Cloud-only entry added from the web extension.
        cloud_entry("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2020-01-05", 2),
        # Deleted cloud rows are counted but ignored.
        cloud_entry(
            "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "2020-01-06",
            2,
            deleted_at="2020-01-07T00:00:00Z",
        ),
    ]
    code, fake, _config = run_verify(
        tmp_path,
        monkeypatch,
        phone_habits,
        phone_reps,
        cloud_habits,
        cloud_entries,
    )
    assert code == 0
    assert fake.closed is True
    summary = json.loads(capsys.readouterr().out)
    assert summary["ok"] is True
    assert summary["old_history_ok"] is True
    assert summary["phone_habits"] == 2
    assert summary["phone_entries"] == 4
    assert summary["cloud_active_habits"] == 2
    assert summary["cloud_active_entries"] == 5
    assert summary["cloud_deleted_entries"] == 1
    assert summary["missing_habits"] == []
    assert summary["missing_entries"] == 0
    assert summary["old_history_mismatches"] == 0
    assert summary["cloud_only_entries"] == 1
    assert summary["renamed_habits"] == [
        {
            "uuid": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            "phone_name": "Old",
            "cloud_name": "Old renamed",
        }
    ]


def test_today_local_edit_difference_does_not_fail_old_history(tmp_path, monkeypatch, capsys):
    today = _today_for(make_config())
    phone_habits = [(1, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "Walk", 0)]
    phone_reps = [(1, today, -1, "")]
    cloud_habits = [cloud_habit("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "Walk")]
    cloud_entries = [cloud_entry("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", today, 0)]
    code, _fake, _config = run_verify(
        tmp_path,
        monkeypatch,
        phone_habits,
        phone_reps,
        cloud_habits,
        cloud_entries,
    )
    assert code == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["ok"] is True
    assert summary["old_history_mismatches"] == 0
    assert summary["today_mismatches"] == 1
    assert summary["today"] == today


def test_old_value_mismatch_fails(tmp_path, monkeypatch, capsys):
    phone_habits = [(1, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "Walk", 0)]
    phone_reps = [(1, "2020-01-01", 2, "good")]
    cloud_habits = [cloud_habit("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "Walk")]
    cloud_entries = [cloud_entry("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2020-01-01", 0, "good")]
    code, _fake, _config = run_verify(
        tmp_path,
        monkeypatch,
        phone_habits,
        phone_reps,
        cloud_habits,
        cloud_entries,
    )
    assert code == 1
    summary = json.loads(capsys.readouterr().out)
    assert summary["ok"] is False
    assert summary["old_history_mismatches"] == 1
    assert summary["mismatched_entries"] == 1
    assert summary["examples"]["mismatched_entries"][0]["phone_value"] == 2
    assert summary["examples"]["mismatched_entries"][0]["cloud_value"] == 0


def test_old_notes_mismatch_fails(tmp_path, monkeypatch, capsys):
    phone_habits = [(1, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "Walk", 0)]
    phone_reps = [(1, "2020-01-01", 2, "good")]
    cloud_habits = [cloud_habit("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "Walk")]
    cloud_entries = [cloud_entry("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2020-01-01", 2, "")]
    code, _fake, _config = run_verify(
        tmp_path,
        monkeypatch,
        phone_habits,
        phone_reps,
        cloud_habits,
        cloud_entries,
    )
    assert code == 1
    summary = json.loads(capsys.readouterr().out)
    assert summary["old_history_mismatches"] == 1
    mismatch = summary["examples"]["mismatched_entries"][0]
    assert mismatch["phone_notes"] == "good"
    assert mismatch["cloud_notes"] == ""


def test_missing_entry_and_missing_habit_fail(tmp_path, monkeypatch, capsys):
    phone_habits = [
        (1, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "Walk", 0),
        (2, "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "Gone", 0),
    ]
    phone_reps = [
        (1, "2020-01-01", 2, ""),
        (1, "2020-01-02", 2, ""),
    ]
    cloud_habits = [
        cloud_habit("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "Walk"),
        cloud_habit(
            "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            "Gone",
            deleted_at="2020-01-03T00:00:00Z",
        ),
    ]
    cloud_entries = [
        cloud_entry("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2020-01-01", 2),
    ]
    code, _fake, _config = run_verify(
        tmp_path,
        monkeypatch,
        phone_habits,
        phone_reps,
        cloud_habits,
        cloud_entries,
    )
    assert code == 1
    summary = json.loads(capsys.readouterr().out)
    assert summary["ok"] is False
    assert summary["missing_entries"] == 1
    assert summary["deleted_cloud_habits"] == ["bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"]
    assert summary["examples"]["missing_entries"][0]["date"] == "2020-01-02"


def test_missing_cloud_habit_and_unresolved_phone_uuid_fail(tmp_path, monkeypatch, capsys):
    phone_habits = [
        (1, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "Walk", 0),
        (2, "", "No uuid", 0),
    ]
    phone_reps = [(1, "2020-01-01", 2, "")]
    cloud_habits = []
    cloud_entries = []
    code, _fake, _config = run_verify(
        tmp_path,
        monkeypatch,
        phone_habits,
        phone_reps,
        cloud_habits,
        cloud_entries,
    )
    assert code == 1
    summary = json.loads(capsys.readouterr().out)
    assert summary["ok"] is False
    assert "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" in summary["missing_habits"]
    assert any("No uuid" in item for item in summary["missing_habits"])
    assert summary["phone_missing_uuid_rows"] == 0


def test_text_output_is_readable_and_hides_no_secrets(tmp_path, monkeypatch, capsys):
    phone_habits = [(1, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "Walk", 0)]
    phone_reps = [(1, "2020-01-01", 2, "")]
    cloud_habits = [cloud_habit("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "Walk")]
    cloud_entries = [cloud_entry("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2020-01-01", 2)]
    code, _fake, _config = run_verify(
        tmp_path,
        monkeypatch,
        phone_habits,
        phone_reps,
        cloud_habits,
        cloud_entries,
        as_json=False,
    )
    assert code == 0
    output = capsys.readouterr().out
    assert "Phone database: 1 habits, 1 dated entries" in output
    assert "RESULT: OK" in output
    assert "pw-secret" not in output
    assert "sb_publishable_test" not in output
