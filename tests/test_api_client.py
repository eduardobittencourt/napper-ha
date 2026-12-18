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


async def test_client_auth_otp_login_signout_and_refresh_edges() -> None:
    new_exp = int((datetime.now(UTC) + timedelta(days=30)).timestamp())
    persisted: list[TokenSet] = []

    async def on_update(tokens: TokenSet) -> None:
        persisted.append(tokens)

    session = _FakeSession(
        [
            _FakeResponse(200, {"ok": True}),
            _FakeResponse(
                200,
                {
                    "item": {
                        "idToken": {
                            "token": "tok-login",
                            "payload": {"exp": new_exp, "sub": "usr-login"},
                        },
                        "refreshToken": {"token": "ref-login"},
                    }
                },
            ),
            _FakeResponse(200, {"ok": True}),
        ]
    )
    client = NapperClient(
        session,
        device_id="dev-uuid",
        on_tokens_updated=on_update,
    )
    assert client.device_id == "dev-uuid"
    assert client.tokens is None

    # sign_out with no tokens is a no-op
    await client.sign_out()
    assert len(session.calls) == 0

    await client.send_otp("parent@example.com")
    tokens = await client.email_login("parent@example.com", "123456")
    assert tokens.id_token == "tok-login"
    assert tokens.user_id == "usr-login"
    assert len(persisted) == 1

    # Non-forced refresh when fresh returns existing tokens without HTTP call
    same = await client.refresh_tokens()
    assert same.id_token == "tok-login"

    await client.sign_out()
    assert session.calls[-1][1].endswith("/auth/signout")


async def test_client_auth_error_branches() -> None:
    import aiohttp

    from custom_components.napper.api.client import (
        extract_retry_after_seconds,
        is_permanent_refresh_error,
    )
    from custom_components.napper.api.exceptions import NapperConnectionError

    assert is_permanent_refresh_error(401, None) is True
    assert is_permanent_refresh_error(403, None) is True
    assert is_permanent_refresh_error(500, None) is False
    assert is_permanent_refresh_error(400, {"message": "other error"}) is False

    # Retry-After header & retryAfterMs & invalid header
    resp_hdr = _FakeResponse(429, {}, headers={"Retry-After": "12"})
    assert extract_retry_after_seconds(resp_hdr, {}) == 12.0
    resp_bad_hdr = _FakeResponse(429, {}, headers={"Retry-After": "not-a-num"})
    assert extract_retry_after_seconds(resp_bad_hdr, {"retryAfterMs": 2500}) == 2.5
    assert extract_retry_after_seconds(resp_bad_hdr, {}) is None

    # Missing token on authenticated request raises NapperAuthError
    client_no_tok = NapperClient(_FakeSession([]), device_id="dev-1")
    with pytest.raises(NapperAuthError):
        await client_no_tok.refresh_tokens(force=True)

    # Incomplete email_login responses
    for bad_body in ({}, {"item": {"idToken": {"token": "only-id"}}}):
        c = NapperClient(_FakeSession([_FakeResponse(200, bad_body)]), device_id="d")
        with pytest.raises(NapperAuthError):
            await c.email_login("a@b.com", "000000")

    # Refresh failures: 500, empty body, or missing idToken -> NapperApiError
    for resp in (
        _FakeResponse(500, {"message": "oops"}),
        _FakeResponse(200, {}),
        _FakeResponse(200, {"item": {"refreshToken": {"token": "r"}}}),
    ):
        c = NapperClient(
            _FakeSession([resp]),
            device_id="d",
            tokens=_fresh_tokens(),
        )
        with pytest.raises(NapperApiError):
            await c.refresh_tokens(force=True)

    # Refresh network error -> NapperConnectionError
    class _FailingSession:
        def post(self, *args: Any, **kwargs: Any) -> Any:
            raise aiohttp.ClientError("boom")

        def request(self, *args: Any, **kwargs: Any) -> Any:
            raise aiohttp.ClientError("boom")

    c_net = NapperClient(
        _FailingSession(),
        device_id="d",
        tokens=_fresh_tokens(),
        sleep_fn=AsyncMock(),
    )
    with pytest.raises(NapperConnectionError):
        await c_net.refresh_tokens(force=True)
    with pytest.raises(NapperConnectionError):
        await c_net.get_babies()


async def test_client_http_retries_and_error_statuses() -> None:
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    # 500 then 200 succeeds
    session = _FakeSession(
        [
            _FakeResponse(500, {"message": "transient"}),
            _FakeResponse(200, {"item": {"email": "parent@example.com"}}),
        ]
    )
    client = NapperClient(
        session,
        device_id="d",
        tokens=_fresh_tokens(),
        sleep_fn=fake_sleep,
    )
    user = await client.get_user()
    assert user["email"] == "parent@example.com"
    assert len(sleeps) == 1

    # 403 on authenticated request raises NapperAuthError
    c_403 = NapperClient(
        _FakeSession([_FakeResponse(403, {"message": "forbidden"})]),
        device_id="d",
        tokens=_fresh_tokens(),
    )
    with pytest.raises(NapperAuthError):
        await c_403.get_user()

    # 401 on unauthenticated request raises NapperAuthError
    c_401 = NapperClient(
        _FakeSession([_FakeResponse(401, {"message": "bad otp"})]),
        device_id="d",
    )
    with pytest.raises(NapperAuthError):
        await c_401.send_otp("a@b.com")

    # 404 raises NapperApiError with status
    c_404 = NapperClient(
        _FakeSession([_FakeResponse(404, {"message": "not found"})]),
        device_id="d",
        tokens=_fresh_tokens(),
    )
    with pytest.raises(NapperApiError) as err_info:
        await c_404.get_user()
    assert err_info.value.status == 404

    # JSON list response wrapped in items
    c_list = NapperClient(
        _FakeSession([_FakeResponse(200, [{"id": "b1", "name": "Leo"}])]),
        device_id="d",
        tokens=_fresh_tokens(),
    )
    babies = await c_list.get_babies()
    assert len(babies) == 1

    # Non-list items returns empty list
    c_empty = NapperClient(
        _FakeSession([_FakeResponse(200, {"items": "bad"})]),
        device_id="d",
        tokens=_fresh_tokens(),
    )
    assert await c_empty.get_babies() == []


async def test_client_all_baby_endpoints() -> None:
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    session = _FakeSession(
        [
            # get_logs_by_day
            _FakeResponse(200, {"item": {"logs": [{"id": "l1", "category": "NAP"}]}}),
            _FakeResponse(200, {}),
            # get_today
            _FakeResponse(
                200,
                {
                    "item": {
                        "logs": [{"id": "l1", "category": "WOKE_UP"}],
                        "scheduleItems": [{"type": "NAP", "time": now.isoformat()}],
                    }
                },
            ),
            # get_logs_between_days (list + invalid)
            _FakeResponse(200, {"items": [{"id": "l2", "category": "BOTTLE"}]}),
            _FakeResponse(200, {}),
            # get_days_with_logs
            _FakeResponse(200, {"items": ["2026-12-15", "2026-12-16"]}),
            # get_logs_summary
            _FakeResponse(200, {"item": {"numOfLogs": 10}}),
            # put_log (empty response)
            _FakeResponse(200, {}),
            # get_predicted_schedule
            _FakeResponse(
                200,
                {
                    "item": {
                        "scheduleItems": [{"type": "BED_TIME", "time": now.isoformat()}]
                    }
                },
            ),
            # get_schedule_alternatives (list + empty)
            _FakeResponse(200, {"items": [{"type": "main", "items": []}]}),
            _FakeResponse(200, {}),
            # pick_schedule_alternative
            _FakeResponse(200, {"item": {"type": "main"}}),
            # get_sleep_patterns
            _FakeResponse(200, {"item": {"sleepStats": {"averageDaySleep": 120}}}),
            # get_sleep_stats
            _FakeResponse(200, {"item": {"days": [{"date": "2026-12-16"}]}}),
            # get_nap_transitions
            _FakeResponse(200, {"item": {"transitions": [{"newNapCount": 1}]}}),
            # get_statuses (list + empty)
            _FakeResponse(
                200,
                {"item": {"statuses": [{"id": "s1", "category": "TEETHING"}]}},
            ),
            _FakeResponse(200, {}),
            # put_status (with end) & delete_status
            _FakeResponse(200, {}),
            _FakeResponse(200, {}),
            # measurements
            _FakeResponse(200, {"item": {"measurements": [{"weight": 8.2}]}}),
            _FakeResponse(200, {}),
            _FakeResponse(200, {}),
            # sleep cues (dict + list) & put_sleep_cues
            _FakeResponse(200, {"item": {"sleepCues": {"items": ["YAWNING"]}}}),
            _FakeResponse(200, {"item": {"sleepCues": ["RUBBING_EYES"]}}),
            _FakeResponse(200, {}),
            # routines, routine logs, put routine log
            _FakeResponse(200, {"item": {"routines": [{"type": "BEDTIME"}]}}),
            _FakeResponse(200, {"item": {"routineLogs": [{"type": "BEDTIME"}]}}),
            _FakeResponse(200, {}),
        ]
    )
    client = NapperClient(session, device_id="dev-1", tokens=_fresh_tokens())

    lbd = await client.get_logs_by_day("b1", "2026-12-16")
    assert len(lbd.logs) == 1
    assert (await client.get_logs_by_day("b1", "2026-12-16")).logs == []

    logs, sched = await client.get_today("b1", now)
    assert len(logs) == 1
    assert len(sched) == 1

    assert (
        len(await client.get_logs_between_days("b1", "2026-12-10", "2026-12-16")) == 1
    )
    assert await client.get_logs_between_days("b1", "2026-12-10", "2026-12-16") == []
    assert await client.get_days_with_logs("b1", "2026-12-10", "2026-12-16") == [
        "2026-12-15",
        "2026-12-16",
    ]
    assert (await client.get_logs_summary("b1"))["numOfLogs"] == 10
    assert (
        await client.put_log(
            "b1", LogEntry(id="l1", category="SOLIDS", start=now, end=now)
        )
        == []
    )
    assert len(await client.get_predicted_schedule("b1", now)) == 1
    assert len(await client.get_schedule_alternatives("b1", "2026-12-16")) == 1
    assert await client.get_schedule_alternatives("b1", "2026-12-16") == []
    assert (await client.pick_schedule_alternative("b1", "2026-12-16", "main"))[
        "type"
    ] == "main"
    assert (await client.get_sleep_patterns("b1", is_premium=False))["sleepStats"][
        "averageDaySleep"
    ] == 120
    assert len(await client.get_sleep_stats("b1", "2026-12-16")) == 1
    assert len(await client.get_nap_transitions("b1")) == 1
    assert len(await client.get_statuses("b1")) == 1
    assert await client.get_statuses("b1") == []
    await client.put_status(
        "b1",
        status_id="s1",
        category="TEETHING",
        start=now,
        end=now + timedelta(hours=1),
    )
    await client.delete_status("b1", "TEETHING", "s1")
    assert len(await client.get_measurements("b1")) == 1
    await client.put_measurement(
        "b1", {"dateOfMeasurement": "2026-12-16", "weight": 8.5}
    )
    await client.delete_measurement("b1", "2026-12-16")
    assert await client.get_sleep_cues("b1") == ["YAWNING"]
    assert await client.get_sleep_cues("b1") == ["RUBBING_EYES"]
    await client.put_sleep_cues("b1", ["YAWNING"])
    assert len(await client.get_routines("b1")) == 1
    assert len(await client.get_routine_logs("b1", "2026-12-16")) == 1
    await client.put_routine_log("b1", "BEDTIME", "2026-12-16", [{"type": "BATH"}])
