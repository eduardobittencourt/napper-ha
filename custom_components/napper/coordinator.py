"""DataUpdateCoordinator for the Napper integration."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    Baby,
    NapperAuthError,
    NapperClient,
    NapperError,
    TokenSet,
)
from .const import (
    CONF_DEVICE_ID,
    CONF_ID_TOKEN,
    CONF_POLL_INTERVAL,
    CONF_REFRESH_TOKEN,
    CONF_TOKEN_EXPIRY,
    CONF_USER_ID,
    DEFAULT_POLL_INTERVAL_SECONDS,
    DOMAIN,
    SLOW_POLL_INTERVAL_SECONDS,
)
from .state import BabySnapshot, SlowBabyData, derive_baby_snapshot

_LOGGER = logging.getLogger(__name__)


class NapperDataUpdateCoordinator(DataUpdateCoordinator[dict[str, BabySnapshot]]):
    """Coordinator managing fast and slow polling for all babies in a Napper account."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        *,
        client: NapperClient | None = None,
    ) -> None:
        self.config_entry = entry
        poll_interval = int(
            entry.options.get(
                CONF_POLL_INTERVAL,
                entry.data.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL_SECONDS),
            )
        )

        if client is None:
            tokens = TokenSet(
                id_token=str(entry.data.get(CONF_ID_TOKEN, "")),
                refresh_token=str(entry.data.get(CONF_REFRESH_TOKEN, "")),
                expires_at=int(entry.data.get(CONF_TOKEN_EXPIRY, 0)),
                user_id=str(entry.data.get(CONF_USER_ID, "")),
            )
            client = NapperClient(
                async_get_clientsession(hass),
                device_id=str(entry.data.get(CONF_DEVICE_ID, "")),
                tokens=tokens,
                on_tokens_updated=self._async_persist_tokens,
            )

        self.client = client
        self._babies: dict[str, Baby] = {}
        self._slow_cache: dict[str, SlowBabyData] = {}
        self._last_slow_fetch: float = 0.0

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=poll_interval),
        )

    @property
    def user_id(self) -> str:
        """Authenticated Napper user ID."""
        if self.client.tokens and self.client.tokens.user_id:
            return self.client.tokens.user_id
        return str(self.config_entry.data.get(CONF_USER_ID, ""))

    def mark_slow_stale(self) -> None:
        """Force the next refresh to also reload slow-cadence endpoints."""
        self._last_slow_fetch = 0.0

    async def _async_persist_tokens(self, tokens: TokenSet) -> None:
        """Persist rotated tokens into the Home Assistant config entry."""
        new_data = {
            **self.config_entry.data,
            CONF_ID_TOKEN: tokens.id_token,
            CONF_REFRESH_TOKEN: tokens.refresh_token,
            CONF_TOKEN_EXPIRY: tokens.expires_at,
        }
        if tokens.user_id:
            new_data[CONF_USER_ID] = tokens.user_id
        self.hass.config_entries.async_update_entry(self.config_entry, data=new_data)

    async def _async_fetch_slow_for_baby(
        self,
        baby: Baby,
        today_str: str,
        tz: Any,
    ) -> SlowBabyData:
        """Fetch secondary baby endpoints without failing fast updates."""
        is_premium = bool(baby.premium_entitlement)

        async def _safe(coro: Any, default: Any) -> Any:
            try:
                return await coro
            except NapperAuthError:
                raise
            except NapperError as err:
                _LOGGER.debug("Optional slow Napper fetch failed: %s", err)
                return default

        (
            alternatives,
            patterns,
            stats,
            transitions,
            measurements,
            sleep_cues,
            routines,
            routine_logs,
            summary,
        ) = await asyncio.gather(
            _safe(
                self.client.get_schedule_alternatives(
                    baby.id, today_str, default_tz=tz
                ),
                [],
            ),
            _safe(
                self.client.get_sleep_patterns(baby.id, is_premium=is_premium),
                {},
            ),
            _safe(self.client.get_sleep_stats(baby.id, today_str), []),
            _safe(self.client.get_nap_transitions(baby.id), []),
            _safe(self.client.get_measurements(baby.id), []),
            _safe(self.client.get_sleep_cues(baby.id), []),
            _safe(self.client.get_routines(baby.id), []),
            _safe(self.client.get_routine_logs(baby.id, today_str), []),
            _safe(self.client.get_logs_summary(baby.id), {}),
        )
        return SlowBabyData(
            schedule_alternatives=alternatives,
            sleep_patterns=patterns,
            sleep_stats=stats,
            nap_transitions=transitions,
            measurements=measurements,
            sleep_cues=sleep_cues,
            routines=routines,
            routine_logs_today=routine_logs,
            logs_summary=summary,
        )

    async def _async_update_data(self) -> dict[str, BabySnapshot]:
        """Fetch fast data (and slow data when due) for every baby in the account."""
        now = dt_util.now()
        today_str = now.strftime("%Y-%m-%d")
        tz = now.tzinfo
        mono_now = time.monotonic()
        need_slow = (
            not self._babies
            or self._last_slow_fetch == 0.0
            or (mono_now - self._last_slow_fetch) >= SLOW_POLL_INTERVAL_SECONDS
        )

        try:
            if need_slow:
                babies = await self.client.get_babies()
                self._babies = {baby.id: baby for baby in babies if baby.id}

            snapshots: dict[str, BabySnapshot] = {}
            for baby_id, baby in self._babies.items():
                logs_by_day, schedule_items, statuses = await asyncio.gather(
                    self.client.get_logs_by_day(baby_id, today_str, default_tz=tz),
                    self.client.get_predicted_schedule(baby_id, now, default_tz=tz),
                    self.client.get_statuses(baby_id, default_tz=tz),
                )

                if need_slow or baby_id not in self._slow_cache:
                    self._slow_cache[baby_id] = await self._async_fetch_slow_for_baby(
                        baby, today_str, tz
                    )

                snapshots[baby_id] = derive_baby_snapshot(
                    baby,
                    logs_by_day,
                    schedule_items,
                    statuses,
                    now=now,
                    slow=self._slow_cache[baby_id],
                )

            if need_slow:
                self._last_slow_fetch = mono_now

            return snapshots
        except NapperAuthError as err:
            raise ConfigEntryAuthFailed(
                "Napper authentication expired; please reauthenticate"
            ) from err
        except NapperError as err:
            raise UpdateFailed(f"Error communicating with Napper API: {err}") from err
