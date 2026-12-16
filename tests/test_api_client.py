"""Unit tests for NapperClient HTTP transport, token refresh, and 429 backoff."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest

from custom_components.napper.api import (
    LogEntry,
    NapperApiError,
    NapperAuthError,
    NapperClient,
    NapperRateLimitError,
    TokenSet,
)


class _FakeResponse:
    def __init__(
        self,
        status: int,
        body: Any = None,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self._text = (
            body
            if isinstance(body, str)
            else ("" if body is None else json.dumps(body))
        )
        self.headers = headers or {"Content-Type": "text/plain; charset=utf-8"}

    async def text(self) -> str:
        return self._text

    async def __aenter__(self) -> _FakeResponse:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None


class _FakeSession:
    def __init__(self, responses: list[_FakeResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str, dict[str, Any] | None, dict[str, str]]] = []

    def request(
        self,
        method: str,
        url: str,
        *,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: Any = None,
    ) -> _FakeResponse:
        self.calls.append((method, url, json, dict(headers or {})))
        return self._responses.pop(0)

    def post(
        self,
        url: str,
        *,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: Any = None,
    ) -> _FakeResponse:
        return self.request("POST", url, json=json, headers=headers, timeout=timeout)


def _fresh_tokens() -> TokenSet:
    return TokenSet(
        id_token="tok-1",
        refresh_token="ref-1",
        expires_at=int((datetime.now(UTC) + timedelta(days=20)).timestamp()),
        user_id="usr-1",
    )


async def test_client_parses_text_plain_json_and_sends_v689_headers() -> None:
    session = _FakeSession(
        [
            _FakeResponse(
                200,
                {
                    "items": [
                        {"id": "b1", "name": "Leo", "type": "BABY", "isOwner": True},
                        {"id": "a1", "name": "Parent", "type": "ADULT"},
                    ]
                },
            )
        ]
    )
    client = NapperClient(session, device_id="dev-uuid", tokens=_fresh_tokens())
    babies = await client.get_babies()
    assert len(babies) == 1
    assert babies[0].id == "b1"
    assert babies[0].is_owner is True

    method, url, _, headers = session.calls[0]
    assert method == "GET"
    assert url.endswith("/babies")
    assert headers["version"] == "6.89.0"
    assert headers["device"] == "dev-uuid"
    assert headers["Authorization"] == "Bearer tok-1"


async def test_client_refreshes_on_401_and_persists_before_retrying() -> None:
    persisted: list[TokenSet] = []

    async def on_update(tokens: TokenSet) -> None:
        persisted.append(tokens)

    new_exp = int((datetime.now(UTC) + timedelta(days=30)).timestamp())
    session = _FakeSession(
        [
            _FakeResponse(401, {"message": "expired"}),
            _FakeResponse(
                200,
                {
                    "item": {
                        "idToken": {"token": "tok-2", "payload": {"exp": new_exp}},
                        "refreshToken": {"token": "ref-2"},
                    }
                },
            ),
            _FakeResponse(200, {"item": {"status": "active"}}),
        ]
    )
    client = NapperClient(
        session,
        device_id="dev-uuid",
        tokens=_fresh_tokens(),
        on_tokens_updated=on_update,
    )
    status = await client.get_device_status()
    assert status == "active"
    assert len(persisted) == 1
    assert persisted[0].id_token == "tok-2"
    assert persisted[0].refresh_token == "ref-2"


async def test_client_permanent_refresh_failure_raises_auth_error() -> None:
    expired_tokens = TokenSet(
        id_token="tok-old",
        refresh_token="ref-old",
        expires_at=int((datetime.now(UTC) - timedelta(days=1)).timestamp()),
    )
    session = _FakeSession(
        [_FakeResponse(400, {"message": "Invalid refresh token / token-mismatch"})]
    )
    client = NapperClient(session, device_id="dev-uuid", tokens=expired_tokens)
    with pytest.raises(NapperAuthError):
        await client.get_babies()


async def test_client_429_rate_limit_retries_and_respects_cap() -> None:
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    session = _FakeSession(
        [
            _FakeResponse(429, {"message": "Too many requests - 3 seconds"}),
            _FakeResponse(200, {"item": {"logs": []}}),
        ]
    )
    client = NapperClient(
        session,
        device_id="dev-uuid",
        tokens=_fresh_tokens(),
        sleep_fn=fake_sleep,
    )
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    await client.put_log(
        "b1",
        LogEntry(id="LOG_1_SOLIDS", category="SOLIDS", start=now, end=now),
    )
    assert sleeps == [3.0]

    # Wait > 60s raises immediately without sleeping
    session2 = _FakeSession(
        [_FakeResponse(429, {"message": "Too many requests - 120 seconds"})]
    )
    client2 = NapperClient(
        session2,
        device_id="dev-uuid",
        tokens=_fresh_tokens(),
        sleep_fn=AsyncMock(),
    )
    with pytest.raises(NapperRateLimitError) as exc_info:
        await client2.get_babies()
    assert exc_info.value.retry_after_seconds == 120.0


async def test_client_delete_log_cascade_and_invalid_json() -> None:
    session = _FakeSession(
        [
            _FakeResponse(200, ""),
            _FakeResponse(200, "not-json-at-all"),
        ]
    )
    client = NapperClient(session, device_id="dev-uuid", tokens=_fresh_tokens())
    await client.delete_log("b1", "LOG_1_BED_TIME", cascade_night_wakings=True)
    assert session.calls[0][1].endswith(
        "/logs/b1/LOG_1_BED_TIME?cascadeNightWakings=true"
    )

    with pytest.raises(NapperApiError):
        await client.get_babies()
