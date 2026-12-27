"""Configuration for the read-only Loop MCP server.

Secrets are read from the process environment or a user-owned env file. They
are never logged, printed, or embedded in tool responses.
"""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional
from zoneinfo import ZoneInfo

from .statistics import (
    JAVA_WEEKDAY_NUMBER,
    parse_first_weekday,
    weekday_name_for_java_number,
)

DEFAULT_ENV_FILE = Path.home() / ".config" / "loop-mcp" / "loop-mcp.env"


class ConfigError(Exception):
    pass


@dataclass
class Config:
    supabase_url: str
    supabase_publishable_key: str = field(repr=False)
    supabase_email: str
    supabase_password: str = field(repr=False)
    timezone: str = "Asia/Kolkata"
    first_weekday: str = "sunday"
    midnight_delay: bool = False
    score_bucket_index: int = 2
    bar_bool_spinner: int = 0
    bar_numerical_spinner: int = 0
    env_file: Optional[Path] = None

    @property
    def first_weekday_java(self) -> int:
        return parse_first_weekday(self.first_weekday)

    @property
    def first_weekday_name(self) -> str:
        return weekday_name_for_java_number(self.first_weekday_java)

    def validate(self) -> None:
        missing = []
        if not self.supabase_url.strip():
            missing.append("LOOP_SUPABASE_URL")
        if not self.supabase_publishable_key.strip():
            missing.append("LOOP_SUPABASE_PUBLISHABLE_KEY")
        if not self.supabase_email.strip():
            missing.append("LOOP_SUPABASE_EMAIL")
        if not self.supabase_password:
            missing.append("LOOP_SUPABASE_PASSWORD")
        if missing:
            raise ConfigError("Missing required configuration: " + ", ".join(missing))
        if not self.supabase_url.strip().lower().startswith(("https://", "http://")):
            raise ConfigError("LOOP_SUPABASE_URL must start with https:// or http://")
        validate_publishable_key(self.supabase_publishable_key)
        parse_first_weekday(self.first_weekday)
        if not 0 <= int(self.score_bucket_index) <= 4:
            raise ConfigError("LOOP_SCORE_BUCKET_INDEX must be 0..4")
        if not 0 <= int(self.bar_bool_spinner) <= 3:
            raise ConfigError("LOOP_BAR_BOOL_SPINNER must be 0..3")
        if not 0 <= int(self.bar_numerical_spinner) <= 4:
            raise ConfigError("LOOP_BAR_NUMERICAL_SPINNER must be 0..4")
        if not self.timezone.strip():
            raise ConfigError("LOOP_TIMEZONE must not be blank")
        try:
            ZoneInfo(self.timezone)
        except Exception as exc:
            raise ConfigError(f"Unknown LOOP_TIMEZONE: {self.timezone!r}") from exc


def validate_publishable_key(key: str) -> None:
    key = key.strip()
    if not key:
        raise ConfigError("Publishable key is missing")
    lower = key.lower()
    if lower.startswith("sb_secret_"):
        raise ConfigError("Refusing a Supabase secret key; use only the publishable key")
    if key.startswith("eyJ"):
        # Legacy JWT keys: decode payload only to reject service_role. Never print.
        try:
            payload_part = key.split(".")[1]
            padding = "=" * (-len(payload_part) % 4)
            payload = json.loads(
                base64.urlsafe_b64decode(payload_part + padding).decode("utf-8")
            )
            if payload.get("role") == "service_role":
                raise ConfigError(
                    "Refusing a service_role key; use only the publishable key"
                )
        except ConfigError:
            raise
        except Exception:
            pass  # Not decodable as JWT; Supabase will validate it.


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key] = value
    return values


def _parse_bool(value: str, name: str) -> bool:
    lowered = value.strip().lower()
    if lowered in ("1", "true", "yes", "on"):
        return True
    if lowered in ("0", "false", "no", "off", ""):
        return False
    raise ConfigError(f"{name} must be true or false")


def load_config(
    env: Optional[Mapping[str, str]] = None,
    env_file: Optional[Path | str] = None,
) -> Config:
    source = os.environ if env is None else env
    chosen_env_file: Optional[Path] = None
    if env_file is not None:
        chosen_env_file = Path(env_file).expanduser()
    elif source.get("LOOP_MCP_ENV_FILE"):
        chosen_env_file = Path(source["LOOP_MCP_ENV_FILE"]).expanduser()
    elif env is None:
        chosen_env_file = DEFAULT_ENV_FILE

    file_values: dict[str, str] = {}
    if chosen_env_file is not None:
        file_values = parse_env_file(chosen_env_file)

    def get(name: str, default: str = "") -> str:
        if name in source:
            return source[name]
        return file_values.get(name, default)

    first_weekday = get("LOOP_FIRST_WEEKDAY", "sunday").strip().lower()
    if first_weekday in JAVA_WEEKDAY_NUMBER:
        normalized_weekday = first_weekday
    else:
        normalized_weekday = weekday_name_for_java_number(
            parse_first_weekday(first_weekday)
        )

    config = Config(
        supabase_url=get("LOOP_SUPABASE_URL").strip().rstrip("/"),
        supabase_publishable_key=get("LOOP_SUPABASE_PUBLISHABLE_KEY").strip(),
        supabase_email=get("LOOP_SUPABASE_EMAIL").strip(),
        supabase_password=get("LOOP_SUPABASE_PASSWORD"),
        timezone=get("LOOP_TIMEZONE", "Asia/Kolkata").strip(),
        first_weekday=normalized_weekday,
        midnight_delay=_parse_bool(
            get("LOOP_MIDNIGHT_DELAY", "false"), "LOOP_MIDNIGHT_DELAY"
        ),
        score_bucket_index=int(get("LOOP_SCORE_BUCKET_INDEX", "2")),
        bar_bool_spinner=int(get("LOOP_BAR_BOOL_SPINNER", "0")),
        bar_numerical_spinner=int(get("LOOP_BAR_NUMERICAL_SPINNER", "0")),
        env_file=chosen_env_file if chosen_env_file and chosen_env_file.exists() else None,
    )
    return config
