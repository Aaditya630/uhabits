"""Tests for configuration loading and key safety."""

from __future__ import annotations

import base64
import json

import pytest

from loop_mcp.config import (
    Config,
    ConfigError,
    load_config,
    parse_env_file,
    validate_publishable_key,
)


def make_jwt(role: str) -> str:
    def encode(data: dict) -> str:
        raw = json.dumps(data, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    return f"{encode({'alg': 'HS256', 'typ': 'JWT'})}.{encode({'role': role})}.signature"


def valid_env() -> dict[str, str]:
    return {
        "LOOP_SUPABASE_URL": "https://example.supabase.co/",
        "LOOP_SUPABASE_PUBLISHABLE_KEY": "sb_publishable_example",
        "LOOP_SUPABASE_EMAIL": "user@example.com",
        "LOOP_SUPABASE_PASSWORD": "super-secret-password",
    }


def test_defaults_match_phones_settings():
    cfg = load_config(env=valid_env())
    cfg.validate()
    assert cfg.supabase_url == "https://example.supabase.co"
    assert cfg.timezone == "Asia/Kolkata"
    assert cfg.first_weekday == "sunday"
    assert cfg.first_weekday_java == 1
    assert cfg.midnight_delay is False
    assert cfg.score_bucket_index == 2
    assert cfg.bar_bool_spinner == 0
    assert cfg.bar_numerical_spinner == 0


def test_repr_hides_sensitive_fields():
    cfg = load_config(env=valid_env())
    rendered = repr(cfg)
    assert "super-secret-password" not in rendered
    assert "sb_publishable_example" not in rendered


def test_validate_publishable_key_accepts_publishable_and_anon():
    validate_publishable_key("sb_publishable_abc")
    validate_publishable_key(make_jwt("anon"))


@pytest.mark.parametrize(
    "key",
    [
        "",
        "   ",
        "sb_secret_abc",
        make_jwt("service_role"),
    ],
)
def test_validate_publishable_key_rejects_secret_keys(key):
    with pytest.raises(ConfigError) as exc_info:
        validate_publishable_key(key)
    if key.strip():
        assert key.strip() not in str(exc_info.value)


def test_load_config_rejects_service_role_key_on_validate():
    env = valid_env()
    env["LOOP_SUPABASE_PUBLISHABLE_KEY"] = make_jwt("service_role")
    with pytest.raises(ConfigError, match="service_role"):
        load_config(env=env).validate()


@pytest.mark.parametrize(
    "name,value",
    [
        ("LOOP_SCORE_BUCKET_INDEX", "5"),
        ("LOOP_BAR_BOOL_SPINNER", "4"),
        ("LOOP_BAR_NUMERICAL_SPINNER", "5"),
        ("LOOP_TIMEZONE", "Not/A_Real_Zone"),
        ("LOOP_FIRST_WEEKDAY", "funday"),
        ("LOOP_MIDNIGHT_DELAY", "maybe"),
    ],
)
def test_load_config_rejects_bad_settings(name, value):
    env = valid_env()
    env[name] = value
    with pytest.raises((ConfigError, ValueError)):
        load_config(env=env).validate()


def test_first_weekday_accepts_name_or_calendar_number():
    env = valid_env()
    env["LOOP_FIRST_WEEKDAY"] = "2"
    cfg = load_config(env=env)
    assert cfg.first_weekday == "monday"
    assert cfg.first_weekday_java == 2
    env["LOOP_FIRST_WEEKDAY"] = "7"
    assert load_config(env=env).first_weekday == "saturday"

    cfg = Config(
        supabase_url="https://x.supabase.co",
        supabase_publishable_key="sb_publishable_x",
        supabase_email="a@b.c",
        supabase_password="p",
        first_weekday="Monday",
    )
    cfg.validate()
    assert cfg.first_weekday_java == 2


def test_load_config_boolean_and_bucket_overrides():
    env = valid_env()
    env.update(
        {
            "LOOP_TIMEZONE": "UTC",
            "LOOP_FIRST_WEEKDAY": "monday",
            "LOOP_MIDNIGHT_DELAY": "yes",
            "LOOP_SCORE_BUCKET_INDEX": "4",
            "LOOP_BAR_BOOL_SPINNER": "3",
            "LOOP_BAR_NUMERICAL_SPINNER": "2",
        }
    )
    cfg = load_config(env=env)
    cfg.validate()
    assert cfg.timezone == "UTC"
    assert cfg.first_weekday_java == 2
    assert cfg.midnight_delay is True
    assert cfg.score_bucket_index == 4
    assert cfg.bar_bool_spinner == 3
    assert cfg.bar_numerical_spinner == 2


def test_parse_env_file_and_environment_precedence(tmp_path):
    env_file = tmp_path / "loop.env"
    env_file.write_text(
        "# comment\n"
        "export LOOP_SUPABASE_URL='https://from-file.supabase.co'\n"
        'LOOP_SUPABASE_EMAIL="file@example.com"\n'
        "LOOP_SUPABASE_PASSWORD=file-password\n"
        "IGNORED_LINE\n",
        encoding="utf-8",
    )
    parsed = parse_env_file(env_file)
    assert parsed["LOOP_SUPABASE_URL"] == "https://from-file.supabase.co"
    assert parsed["LOOP_SUPABASE_EMAIL"] == "file@example.com"
    assert "IGNORED_LINE" not in parsed
    assert parse_env_file(tmp_path / "missing.env") == {}

    env = {"LOOP_SUPABASE_EMAIL": "process@example.com"}
    cfg = load_config(env=env, env_file=env_file)
    assert cfg.supabase_url == "https://from-file.supabase.co"
    assert cfg.supabase_email == "process@example.com"
    assert cfg.supabase_password == "file-password"


def test_validate_reports_missing_without_secret_values():
    with pytest.raises(ConfigError) as exc_info:
        Config("", "", "", "").validate()
    message = str(exc_info.value)
    for name in (
        "LOOP_SUPABASE_URL",
        "LOOP_SUPABASE_PUBLISHABLE_KEY",
        "LOOP_SUPABASE_EMAIL",
        "LOOP_SUPABASE_PASSWORD",
    ):
        assert name in message
