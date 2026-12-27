"""Tests for the read-only Supabase auth and pagination client."""

from __future__ import annotations

import json

import httpx
import pytest

from loop_mcp.supabase import AuthError, AuthSession, SupabaseClient, SupabaseError

URL = "https://example.supabase.co"
PUBLISHABLE_KEY = "sb_publishable_test_key"


def make_client(handler, **kwargs) -> SupabaseClient:
    return SupabaseClient(
        URL,
        PUBLISHABLE_KEY,
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def test_sign_in_and_repr_hides_tokens():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.method == "POST"
        assert request.url.path == "/auth/v1/token"
        assert request.url.params["grant_type"] == "password"
        assert request.headers["apikey"] == PUBLISHABLE_KEY
        assert json.loads(request.content) == {
            "email": "user@example.com",
            "password": "pw-secret",
        }
        return httpx.Response(
            200,
            json={
                "access_token": "access-token-123",
                "refresh_token": "refresh-token-456",
                "expires_in": 3600,
                "user": {"id": "user-1", "email": "user@example.com"},
            },
        )

    with make_client(handler, email="user@example.com", password="pw-secret") as client:
        session = client.sign_in()
        assert session.email == "user@example.com"
        assert session.user_id == "user-1"
        assert session.access_token == "access-token-123"
        assert session.refresh_token == "refresh-token-456"
        rendered = repr(session)
        assert "access-token-123" not in rendered
        assert "refresh-token-456" not in rendered
        assert "pw-secret" not in repr(client._session)
    assert len(requests) == 1


def test_sign_in_failure_does_not_echo_credentials():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400, json={"error_description": "Invalid login credentials"}
        )

    with make_client(handler, email="user@example.com", password="pw-secret") as client:
        with pytest.raises(AuthError) as exc_info:
            client.sign_in()
    message = str(exc_info.value)
    assert "Invalid login credentials" in message
    assert "pw-secret" not in message
    assert PUBLISHABLE_KEY not in message


def test_fetch_habits_and_entries_use_all_pages_with_stable_order():
    habit_rows = [
        {"habit_uuid": f"h{i}", "name": f"Habit {i}", "updated_at": f"2026-01-0{i + 1}"}
        for i in range(5)
    ]
    entry_rows = [
        {"habit_uuid": "h1", "entry_date": f"2026-01-0{i + 1}", "value": i}
        for i in range(3)
    ]
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.method == "GET"
        assert request.headers["apikey"] == PUBLISHABLE_KEY
        assert request.headers["authorization"] == "Bearer access-1"
        params = request.url.params
        assert params["select"] == "*"
        limit = int(params["limit"])
        offset = int(params["offset"])
        if request.url.path == "/rest/v1/habits":
            assert params["order"] == "updated_at.asc,habit_uuid.asc"
            rows = habit_rows[offset : offset + limit]
        elif request.url.path == "/rest/v1/entries":
            assert params["order"] == "updated_at.asc,habit_uuid.asc,entry_date.asc"
            rows = entry_rows[offset : offset + limit]
        else:
            raise AssertionError(f"unexpected path {request.url.path}")
        return httpx.Response(200, json=rows)

    with make_client(handler, clock=lambda: 0.0) as client:
        client.set_session("access-1", expires_at=1000)
        assert client.fetch_habits(page_size=2) == habit_rows
        assert client.fetch_entries(page_size=2) == entry_rows

    habits_requests = [r for r in requests if r.url.path.endswith("/habits")]
    entries_requests = [r for r in requests if r.url.path.endswith("/entries")]
    assert [r.url.params["offset"] for r in habits_requests] == ["0", "2", "4"]
    assert [r.url.params["offset"] for r in entries_requests] == ["0", "2"]
    assert all(r.method in ("GET",) for r in requests)


def test_expired_session_refreshes_before_reading():
    clock = [100.0]
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path, dict(request.url.params)))
        if request.url.path == "/auth/v1/token":
            assert request.url.params["grant_type"] == "refresh_token"
            assert json.loads(request.content) == {"refresh_token": "refresh-1"}
            assert request.headers["apikey"] == PUBLISHABLE_KEY
            return httpx.Response(
                200,
                json={
                    "access_token": "access-2",
                    "refresh_token": "refresh-2",
                    "expires_in": 3600,
                    "user": {"id": "user-1", "email": "user@example.com"},
                },
            )
        assert request.url.path == "/rest/v1/habits"
        assert request.headers["authorization"] == "Bearer access-2"
        return httpx.Response(200, json=[{"habit_uuid": "h1"}])

    with make_client(handler, clock=lambda: clock[0]) as client:
        client.set_session(
            "expired-access",
            refresh_token="refresh-1",
            expires_at=50.0,
            email="user@example.com",
        )
        assert client.fetch_habits(page_size=10) == [{"habit_uuid": "h1"}]
        assert client._session.access_token == "access-2"
        assert client._session.refresh_token == "refresh-2"
    assert [c[0] for c in calls] == ["POST", "GET"]


def test_401_on_data_read_forces_refresh_and_retries_once():
    data_attempts = []
    token_calls = 0
    clock = [0.0]

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal token_calls
        if request.url.path == "/auth/v1/token":
            token_calls += 1
            assert request.url.params["grant_type"] == "refresh_token"
            return httpx.Response(
                200,
                json={
                    "access_token": "fresh-access",
                    "refresh_token": "fresh-refresh",
                    "expires_in": 3600,
                    "user": {"id": "user-1", "email": "user@example.com"},
                },
            )
        data_attempts.append(request.headers["authorization"])
        if len(data_attempts) == 1:
            return httpx.Response(401, json={"message": "JWT expired"})
        return httpx.Response(200, json=[{"habit_uuid": "h1"}])

    with make_client(handler, clock=lambda: clock[0]) as client:
        client.set_session(
            "old-access",
            refresh_token="old-refresh",
            expires_at=9999.0,
            email="user@example.com",
        )
        assert client.fetch_habits(page_size=10) == [{"habit_uuid": "h1"}]
    assert data_attempts == ["Bearer old-access", "Bearer fresh-access"]
    assert token_calls == 1


def test_missing_tokens_but_configured_login_signs_in_on_demand():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/auth/v1/token":
            assert request.url.params["grant_type"] == "password"
            return httpx.Response(
                200,
                json={
                    "access_token": "new-access",
                    "refresh_token": "new-refresh",
                    "expires_in": 3600,
                    "user": {"id": "user-1", "email": "user@example.com"},
                },
            )
        assert request.headers["authorization"] == "Bearer new-access"
        return httpx.Response(200, json=[])
    with make_client(handler, email="user@example.com", password="pw") as client:
        assert client.fetch_entries(page_size=10) == []
    assert calls == ["/auth/v1/token", "/rest/v1/entries"]


def test_not_signed_in_and_token_refresh_failure():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error_description": "Invalid Refresh Token"})

    with make_client(handler) as client:
        with pytest.raises(AuthError, match="Not signed in"):
            client.fetch_habits()
        client.set_session(
            "expired-access", refresh_token="bad-refresh", expires_at=1.0
        )
        with pytest.raises(AuthError, match="Invalid Refresh Token"):
            client.fetch_habits()


def test_fetch_all_rejects_unknown_table_and_bad_page_size():
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("network should not be called")

    with make_client(handler) as client:
        with pytest.raises(SupabaseError, match="Unsupported table"):
            client.fetch_all("users")
        with pytest.raises(SupabaseError, match="page_size"):
            client.fetch_habits(page_size=0)
        with pytest.raises(SupabaseError, match="page_size"):
            client.fetch_entries(page_size=1001)


def test_fetch_all_reports_bad_data_response():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"not": "a list"})

    with make_client(handler, clock=lambda: 0.0) as client:
        client.set_session("access", expires_at=1000)
        with pytest.raises(SupabaseError, match="unexpected payload"):
            client.fetch_habits()
    with make_client(
        lambda request: httpx.Response(200, text="not json"), clock=lambda: 0.0
    ) as client:
        client.set_session("access", expires_at=1000)
        with pytest.raises(SupabaseError, match="invalid JSON"):
            client.fetch_habits()


def test_client_has_no_write_methods():
    forbidden = (
        "insert",
        "update",
        "upsert",
        "delete",
        "remove",
        "write",
        "upload",
        "create",
        "patch",
    )
    public_methods = [
        name for name in dir(SupabaseClient) if not name.startswith("_")
    ]
    for name in public_methods:
        lowered = name.lower()
        assert not any(word in lowered for word in forbidden), name
    assert set(public_methods) == {
        "close",
        "sign_in",
        "set_session",
        "fetch_habits",
        "fetch_entries",
        "fetch_all",
    }
    assert AuthSession(email="a", access_token="secret").access_token == "secret"
