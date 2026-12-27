"""Read-only Supabase Auth + PostgREST client.

Only auth sign-in/refresh (POST to /auth/v1/token) and data GET requests exist
in this class. There are intentionally no insert/update/delete methods.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import httpx

from .config import validate_publishable_key


class SupabaseError(Exception):
    pass


class AuthError(SupabaseError):
    pass


@dataclass
class AuthSession:
    email: str = ""
    user_id: str = ""
    access_token: str = field(default="", repr=False)
    refresh_token: str = field(default="", repr=False)
    expires_at: float = 0.0


def _safe_error_message(response: httpx.Response) -> str:
    try:
        data = response.json()
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    for key in ("error_description", "msg", "message", "error"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:240]
    return ""


class SupabaseClient:
    def __init__(
        self,
        url: str,
        publishable_key: str,
        email: str = "",
        password: str = "",
        *,
        transport: Optional[httpx.BaseTransport] = None,
        timeout: float = 30.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        validate_publishable_key(publishable_key)
        self._base_url = url.strip().rstrip("/")
        if not self._base_url:
            raise SupabaseError("Supabase URL is missing")
        self._publishable_key = publishable_key.strip()
        self._email = email.strip()
        self._password = password
        self._clock = clock
        self._client = httpx.Client(timeout=timeout, transport=transport)
        self._lock = threading.RLock()
        self._session = AuthSession()

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "SupabaseClient":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    # ---- Auth -----------------------------------------------------------
    def sign_in(self, email: Optional[str] = None, password: Optional[str] = None) -> AuthSession:
        use_email = (email if email is not None else self._email).strip()
        use_password = password if password is not None else self._password
        if not use_email or not use_password:
            raise AuthError("Supabase email/password is not configured")
        response = self._client.post(
            f"{self._base_url}/auth/v1/token",
            params={"grant_type": "password"},
            headers=self._auth_request_headers(),
            json={"email": use_email, "password": use_password},
        )
        if not 200 <= response.status_code < 300:
            message = _safe_error_message(response)
            detail = f": {message}" if message else ""
            raise AuthError(f"Supabase sign-in failed ({response.status_code}){detail}")
        data = self._json_dict(response, "sign-in")
        session = self._session_from_auth_response(data, fallback_email=use_email)
        with self._lock:
            self._session = session
        return session

    def set_session(
        self,
        access_token: str,
        refresh_token: str = "",
        expires_at: float = 0.0,
        email: str = "",
        user_id: str = "",
    ) -> None:
        with self._lock:
            self._session = AuthSession(
                email=email,
                user_id=user_id,
                access_token=access_token,
                refresh_token=refresh_token,
                expires_at=float(expires_at or 0.0),
            )

    def _session_from_auth_response(self, data: dict[str, Any], fallback_email: str) -> AuthSession:
        access_token = str(data.get("access_token") or "")
        refresh_token = str(data.get("refresh_token") or "")
        try:
            expires_in = int(data.get("expires_in") or 3600)
        except (TypeError, ValueError):
            expires_in = 3600
        user = data.get("user") if isinstance(data.get("user"), dict) else {}
        user_id = str(user.get("id") or "")
        email = str(user.get("email") or "").strip() or fallback_email
        if not access_token or not user_id and not fallback_email:
            raise AuthError("Supabase auth response did not contain a usable session")
        return AuthSession(
            email=email,
            user_id=user_id,
            access_token=access_token,
            refresh_token=refresh_token,
            expires_at=self._clock() + expires_in,
        )

    def _refresh_locked(self) -> AuthSession:
        with self._lock:
            current = self._session
            if not current.refresh_token:
                if self._email and self._password:
                    return self._sign_in_locked()
                raise AuthError(
                    "Supabase session expired and no refresh token is available"
                )
            response = self._client.post(
                f"{self._base_url}/auth/v1/token",
                params={"grant_type": "refresh_token"},
                headers=self._auth_request_headers(),
                json={"refresh_token": current.refresh_token},
            )
            if not 200 <= response.status_code < 300:
                message = _safe_error_message(response)
                detail = f": {message}" if message else ""
                raise AuthError(
                    f"Supabase token refresh failed ({response.status_code}){detail}"
                )
            data = self._json_dict(response, "token refresh")
            data.setdefault("refresh_token", current.refresh_token)
            refreshed = self._session_from_auth_response(
                data, fallback_email=current.email or self._email
            )
            if not refreshed.refresh_token:
                refreshed.refresh_token = current.refresh_token
            self._session = refreshed
            return refreshed

    def _sign_in_locked(self) -> AuthSession:
        # Called while holding self._lock; sign_in also acquires the RLock.
        return self.sign_in()

    def _ensure_session_locked(self, force_refresh: bool = False) -> AuthSession:
        with self._lock:
            current = self._session
            if current.access_token and not force_refresh and (
                current.expires_at <= 0 or current.expires_at > self._clock() + 30
            ):
                return current
            if current.refresh_token and not force_refresh:
                return self._refresh_locked()
            if current.refresh_token and force_refresh:
                return self._refresh_locked()
            if self._email and self._password:
                return self._sign_in_locked()
            raise AuthError("Not signed in to Supabase")

    # ---- Read-only data -------------------------------------------------
    def fetch_habits(self, page_size: int = 500) -> list[dict[str, Any]]:
        return self.fetch_all(
            "habits", page_size=page_size, order="updated_at.asc,habit_uuid.asc"
        )

    def fetch_entries(self, page_size: int = 500) -> list[dict[str, Any]]:
        return self.fetch_all(
            "entries",
            page_size=page_size,
            order="updated_at.asc,habit_uuid.asc,entry_date.asc",
        )

    def fetch_all(
        self,
        table: str,
        *,
        page_size: int = 500,
        order: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        if table not in ("habits", "entries"):
            raise SupabaseError("Unsupported table")
        if not 1 <= page_size <= 1000:
            raise SupabaseError("page_size must be 1..1000")
        if order is None:
            order = (
                "updated_at.asc,habit_uuid.asc,entry_date.asc"
                if table == "entries"
                else "updated_at.asc,habit_uuid.asc"
            )
        all_rows: list[dict[str, Any]] = []
        offset = 0
        while True:
            page = self._get_table_page(table, offset, page_size, order)
            all_rows.extend(page)
            if len(page) < page_size:
                break
            offset += page_size
        return all_rows

    def _get_table_page(
        self, table: str, offset: int, limit: int, order: str
    ) -> list[dict[str, Any]]:
        params = {
            "select": "*",
            "order": order,
            "limit": str(limit),
            "offset": str(offset),
        }
        refreshed_once = False
        while True:
            with self._lock:
                session = self._ensure_session_locked()
                headers = self._data_headers(session.access_token)
            response = self._client.get(
                f"{self._base_url}/rest/v1/{table}",
                params=params,
                headers=headers,
            )
            if response.status_code == 401 and not refreshed_once:
                refreshed_once = True
                with self._lock:
                    self._ensure_session_locked(force_refresh=True)
                continue
            if not 200 <= response.status_code < 300:
                message = _safe_error_message(response)
                detail = f": {message}" if message else ""
                raise SupabaseError(
                    f"Supabase read failed for {table} ({response.status_code}){detail}"
                )
            try:
                data = response.json()
            except Exception as exc:
                raise SupabaseError(f"Supabase returned invalid JSON for {table}") from exc
            if not isinstance(data, list):
                raise SupabaseError(f"Supabase returned an unexpected payload for {table}")
            return [row for row in data if isinstance(row, dict)]

    # ---- Headers/helpers ------------------------------------------------
    def _auth_request_headers(self) -> dict[str, str]:
        return {
            "apikey": self._publishable_key,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _data_headers(self, access_token: str) -> dict[str, str]:
        return {
            "apikey": self._publishable_key,
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
        }

    @staticmethod
    def _json_dict(response: httpx.Response, action: str) -> dict[str, Any]:
        try:
            data = response.json()
        except Exception as exc:
            raise AuthError(f"Supabase returned invalid JSON during {action}") from exc
        if not isinstance(data, dict):
            raise AuthError(f"Supabase returned an unexpected response during {action}")
        return data
