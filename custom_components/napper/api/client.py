"""Async REST client for Napper API v6.89.0."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, tzinfo
from typing import Any
from urllib.parse import quote

import aiohttp

from ..const import (
    API_BASE_URL,
    API_CLIENT_VERSION,
    API_LANGUAGE,
    API_LOCALE,
    API_PLATFORM,
    API_SOURCE,
    API_TIMEOUT_SECONDS,
    ENDPOINT_AUTH_DEVICE_STATUS,
    ENDPOINT_AUTH_EMAIL_LOGIN,
    ENDPOINT_AUTH_REFRESH_TOKEN,
    ENDPOINT_AUTH_SEND_OTP,
    ENDPOINT_AUTH_SIGNOUT,
    ENDPOINT_BABIES,
    ENDPOINT_DAYS_WITH_LOGS,
    ENDPOINT_LOGS,
    ENDPOINT_LOGS_BETWEEN_DAYS,
    ENDPOINT_LOGS_BY_DAY,
    ENDPOINT_LOGS_SUMMARY,
    ENDPOINT_PREDICT_SCHEDULE,
    ENDPOINT_SCHEDULE_ALTERNATIVES,
    ENDPOINT_SLEEP_PATTERNS_V2,
    ENDPOINT_TODAY,
    ENDPOINT_USERS,
    TOKEN_REFRESH_BUFFER_SECONDS,
)
from .exceptions import (
    NapperApiError,
    NapperAuthError,
    NapperConnectionError,
    NapperRateLimitError,
)
from .models import (
    Baby,
    BabyStatus,
    LogEntry,
    LogsByDay,
    ScheduleAlternative,
    ScheduleItem,
    TokenSet,
    format_iso_datetime,
)

_LOGGER = logging.getLogger(__name__)
_RETRY_AFTER_RE = re.compile(r"(\d+)\s*seconds?", re.IGNORECASE)
_MAX_RATE_LIMIT_WAIT_SECONDS = 60.0
_MAX_ATTEMPTS = 4
_BACKOFF_DELAYS = (0.4, 0.9, 1.5)


async def parse_json_response(
    response: aiohttp.ClientResponse,
) -> dict[str, Any] | None:
    """Parse a Napper API response as JSON despite text/plain Content-Type."""
    text = await response.text()
    if not text or not text.strip():
        return None
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, ValueError) as err:
        raise NapperApiError(
            f"Invalid JSON payload ({len(text)} bytes)",
            status=response.status,
        ) from err
    if isinstance(parsed, dict):
        return parsed
    return {"items": parsed} if isinstance(parsed, list) else None


def is_permanent_refresh_error(status: int, data: dict[str, Any] | None) -> bool:
    """Return True if a token refresh error means reauthentication is required."""
    if status in (401, 403):
        return True
    if status != 400:
        return False
    message = str((data or {}).get("message", "")).lower()
    return "refresh token" in message or "token-mismatch" in message


def extract_retry_after_seconds(
    response: aiohttp.ClientResponse,
    data: dict[str, Any] | None,
) -> float | None:
    """Extract wait duration from HTTP 429 headers or Napper error message."""
    header_val = response.headers.get("Retry-After")
    if header_val:
        try:
            return float(header_val)
        except ValueError:
            pass
    if isinstance(data, dict):
        retry_ms = data.get("retryAfterMs")
        if isinstance(retry_ms, (int, float)) and retry_ms > 0:
            return float(retry_ms) / 1000.0
        msg = str(data.get("message", ""))
        match = _RETRY_AFTER_RE.search(msg)
        if match:
            return float(match.group(1))
    return None


class NapperClient:
    """Async client for Napper's private REST API."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        device_id: str,
        tokens: TokenSet | None = None,
        on_tokens_updated: Callable[[TokenSet], Awaitable[None]] | None = None,
        base_url: str = API_BASE_URL,
        timeout_seconds: int = API_TIMEOUT_SECONDS,
        language: str = API_LANGUAGE,
        locale: str = API_LOCALE,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._session = session
        self._device_id = device_id
        self._tokens = tokens
        self._on_tokens_updated = on_tokens_updated
        self._base_url = base_url.rstrip("/")
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._language = language
        self._locale = locale
        self._sleep = sleep_fn
        self._refresh_lock = asyncio.Lock()

    @property
    def tokens(self) -> TokenSet | None:
        """Current token set."""
        return self._tokens

    @property
    def device_id(self) -> str:
        """Stable device UUID used in Napper headers."""
        return self._device_id

    def _build_headers(self, *, authenticated: bool = True) -> dict[str, str]:
        now_iso = format_iso_datetime(datetime.now().astimezone())
        headers = {
            "Content-Type": "application/json",
            "source": API_SOURCE,
            "version": API_CLIENT_VERSION,
            "native-version": API_CLIENT_VERSION,
            "device": self._device_id,
            "platform": API_PLATFORM,
            "language": self._language,
            "locale": self._locale,
            "local-timestamp": now_iso,
        }
        if authenticated:
            if not self._tokens or not self._tokens.id_token:
                raise NapperAuthError("Missing authentication token")
            headers["Authorization"] = f"Bearer {self._tokens.id_token}"
        return headers

    def _token_needs_refresh(self) -> bool:
        if self._tokens is None:
            return True
        now_ts = datetime.now().timestamp()
        return (self._tokens.expires_at - now_ts) < TOKEN_REFRESH_BUFFER_SECONDS

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    async def send_otp(self, email: str) -> None:
        """Send an email one-time login code."""
        await self._request(
            "POST",
            ENDPOINT_AUTH_SEND_OTP,
            json_body={
                "email": email,
                "useDeviceId": False,
                "source": API_SOURCE,
                "language": self._language,
            },
            authenticated=False,
        )

    async def email_login(self, email: str, otp: str) -> TokenSet:
        """Exchange email + OTP for a TokenSet."""
        data = await self._request(
            "POST",
            ENDPOINT_AUTH_EMAIL_LOGIN,
            json_body={
                "email": email,
                "otp": otp,
                "useDeviceId": False,
            },
            authenticated=False,
        )
        if not data or not isinstance(data.get("item"), dict):
            raise NapperAuthError("Unexpected response from email login")
        tokens = TokenSet.from_api_item(data["item"])
        if not tokens.id_token or not tokens.refresh_token:
            raise NapperAuthError("Incomplete tokens returned from email login")
        self._tokens = tokens
        if self._on_tokens_updated is not None:
            await self._on_tokens_updated(tokens)
        return tokens

    async def refresh_tokens(self, *, force: bool = False) -> TokenSet:
        """Refresh the ID/refresh token pair safely under an asyncio.Lock."""
        if not force and not self._token_needs_refresh():
            if self._tokens is None:
                raise NapperAuthError("No authentication tokens available")
            return self._tokens

        token_before = self._tokens.id_token if self._tokens else None

        async with self._refresh_lock:
            if self._tokens is None or not self._tokens.refresh_token:
                raise NapperAuthError("No refresh token available")
            if force and self._tokens.id_token != token_before:
                return self._tokens
            if not force and not self._token_needs_refresh():
                return self._tokens

            url = f"{self._base_url}{ENDPOINT_AUTH_REFRESH_TOKEN}"
            headers = self._build_headers(authenticated=False)
            payload = {
                "idToken": self._tokens.id_token,
                "refreshToken": self._tokens.refresh_token,
            }
            try:
                async with self._session.post(
                    url,
                    json=payload,
                    headers=headers,
                    timeout=self._timeout,
                ) as response:
                    data = await parse_json_response(response)
                    if response.status != 200:
                        if is_permanent_refresh_error(response.status, data):
                            raise NapperAuthError("Refresh token is invalid or expired")
                        raise NapperApiError(
                            f"Token refresh failed with HTTP {response.status}",
                            status=response.status,
                        )
            except (TimeoutError, aiohttp.ClientError) as err:
                raise NapperConnectionError(f"Token refresh failed: {err}") from err

            if not data or not isinstance(data.get("item"), dict):
                raise NapperApiError("Empty token refresh response")

            new_tokens = TokenSet.from_api_item(
                data["item"],
                fallback_refresh_token=self._tokens.refresh_token,
                fallback_user_id=self._tokens.user_id,
            )
            if not new_tokens.id_token:
                raise NapperApiError("No idToken in refresh response")

            # Persist rotated token pair before exposing it so it is never lost
            if self._on_tokens_updated is not None:
                await self._on_tokens_updated(new_tokens)
            self._tokens = new_tokens
            _LOGGER.debug("Refreshed Napper authentication token")
            return new_tokens

    async def sign_out(self) -> None:
        """Sign out the current session (best effort)."""
        if not self._tokens or not self._tokens.refresh_token:
            return
        await self._request(
            "POST",
            ENDPOINT_AUTH_SIGNOUT,
            json_body={"refreshToken": self._tokens.refresh_token},
            authenticated=True,
        )

    async def get_device_status(self) -> str:
        """Check whether the current device session is still active."""
        data = await self._request("GET", ENDPOINT_AUTH_DEVICE_STATUS)
        item = (data or {}).get("item")
        return str(item.get("status", "")) if isinstance(item, dict) else ""

    # ------------------------------------------------------------------
    # Low-level HTTP transport with 401 refresh & 429/transient retry
    # ------------------------------------------------------------------

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        authenticated: bool = True,
    ) -> dict[str, Any] | None:
        if authenticated and self._token_needs_refresh():
            await self.refresh_tokens()

        url = f"{self._base_url}{path}"
        refreshed_on_401 = False

        for attempt in range(1, _MAX_ATTEMPTS + 1):
            headers = self._build_headers(authenticated=authenticated)
            try:
                async with self._session.request(
                    method,
                    url,
                    json=json_body,
                    headers=headers,
                    timeout=self._timeout,
                ) as response:
                    status = response.status
                    if status == 401 and authenticated and not refreshed_on_401:
                        refreshed_on_401 = True
                        await self.refresh_tokens(force=True)
                        continue

                    data = await parse_json_response(response)

                    if status == 429:
                        wait = extract_retry_after_seconds(response, data) or 2.0
                        if (
                            wait > _MAX_RATE_LIMIT_WAIT_SECONDS
                            or attempt == _MAX_ATTEMPTS
                        ):
                            raise NapperRateLimitError(
                                f"Rate limited on {method} {path}",
                                retry_after_seconds=wait,
                            )
                        _LOGGER.debug("Rate limited (429), retrying in %.1fs", wait)
                        await self._sleep(wait)
                        continue

                    if status in (401, 403):
                        if not authenticated:
                            raise NapperAuthError(
                                f"Authentication failed with HTTP {status}"
                            )
                        raise NapperAuthError(
                            f"Unauthorized ({status}) for {method} {path}"
                        )

                    if status >= 500 and attempt < _MAX_ATTEMPTS:
                        await self._sleep(_BACKOFF_DELAYS[attempt - 1])
                        continue

                    if status >= 400:
                        msg = (
                            str(data.get("message", ""))
                            if isinstance(data, dict)
                            else ""
                        )
                        raise NapperApiError(
                            f"HTTP {status} on {method} {path}"
                            + (f": {msg}" if msg else ""),
                            status=status,
                        )

                    return data
            except (TimeoutError, aiohttp.ClientError) as err:
                if attempt < _MAX_ATTEMPTS:
                    await self._sleep(_BACKOFF_DELAYS[attempt - 1])
                    continue
                raise NapperConnectionError(
                    f"Connection error on {method} {path}: {err}"
                ) from err

        raise NapperConnectionError(f"Exhausted retries on {method} {path}")

    # ------------------------------------------------------------------
    # Babies & User
    # ------------------------------------------------------------------

    async def get_user(self) -> dict[str, Any]:
        """Fetch current account profile."""
        data = await self._request("GET", ENDPOINT_USERS)
        item = (data or {}).get("item")
        return item if isinstance(item, dict) else {}

    async def get_babies(self) -> list[Baby]:
        """Fetch all baby profiles accessible to this account."""
        data = await self._request("GET", ENDPOINT_BABIES)
        items = (data or {}).get("items")
        if not isinstance(items, list):
            return []
        return [
            Baby.from_dict(item)
            for item in items
            if isinstance(item, dict) and item.get("type", "BABY") == "BABY"
        ]

    # ------------------------------------------------------------------
    # Logs & Daily State
    # ------------------------------------------------------------------

    async def get_logs_by_day(
        self,
        baby_id: str,
        day: str,
        *,
        default_tz: tzinfo | None = None,
    ) -> LogsByDay:
        """Fetch logs for `day` plus previous-day overnight context."""
        baby_enc = quote(baby_id, safe="")
        data = await self._request("GET", f"{ENDPOINT_LOGS_BY_DAY}/{baby_enc}/{day}")
        item = (data or {}).get("item")
        if not isinstance(item, dict):
            return LogsByDay()
        return LogsByDay.from_item(item, default_tz=default_tz)

    async def get_today(
        self,
        baby_id: str,
        now: datetime,
        *,
        default_tz: tzinfo | None = None,
    ) -> tuple[list[LogEntry], list[ScheduleItem]]:
        """Fetch /today/{babyId}/{iso} returning logs and schedule items."""
        baby_enc = quote(baby_id, safe="")
        iso_enc = quote(format_iso_datetime(now), safe="")
        data = await self._request("GET", f"{ENDPOINT_TODAY}/{baby_enc}/{iso_enc}")
        item = (data or {}).get("item") or {}
        tz = default_tz or now.tzinfo
        logs = [
            LogEntry.from_dict(entry, default_tz=tz)
            for entry in item.get("logs", [])
            if isinstance(entry, dict)
        ]
        schedule = [
            ScheduleItem.from_dict(si, default_tz=tz)
            for si in item.get("scheduleItems", [])
            if isinstance(si, dict)
        ]
        return logs, schedule

    async def get_logs_between_days(
        self,
        baby_id: str,
        start_day: str,
        end_day: str,
        *,
        default_tz: tzinfo | None = None,
    ) -> list[LogEntry]:
        """Fetch all logs in an inclusive YYYY-MM-DD date range."""
        baby_enc = quote(baby_id, safe="")
        data = await self._request(
            "GET",
            f"{ENDPOINT_LOGS_BETWEEN_DAYS}/{baby_enc}/{start_day}/{end_day}",
        )
        items = (data or {}).get("items")
        if not isinstance(items, list):
            return []
        return [
            LogEntry.from_dict(entry, default_tz=default_tz)
            for entry in items
            if isinstance(entry, dict)
        ]

    async def get_days_with_logs(
        self,
        baby_id: str,
        start_day: str,
        end_day: str,
    ) -> list[str]:
        """Fetch YYYY-MM-DD dates with logs in range."""
        baby_enc = quote(baby_id, safe="")
        data = await self._request(
            "GET",
            f"{ENDPOINT_DAYS_WITH_LOGS}/{baby_enc}?from={start_day}&to={end_day}",
        )
        items = (data or {}).get("items")
        return [str(d) for d in items] if isinstance(items, list) else []

    async def get_logs_summary(self, baby_id: str) -> dict[str, Any]:
        """Fetch cumulative log summary counters."""
        baby_enc = quote(baby_id, safe="")
        data = await self._request("GET", f"{ENDPOINT_LOGS_SUMMARY}/{baby_enc}")
        item = (data or {}).get("item")
        return item if isinstance(item, dict) else {}

    async def put_log(
        self,
        baby_id: str,
        log: LogEntry,
        *,
        default_tz: tzinfo | None = None,
    ) -> list[LogEntry]:
        """Create or update a log entry via PUT /logs/{babyId}."""
        baby_enc = quote(baby_id, safe="")
        payload = log.to_wire_payload()
        data = await self._request(
            "PUT",
            f"{ENDPOINT_LOGS}/{baby_enc}",
            json_body=payload,
        )
        item = (data or {}).get("item") or {}
        raw_logs = item.get("logs") if isinstance(item, dict) else None
        if not isinstance(raw_logs, list):
            return []
        tz = default_tz or (log.start.tzinfo if log.start else None)
        return [
            LogEntry.from_dict(entry, default_tz=tz)
            for entry in raw_logs
            if isinstance(entry, dict)
        ]

    async def delete_log(
        self,
        baby_id: str,
        log_id: str,
        *,
        cascade_night_wakings: bool = False,
    ) -> None:
        """Delete a log entry by ID."""
        baby_enc = quote(baby_id, safe="")
        log_enc = quote(log_id, safe="")
        query = "?cascadeNightWakings=true" if cascade_night_wakings else ""
        await self._request("DELETE", f"{ENDPOINT_LOGS}/{baby_enc}/{log_enc}{query}")

    # ------------------------------------------------------------------
    # Schedule, Patterns & Stats
    # ------------------------------------------------------------------

    async def get_predicted_schedule(
        self,
        baby_id: str,
        now: datetime,
        *,
        default_tz: tzinfo | None = None,
    ) -> list[ScheduleItem]:
        """Fetch predicted schedule including previousWakeWindow."""
        baby_enc = quote(baby_id, safe="")
        iso_enc = quote(format_iso_datetime(now), safe="")
        data = await self._request(
            "GET",
            f"{ENDPOINT_PREDICT_SCHEDULE}/{baby_enc}/{iso_enc}",
        )
        item = (data or {}).get("item") or {}
        tz = default_tz or now.tzinfo
        return [
            ScheduleItem.from_dict(si, default_tz=tz)
            for si in item.get("scheduleItems", [])
            if isinstance(si, dict)
        ]

    async def get_schedule_alternatives(
        self,
        baby_id: str,
        day: str,
        *,
        default_tz: tzinfo | None = None,
    ) -> list[ScheduleAlternative]:
        """Fetch available daily schedule alternatives."""
        baby_enc = quote(baby_id, safe="")
        data = await self._request(
            "GET",
            f"{ENDPOINT_SCHEDULE_ALTERNATIVES}/{baby_enc}/{day}",
        )
        items = (data or {}).get("items")
        if not isinstance(items, list):
            return []
        return [
            ScheduleAlternative.from_dict(alt, default_tz=default_tz)
            for alt in items
            if isinstance(alt, dict)
        ]

    async def pick_schedule_alternative(
        self,
        baby_id: str,
        day: str,
        alternative_type: str,
    ) -> dict[str, Any]:
        """Select a daily schedule alternative."""
        baby_enc = quote(baby_id, safe="")
        data = await self._request(
            "POST",
            f"{ENDPOINT_SCHEDULE_ALTERNATIVES}/{baby_enc}/{day}",
            json_body={"type": alternative_type},
        )
        item = (data or {}).get("item")
        return item if isinstance(item, dict) else {}

    async def get_sleep_patterns(
        self,
        baby_id: str,
        *,
        is_premium: bool = True,
    ) -> dict[str, Any]:
        """Fetch sleep patterns and averages."""
        baby_enc = quote(baby_id, safe="")
        prem = "true" if is_premium else "false"
        data = await self._request(
            "GET",
            f"{ENDPOINT_SLEEP_PATTERNS_V2}/{baby_enc}/{prem}",
        )
        item = (data or {}).get("item")
        return item if isinstance(item, dict) else {}

    async def get_sleep_stats(self, baby_id: str, day: str) -> list[dict[str, Any]]:
        """Fetch 16-day sleep completion stats."""
        baby_enc = quote(baby_id, safe="")
        data = await self._request(
            "GET",
            f"{ENDPOINT_BABIES}/{baby_enc}/sleep-stats/{day}",
        )
        item = (data or {}).get("item") or {}
        days = item.get("days")
        return days if isinstance(days, list) else []

    async def get_nap_transitions(self, baby_id: str) -> list[dict[str, Any]]:
        """Fetch nap transition windows."""
        baby_enc = quote(baby_id, safe="")
        data = await self._request(
            "GET",
            f"{ENDPOINT_BABIES}/{baby_enc}/nap-transitions",
        )
        item = (data or {}).get("item") or {}
        transitions = item.get("transitions")
        return transitions if isinstance(transitions, list) else []

    # ------------------------------------------------------------------
    # Ongoing Statuses, Growth, Routines & Sleep Cues
    # ------------------------------------------------------------------

    async def get_statuses(
        self,
        baby_id: str,
        *,
        default_tz: tzinfo | None = None,
    ) -> list[BabyStatus]:
        """Fetch active ongoing baby statuses."""
        baby_enc = quote(baby_id, safe="")
        data = await self._request("GET", f"{ENDPOINT_BABIES}/{baby_enc}/statuses")
        item = (data or {}).get("item") or {}
        raw = item.get("statuses")
        if not isinstance(raw, list):
            return []
        return [
            BabyStatus.from_dict(st, default_tz=default_tz)
            for st in raw
            if isinstance(st, dict)
        ]

    async def put_status(
        self,
        baby_id: str,
        *,
        status_id: str,
        category: str,
        start: datetime,
        end: datetime | None = None,
    ) -> None:
        """Create or update an ongoing baby status."""
        baby_enc = quote(baby_id, safe="")
        payload: dict[str, Any] = {
            "id": status_id,
            "category": category,
            "start": format_iso_datetime(start),
        }
        if end is not None:
            payload["end"] = format_iso_datetime(end)
        await self._request(
            "PUT",
            f"{ENDPOINT_BABIES}/{baby_enc}/statuses",
            json_body=payload,
        )

    async def delete_status(
        self,
        baby_id: str,
        category: str,
        status_id: str,
    ) -> None:
        """Remove an ongoing baby status."""
        baby_enc = quote(baby_id, safe="")
        cat_enc = quote(category, safe="")
        id_enc = quote(status_id, safe="")
        await self._request(
            "DELETE",
            f"{ENDPOINT_BABIES}/{baby_enc}/statuses/{cat_enc}/{id_enc}",
        )

    async def get_measurements(self, baby_id: str) -> list[dict[str, Any]]:
        """Fetch growth measurements."""
        baby_enc = quote(baby_id, safe="")
        data = await self._request("GET", f"{ENDPOINT_BABIES}/{baby_enc}/measurement")
        item = (data or {}).get("item") or {}
        items = item.get("measurements")
        return items if isinstance(items, list) else []

    async def put_measurement(
        self,
        baby_id: str,
        payload: dict[str, Any],
    ) -> None:
        """Create or update a growth measurement."""
        baby_enc = quote(baby_id, safe="")
        await self._request(
            "PUT",
            f"{ENDPOINT_BABIES}/{baby_enc}/measurement",
            json_body=payload,
        )

    async def delete_measurement(
        self,
        baby_id: str,
        date_of_measurement: str,
    ) -> None:
        """Delete a growth measurement by YYYY-MM-DD date."""
        baby_enc = quote(baby_id, safe="")
        date_enc = quote(date_of_measurement, safe="")
        await self._request(
            "DELETE",
            f"{ENDPOINT_BABIES}/{baby_enc}/measurement/{date_enc}",
        )

    async def get_sleep_cues(self, baby_id: str) -> list[str]:
        """Fetch active sleep cues for a baby."""
        baby_enc = quote(baby_id, safe="")
        data = await self._request("GET", f"{ENDPOINT_BABIES}/{baby_enc}/sleep-cues")
        item = (data or {}).get("item") or {}
        cues = item.get("sleepCues")
        if isinstance(cues, dict):
            cues = cues.get("items")
        return [str(c) for c in cues] if isinstance(cues, list) else []

    async def put_sleep_cues(self, baby_id: str, items: list[str]) -> None:
        """Save sleep cues for a baby."""
        baby_enc = quote(baby_id, safe="")
        await self._request(
            "PUT",
            f"{ENDPOINT_BABIES}/{baby_enc}/sleep-cues",
            json_body={"items": items},
        )

    async def get_routines(self, baby_id: str) -> list[dict[str, Any]]:
        """Fetch configured routines (e.g. BEDTIME)."""
        baby_enc = quote(baby_id, safe="")
        data = await self._request("GET", f"{ENDPOINT_BABIES}/{baby_enc}/routines")
        item = (data or {}).get("item") or {}
        routines = item.get("routines")
        return routines if isinstance(routines, list) else []

    async def get_routine_logs(self, baby_id: str, day: str) -> list[dict[str, Any]]:
        """Fetch routine logs for a YYYY-MM-DD day."""
        baby_enc = quote(baby_id, safe="")
        data = await self._request(
            "GET",
            f"{ENDPOINT_BABIES}/{baby_enc}/routine-logs/{day}",
        )
        item = (data or {}).get("item") or {}
        logs = item.get("routineLogs")
        return logs if isinstance(logs, list) else []

    async def put_routine_log(
        self,
        baby_id: str,
        routine_type: str,
        day: str,
        items: list[dict[str, Any]],
    ) -> None:
        """Save routine log items for a day."""
        baby_enc = quote(baby_id, safe="")
        type_enc = quote(routine_type, safe="")
        await self._request(
            "PUT",
            f"{ENDPOINT_BABIES}/{baby_enc}/routine-logs/{type_enc}/{day}",
            json_body={"items": items},
        )
