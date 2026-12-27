#!/usr/bin/env python3
"""Read-only check: is all old Loop phone history present in Supabase?

Compares a copied phone ``uhabits.db`` (Loop's database, never modified) with
the full, paginated Supabase data for the signed-in user. It only reads from
Supabase. Tokens, passwords, and keys are never printed.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone as dt_timezone
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

from loop_mcp.config import Config, ConfigError, load_config
from loop_mcp.statistics import day_from_timestamp_ms, iso_from_day
from loop_mcp.supabase import AuthError, SupabaseClient, SupabaseError


def _is_deleted(row: dict[str, Any]) -> bool:
    value = row.get("deleted_at")
    return value is not None and str(value).strip() != ""


def _open_read_only(path: Path) -> sqlite3.Connection:
    uri = path.resolve().as_uri() + "?mode=ro"
    return sqlite3.connect(uri, uri=True)


def _read_phone_db(
    path: Path,
) -> tuple[list[dict[str, Any]], dict[tuple[str, str], dict[str, Any]], dict[str, Any]]:
    """Returns (habits, entries by (uuid, date), stats) from a copied Loop DB."""
    conn = _open_read_only(path)
    try:
        conn.row_factory = sqlite3.Row
        habit_rows = conn.execute(
            "select id, uuid, name, archived from Habits order by id"
        ).fetchall()
        habits: list[dict[str, Any]] = []
        id_to_uuid: dict[int, str] = {}
        unresolved_habits: list[dict[str, Any]] = []
        for row in habit_rows:
            uuid = str(row["uuid"] or "").strip()
            habit = {
                "id": int(row["id"]),
                "uuid": uuid,
                "name": str(row["name"] or ""),
                "archived": bool(row["archived"]),
            }
            habits.append(habit)
            if uuid:
                id_to_uuid[int(row["id"])] = uuid
            else:
                unresolved_habits.append(habit)

        entries: dict[tuple[str, str], dict[str, Any]] = {}
        duplicate_rows = 0
        duplicate_examples: list[dict[str, Any]] = []
        missing_uuid_rows = 0
        rep_rows = conn.execute(
            "select habit, timestamp, value, notes from Repetitions"
        ).fetchall()
        for row in rep_rows:
            habit_id = int(row["habit"])
            uuid = id_to_uuid.get(habit_id)
            if not uuid:
                missing_uuid_rows += 1
                continue
            ts_ms = int(row["timestamp"])
            day = day_from_timestamp_ms(ts_ms)
            date_str = iso_from_day(day)
            key = (uuid, date_str)
            item = {
                "uuid": uuid,
                "date": date_str,
                "value": int(row["value"]),
                "notes": str(row["notes"] or ""),
            }
            if key in entries:
                duplicate_rows += 1
                if len(duplicate_examples) < 10:
                    duplicate_examples.append(
                        {
                            "uuid": uuid,
                            "date": date_str,
                            "kept": entries[key],
                            "duplicate": item,
                        }
                    )
            entries[key] = item

        return habits, entries, {
            "table_habit_rows": len(habit_rows),
            "table_rep_rows": len(rep_rows),
            "unresolved_habits": unresolved_habits,
            "missing_uuid_rows": missing_uuid_rows,
            "duplicate_key_rows": duplicate_rows,
            "duplicate_examples": duplicate_examples,
        }
    finally:
        conn.close()


def _make_client(args: argparse.Namespace) -> tuple[SupabaseClient, Config]:
    config = load_config(env_file=args.env_file)
    config.validate()
    client = SupabaseClient(
        url=config.supabase_url,
        publishable_key=config.supabase_publishable_key,
        email=config.supabase_email,
        password=config.supabase_password,
    )
    return client, config


def _today_for(config: Config) -> str:
    local = datetime.now(dt_timezone.utc).astimezone(ZoneInfo(config.timezone))
    if config.midnight_delay:
        local = local - timedelta(hours=3)
    return local.date().isoformat()


def verify(args: argparse.Namespace) -> int:
    phone_habits, phone_entries, phone_stats = _read_phone_db(
        Path(args.uhabits_db).expanduser()
    )
    client, config = _make_client(args)
    today = _today_for(config)
    try:
        cloud_habit_rows = client.fetch_habits()
        cloud_entry_rows = client.fetch_entries()
    finally:
        client.close()

    cloud_active_habits: dict[str, dict[str, Any]] = {}
    cloud_deleted_habits: set[str] = set()
    for row in cloud_habit_rows:
        uuid = str(row.get("habit_uuid") or "").strip()
        if not uuid:
            continue
        if _is_deleted(row):
            cloud_deleted_habits.add(uuid)
        else:
            cloud_active_habits[uuid] = row

    cloud_active_entries: dict[tuple[str, str], dict[str, Any]] = {}
    cloud_deleted_entries = 0
    for row in cloud_entry_rows:
        uuid = str(row.get("habit_uuid") or "").strip()
        date_str = str(row.get("entry_date") or "").strip()[:10]
        if not uuid or not date_str:
            continue
        if _is_deleted(row):
            cloud_deleted_entries += 1
            continue
        cloud_active_entries[(uuid, date_str)] = {
            "uuid": uuid,
            "date": date_str,
            "value": int(row.get("value")),
            "notes": str(row.get("notes") or ""),
        }

    phone_uuids = {h["uuid"] for h in phone_habits if h["uuid"]}
    missing_habits = []
    deleted_cloud_habits = []
    for uuid in sorted(phone_uuids):
        if uuid not in cloud_active_habits:
            if uuid in cloud_deleted_habits:
                deleted_cloud_habits.append(uuid)
            else:
                missing_habits.append(uuid)
    for habit in phone_stats["unresolved_habits"]:
        missing_habits.append(f"<no uuid for phone habit id {habit['id']}: {habit['name']}>")

    missing_entries: list[dict[str, Any]] = []
    mismatched_entries: list[dict[str, Any]] = []
    for key, phone_entry in sorted(phone_entries.items()):
        cloud = cloud_active_entries.get(key)
        if cloud is None:
            missing_entries.append(phone_entry)
            continue
        if cloud["value"] != phone_entry["value"] or cloud["notes"] != phone_entry["notes"]:
            mismatched_entries.append(
                {
                    "uuid": phone_entry["uuid"],
                    "date": phone_entry["date"],
                    "phone_value": phone_entry["value"],
                    "cloud_value": cloud["value"],
                    "phone_notes": phone_entry["notes"],
                    "cloud_notes": cloud["notes"],
                }
            )

    old_mismatches = [m for m in mismatched_entries if m["date"] < today]
    today_mismatches = [m for m in mismatched_entries if m["date"] >= today]

    cloud_only = [
        cloud_active_entries[key]
        for key in sorted(cloud_active_entries)
        if key not in phone_entries
    ]
    phone_habit_names = {h["uuid"]: h["name"] for h in phone_habits if h["uuid"]}
    renamed = []
    for uuid in sorted(phone_uuids):
        cloud = cloud_active_habits.get(uuid)
        if cloud and str(cloud.get("name") or "") != phone_habit_names.get(uuid, ""):
            renamed.append(
                {
                    "uuid": uuid,
                    "phone_name": phone_habit_names.get(uuid, ""),
                    "cloud_name": str(cloud.get("name") or ""),
                }
            )

    ok = (
        not missing_habits
        and not deleted_cloud_habits
        and not missing_entries
        and not old_mismatches
    )
    summary = {
        "ok": ok,
        "old_history_ok": ok,
        "today": today,
        "phone_habits": len(phone_habits),
        "phone_entries": len(phone_entries),
        "phone_raw_repetition_rows": phone_stats["table_rep_rows"],
        "phone_duplicate_date_rows": phone_stats["duplicate_key_rows"],
        "phone_missing_uuid_rows": phone_stats["missing_uuid_rows"],
        "cloud_habit_rows": len(cloud_habit_rows),
        "cloud_active_habits": len(cloud_active_habits),
        "cloud_deleted_habits": len(cloud_deleted_habits),
        "cloud_entry_rows": len(cloud_entry_rows),
        "cloud_active_entries": len(cloud_active_entries),
        "cloud_deleted_entries": cloud_deleted_entries,
        "missing_habits": missing_habits,
        "deleted_cloud_habits": deleted_cloud_habits,
        "missing_entries": len(missing_entries),
        "mismatched_entries": len(mismatched_entries),
        "old_history_mismatches": len(old_mismatches),
        "today_mismatches": len(today_mismatches),
        "cloud_only_entries": len(cloud_only),
        "renamed_habits": renamed,
        "examples": {
            "missing_entries": missing_entries[:15],
            "mismatched_entries": old_mismatches[:15],
            "today_mismatches": today_mismatches[:15],
            "cloud_only_entries": cloud_only[:15],
            "duplicate_phone_rows": phone_stats["duplicate_examples"],
        },
    }

    if args.json:
        import json

        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(f"Phone database: {summary['phone_habits']} habits, "
              f"{summary['phone_entries']} dated entries "
              f"({summary['phone_raw_repetition_rows']} repetition rows)")
        print(f"Supabase cloud: {summary['cloud_active_habits']} active habits, "
              f"{summary['cloud_active_entries']} active entries "
              f"({summary['cloud_deleted_habits']} deleted habits, "
              f"{summary['cloud_deleted_entries']} deleted entries)")
        print(f"Missing active phone habits in cloud: {len(missing_habits)}")
        for uuid in missing_habits[:15]:
            print(f"  - {uuid}")
        if deleted_cloud_habits:
            print(f"Phone habits deleted in cloud: {len(deleted_cloud_habits)}")
            for uuid in deleted_cloud_habits[:15]:
                print(f"  - {uuid}")
        print(f"Missing phone entries in cloud: {summary['missing_entries']}")
        for item in summary["examples"]["missing_entries"]:
            print(f"  - {item['uuid']} {item['date']} value={item['value']} notes={item['notes']!r}")
        print(f"Old phone entries that differ in cloud (before {today}): {summary['old_history_mismatches']}")
        for item in summary["examples"]["mismatched_entries"]:
            print(
                f"  - {item['uuid']} {item['date']} "
                f"value {item['phone_value']} vs {item['cloud_value']}, "
                f"notes {item['phone_notes']!r} vs {item['cloud_notes']!r}"
            )
        if today_mismatches:
            print(f"Phone entries for today that differ (not yet synced / local edits): {summary['today_mismatches']}")
            for item in summary["examples"]["today_mismatches"]:
                print(
                    f"  - {item['uuid']} {item['date']} "
                    f"value {item['phone_value']} vs {item['cloud_value']}, "
                    f"notes {item['phone_notes']!r} vs {item['cloud_notes']!r}"
                )
        print(f"Cloud-only active entries (not in phone copy): {summary['cloud_only_entries']}")
        for item in summary["examples"]["cloud_only_entries"]:
            print(f"  - {item['uuid']} {item['date']} value={item['value']} notes={item['notes']!r}")
        if renamed:
            print(f"Name differences (informational): {len(renamed)}")
        if phone_stats["missing_uuid_rows"]:
            print(f"Phone repetitions with no matching habit uuid: {phone_stats['missing_uuid_rows']}")
        if summary["phone_duplicate_date_rows"]:
            print(f"Phone duplicate habit/date rows: {summary['phone_duplicate_date_rows']}")
        print(
            f"RESULT: OK - all phone history before {today} is in Supabase with the same value and notes."
            if ok
            else "RESULT: PROBLEM - some old phone history is missing or differs in Supabase."
        )
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Read-only check that old Loop phone history exists in Supabase."
    )
    parser.add_argument(
        "--uhabits-db",
        required=True,
        help="Path to a copied copy of phone databases/uhabits.db (never the live file).",
    )
    parser.add_argument(
        "--env-file",
        help=(
            "User-owned env file with LOOP_SUPABASE_URL, "
            "LOOP_SUPABASE_PUBLISHABLE_KEY, LOOP_SUPABASE_EMAIL, and "
            "LOOP_SUPABASE_PASSWORD (or set those env vars)."
        ),
    )
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return verify(args)
    except (ConfigError, AuthError, SupabaseError, sqlite3.Error, OSError) as exc:
        print(f"verify_history failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
