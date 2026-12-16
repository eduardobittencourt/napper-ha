"""Domain services (actions) for Napper — full 1:1 baby-care write and query support."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime
from typing import Any

import voluptuous as vol
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from .api import (
    LogEntry,
    NapperError,
    Pause,
    create_log_id,
    parse_iso_datetime,
)
from .const import (
    BABY_STATUS_CATEGORIES,
    BREAST_LEFT,
    BREAST_RIGHT,
    DIAPER_DIRTY,
    DOMAIN,
    LOG_CATEGORY_BED_TIME,
    LOG_CATEGORY_BOTTLE,
    LOG_CATEGORY_CHANGED_DIAPER,
    LOG_CATEGORY_MEDICINE,
    LOG_CATEGORY_NAP,
    LOG_CATEGORY_NIGHT_WAKING,
    LOG_CATEGORY_NURSING,
    LOG_CATEGORY_PUMPING,
    LOG_CATEGORY_SOLIDS,
    LOG_CATEGORY_TEMPERATURE,
    LOG_CATEGORY_WOKE_UP,
    PUT_LOG_ACTIVE_CATEGORIES,
    PUT_LOG_BABY_MOOD_ON_SLEEP,
    PUT_LOG_BABY_MOOD_ON_WAKE,
    PUT_LOG_BOTTLE_FEEDING_TYPES,
    PUT_LOG_BREAST_TYPES,
    PUT_LOG_DIAPER_CONTENTS,
    PUT_LOG_HOW_BABY_SLEPT,
    PUT_LOG_HOW_BABY_WOKE,
    PUT_LOG_TIME_TO_FALL_ASLEEP,
    SLEEP_CUE_TYPES,
)
from .coordinator import NapperDataUpdateCoordinator
from .state import BabySnapshot

SERVICE_NAMES: tuple[str, ...] = (
    "start_nap",
    "pause_nap",
    "resume_nap",
    "end_nap",
    "log_nap",
    "skip_nap",
    "log_bedtime",
    "log_wake_up",
    "start_night_waking",
    "end_night_waking",
    "log_night_waking",
    "start_nursing",
    "switch_nursing_breast",
    "pause_nursing",
    "resume_nursing",
    "end_nursing",
    "log_nursing",
    "log_bottle",
    "log_solids",
    "log_pumping",
    "log_diaper",
    "log_temperature",
    "log_medicine",
    "update_log",
    "delete_log",
    "get_logs",
    "log_measurement",
    "delete_measurement",
    "set_sleep_cues",
    "set_baby_status",
    "clear_baby_status",
    "toggle_bedtime_routine_item",
)

_TARGET_FIELDS = {
    vol.Optional("device_id"): str,
    vol.Optional("baby_id"): str,
}

_SLEEP_META_FIELDS = {
    vol.Optional("how_baby_slept"): vol.In(PUT_LOG_HOW_BABY_SLEPT),
    vol.Optional("how_baby_woke"): vol.In(PUT_LOG_HOW_BABY_WOKE),
    vol.Optional("baby_mood_on_sleep"): [vol.In(PUT_LOG_BABY_MOOD_ON_SLEEP)],
    vol.Optional("baby_mood_on_wake_up"): vol.In(PUT_LOG_BABY_MOOD_ON_WAKE),
    vol.Optional("time_to_fall_asleep"): vol.In(PUT_LOG_TIME_TO_FALL_ASLEEP),
}


def _parse_ts(value: str | None) -> datetime:
    if not value:
        return dt_util.now()
    tz = dt_util.now().tzinfo
    parsed = parse_iso_datetime(value, default_tz=tz)
    if parsed is None:
        raise HomeAssistantError(f"Invalid ISO-8601 timestamp: '{value}'")
    return parsed


def resolve_baby_target(
    hass: HomeAssistant,
    *,
    device_id: str | None = None,
    baby_id: str | None = None,
) -> tuple[NapperDataUpdateCoordinator, str, BabySnapshot]:
    """Resolve (coordinator, baby_id, snapshot) across loaded Napper entries."""
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise HomeAssistantError("No Napper integration entry is currently loaded")

    if device_id:
        dev_reg = dr.async_get(hass)
        device = dev_reg.async_get(device_id)
        if device is None:
            raise HomeAssistantError(f"Device '{device_id}' not found")
        for domain, ident in device.identifiers:
            if domain == DOMAIN:
                baby_id = ident
                break
        if not baby_id:
            raise HomeAssistantError(
                f"Device '{device_id}' is not a Napper baby device"
            )

    matches: list[tuple[NapperDataUpdateCoordinator, str, BabySnapshot]] = []
    for entry in entries:
        coordinator: NapperDataUpdateCoordinator = entry.runtime_data
        if not coordinator.data:
            continue
        for bid, snap in coordinator.data.items():
            if baby_id is None or bid == baby_id:
                matches.append((coordinator, bid, snap))

    if not matches:
        if baby_id:
            raise HomeAssistantError(f"Baby '{baby_id}' not found in Napper")
        raise HomeAssistantError("No Napper babies available yet")
    if len(matches) > 1:
        raise HomeAssistantError(
            "Multiple babies configured; please specify 'device_id' or 'baby_id'"
        )
    return matches[0]


async def _put_and_refresh(
    coordinator: NapperDataUpdateCoordinator,
    baby_id: str,
    log: LogEntry,
) -> dict[str, Any]:
    try:
        await coordinator.client.put_log(baby_id, log, default_tz=dt_util.now().tzinfo)
    except NapperError as err:
        raise HomeAssistantError(f"Failed to save Napper log: {err}") from err
    await coordinator.async_request_refresh()
    return {"log_id": log.id, "success": True}


def _merge_comment(existing: str, extra: str) -> str:
    if not extra:
        return existing
    if not existing:
        return extra
    return f"{existing} - {extra}"


def _close_open_pauses(pauses: list[Pause], end_dt: datetime) -> list[Pause]:
    return [replace(p, end=end_dt) if p.is_open else p for p in pauses]


def _find_target_log(
    snap: BabySnapshot,
    category: str,
    log_id: str,
    *,
    require_open: bool = False,
) -> LogEntry:
    if log_id == "current":
        for log in snap.all_recent_logs:
            if log.category == category and log.is_open and not log.skipped:
                return log
        raise HomeAssistantError(f"No open {category} log found")

    for log in snap.all_recent_logs:
        if log.id == log_id:
            if log.category != category:
                raise HomeAssistantError(
                    f"Log '{log_id}' is {log.category}, expected {category}"
                )
            if require_open and not log.is_open:
                raise HomeAssistantError(f"Log '{log_id}' is already closed")
            return log

    raise HomeAssistantError(f"Log '{log_id}' not found")


# ----------------------------------------------------------------------
# Reusable action helpers (shared by services.py and button.py)
# ----------------------------------------------------------------------


async def async_start_nap(
    coordinator: NapperDataUpdateCoordinator,
    baby_id: str,
    *,
    timestamp: datetime | None = None,
    comment: str = "",
    how_baby_slept: str | None = None,
    baby_mood_on_sleep: list[str] | None = None,
    time_to_fall_asleep: str | None = None,
) -> dict[str, Any]:
    """Start an open NAP timer."""
    start_dt = timestamp or dt_util.now()
    log = LogEntry(
        id=create_log_id(LOG_CATEGORY_NAP, start_dt),
        category=LOG_CATEGORY_NAP,
        start=start_dt,
        end=start_dt,
        is_open=True,
        comment=comment,
        created_by_user_id=coordinator.user_id,
        how_baby_slept=how_baby_slept,
        baby_mood_on_sleep=baby_mood_on_sleep,
        time_to_fall_asleep=time_to_fall_asleep,
    )
    return await _put_and_refresh(coordinator, baby_id, log)


async def _find_target_log_with_refresh(
    coordinator: NapperDataUpdateCoordinator,
    baby_id: str,
    snap: BabySnapshot,
    category: str,
    log_id: str,
    *,
    require_open: bool = False,
) -> LogEntry:
    """Find a target log, refreshing once from the server if missing from cache."""
    try:
        return _find_target_log(snap, category, log_id, require_open=require_open)
    except HomeAssistantError:
        await coordinator.async_refresh()
        fresh = coordinator.data.get(baby_id) if coordinator.data else None
        if fresh is None:
            raise
        return _find_target_log(fresh, category, log_id, require_open=require_open)


async def async_pause_nap(
    coordinator: NapperDataUpdateCoordinator,
    baby_id: str,
    snap: BabySnapshot,
    *,
    log_id: str = "current",
    timestamp: datetime | None = None,
) -> dict[str, Any]:
    """Pause an open NAP by appending an open pause entry."""
    nap = await _find_target_log_with_refresh(
        coordinator, baby_id, snap, LOG_CATEGORY_NAP, log_id, require_open=True
    )
    if nap.has_open_pause:
        raise HomeAssistantError("Nap is already paused")
    pause_dt = timestamp or dt_util.now()
    updated = replace(nap, pauses=[*nap.pauses, Pause(start=pause_dt, end=None)])
    return await _put_and_refresh(coordinator, baby_id, updated)


async def async_resume_nap(
    coordinator: NapperDataUpdateCoordinator,
    baby_id: str,
    snap: BabySnapshot,
    *,
    log_id: str = "current",
    timestamp: datetime | None = None,
) -> dict[str, Any]:
    """Resume a paused NAP by closing its open pause."""
    nap = await _find_target_log_with_refresh(
        coordinator, baby_id, snap, LOG_CATEGORY_NAP, log_id, require_open=True
    )
    if not nap.has_open_pause:
        await coordinator.async_refresh()
        fresh = coordinator.data.get(baby_id) if coordinator.data else None
        if fresh is not None:
            nap = _find_target_log(fresh, LOG_CATEGORY_NAP, log_id, require_open=True)
    if not nap.has_open_pause:
        raise HomeAssistantError("Nap is not currently paused")
    resume_dt = timestamp or dt_util.now()
    updated = replace(nap, pauses=_close_open_pauses(nap.pauses, resume_dt))
    return await _put_and_refresh(coordinator, baby_id, updated)


async def async_end_nap(
    coordinator: NapperDataUpdateCoordinator,
    baby_id: str,
    snap: BabySnapshot,
    *,
    log_id: str = "current",
    timestamp: datetime | None = None,
    comment: str = "",
    how_baby_woke: str | None = None,
    baby_mood_on_wake_up: str | None = None,
) -> dict[str, Any]:
    """Close an open NAP without falling back to WOKE_UP on error."""
    nap = await _find_target_log_with_refresh(
        coordinator, baby_id, snap, LOG_CATEGORY_NAP, log_id, require_open=True
    )
    end_dt = timestamp or dt_util.now()
    if nap.start is not None and end_dt < nap.start:
        raise HomeAssistantError("Nap end timestamp cannot be earlier than start")
    updated = replace(
        nap,
        end=end_dt,
        is_open=False,
        pauses=_close_open_pauses(nap.pauses, end_dt),
        comment=_merge_comment(nap.comment, comment),
        how_baby_woke=how_baby_woke or nap.how_baby_woke,
        baby_mood_on_wake_up=baby_mood_on_wake_up or nap.baby_mood_on_wake_up,
    )
    return await _put_and_refresh(coordinator, baby_id, updated)


async def async_skip_nap(
    coordinator: NapperDataUpdateCoordinator,
    baby_id: str,
    snap: BabySnapshot,
    *,
    timestamp: datetime | None = None,
    comment: str = "",
) -> dict[str, Any]:
    """Skip the next scheduled nap (writes a NAP entry with skipped=True)."""
    skip_dt = timestamp or (
        snap.next_nap.time
        if snap.next_nap is not None and snap.next_nap.time is not None
        else dt_util.now()
    )
    log = LogEntry(
        id=create_log_id(LOG_CATEGORY_NAP, skip_dt),
        category=LOG_CATEGORY_NAP,
        start=skip_dt,
        end=skip_dt,
        is_open=False,
        skipped=True,
        comment=comment,
        created_by_user_id=coordinator.user_id,
    )
    return await _put_and_refresh(coordinator, baby_id, log)


async def async_log_bedtime(
    coordinator: NapperDataUpdateCoordinator,
    baby_id: str,
    *,
    timestamp: datetime | None = None,
    comment: str = "",
    how_baby_slept: str | None = None,
    baby_mood_on_sleep: list[str] | None = None,
    time_to_fall_asleep: str | None = None,
) -> dict[str, Any]:
    """Log bedtime (automatically applies post-midnight rule in to_wire_payload)."""
    start_dt = timestamp or dt_util.now()
    log = LogEntry(
        id="",  # generated from adjusted wire start date in to_wire_payload
        category=LOG_CATEGORY_BED_TIME,
        start=start_dt,
        end=start_dt,
        is_open=False,
        comment=comment,
        created_by_user_id=coordinator.user_id,
        how_baby_slept=how_baby_slept,
        baby_mood_on_sleep=baby_mood_on_sleep,
        time_to_fall_asleep=time_to_fall_asleep,
    )
    # Compute final ID matching adjusted wire start
    wire = log.to_wire_payload()
    log.id = str(wire["id"])
    return await _put_and_refresh(coordinator, baby_id, log)


async def async_log_wake_up(
    coordinator: NapperDataUpdateCoordinator,
    baby_id: str,
    *,
    timestamp: datetime | None = None,
    comment: str = "",
    how_baby_woke: str | None = None,
    baby_mood_on_wake_up: str | None = None,
) -> dict[str, Any]:
    """Log morning wake up (LOG_<YYYY-MM-DD>_WOKE_UP)."""
    start_dt = timestamp or dt_util.now()
    log = LogEntry(
        id=create_log_id(LOG_CATEGORY_WOKE_UP, start_dt),
        category=LOG_CATEGORY_WOKE_UP,
        start=start_dt,
        end=start_dt,
        is_open=False,
        comment=comment,
        created_by_user_id=coordinator.user_id,
        how_baby_woke=how_baby_woke,
        baby_mood_on_wake_up=baby_mood_on_wake_up,
    )
    return await _put_and_refresh(coordinator, baby_id, log)


async def async_start_night_waking(
    coordinator: NapperDataUpdateCoordinator,
    baby_id: str,
    *,
    timestamp: datetime | None = None,
    comment: str = "",
) -> dict[str, Any]:
    """Start an open NIGHT_WAKING timer."""
    start_dt = timestamp or dt_util.now()
    log = LogEntry(
        id=create_log_id(LOG_CATEGORY_NIGHT_WAKING, start_dt),
        category=LOG_CATEGORY_NIGHT_WAKING,
        start=start_dt,
        end=start_dt,
        is_open=True,
        comment=comment,
        created_by_user_id=coordinator.user_id,
    )
    return await _put_and_refresh(coordinator, baby_id, log)


async def async_end_night_waking(
    coordinator: NapperDataUpdateCoordinator,
    baby_id: str,
    snap: BabySnapshot,
    *,
    log_id: str = "current",
    timestamp: datetime | None = None,
    comment: str = "",
    baby_mood_on_wake_up: str | None = None,
) -> dict[str, Any]:
    """Close an open NIGHT_WAKING log."""
    waking = await _find_target_log_with_refresh(
        coordinator,
        baby_id,
        snap,
        LOG_CATEGORY_NIGHT_WAKING,
        log_id,
        require_open=True,
    )
    end_dt = timestamp or dt_util.now()
    if waking.start is not None and end_dt < waking.start:
        raise HomeAssistantError("End timestamp cannot be earlier than start")
    updated = replace(
        waking,
        end=end_dt,
        is_open=False,
        comment=_merge_comment(waking.comment, comment),
        baby_mood_on_wake_up=baby_mood_on_wake_up or waking.baby_mood_on_wake_up,
    )
    return await _put_and_refresh(coordinator, baby_id, updated)


# ----------------------------------------------------------------------
# Service registration
# ----------------------------------------------------------------------


async def async_register_services(hass: HomeAssistant) -> None:
    """Register all Napper actions once at domain setup."""
    if hass.services.has_service(DOMAIN, SERVICE_NAMES[0]):
        return

    async def handle_start_nap(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        return await async_start_nap(
            coord,
            bid,
            timestamp=_parse_ts(call.data.get("timestamp")),
            comment=call.data.get("comment", ""),
            how_baby_slept=call.data.get("how_baby_slept"),
            baby_mood_on_sleep=call.data.get("baby_mood_on_sleep"),
            time_to_fall_asleep=call.data.get("time_to_fall_asleep"),
        )

    async def handle_pause_nap(call: ServiceCall) -> ServiceResponse:
        coord, bid, snap = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        return await async_pause_nap(
            coord,
            bid,
            snap,
            log_id=call.data.get("log_id", "current"),
            timestamp=_parse_ts(call.data.get("timestamp")),
        )

    async def handle_resume_nap(call: ServiceCall) -> ServiceResponse:
        coord, bid, snap = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        return await async_resume_nap(
            coord,
            bid,
            snap,
            log_id=call.data.get("log_id", "current"),
            timestamp=_parse_ts(call.data.get("timestamp")),
        )

    async def handle_end_nap(call: ServiceCall) -> ServiceResponse:
        coord, bid, snap = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        return await async_end_nap(
            coord,
            bid,
            snap,
            log_id=call.data.get("log_id", "current"),
            timestamp=_parse_ts(call.data.get("timestamp")),
            comment=call.data.get("comment", ""),
            how_baby_woke=call.data.get("how_baby_woke"),
            baby_mood_on_wake_up=call.data.get("baby_mood_on_wake_up"),
        )

    async def handle_log_nap(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        start_dt = _parse_ts(call.data.get("start"))
        end_dt = _parse_ts(call.data.get("end")) if call.data.get("end") else start_dt
        if end_dt < start_dt:
            raise HomeAssistantError("Nap end timestamp cannot be earlier than start")
        log = LogEntry(
            id=create_log_id(LOG_CATEGORY_NAP, start_dt),
            category=LOG_CATEGORY_NAP,
            start=start_dt,
            end=end_dt,
            is_open=False,
            comment=call.data.get("comment", ""),
            created_by_user_id=coord.user_id,
            how_baby_slept=call.data.get("how_baby_slept"),
            how_baby_woke=call.data.get("how_baby_woke"),
            baby_mood_on_sleep=call.data.get("baby_mood_on_sleep"),
            baby_mood_on_wake_up=call.data.get("baby_mood_on_wake_up"),
            time_to_fall_asleep=call.data.get("time_to_fall_asleep"),
        )
        return await _put_and_refresh(coord, bid, log)

    async def handle_skip_nap(call: ServiceCall) -> ServiceResponse:
        coord, bid, snap = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        ts = (
            _parse_ts(call.data.get("timestamp"))
            if call.data.get("timestamp")
            else None
        )
        return await async_skip_nap(
            coord,
            bid,
            snap,
            timestamp=ts,
            comment=call.data.get("comment", ""),
        )

    async def handle_log_bedtime(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        return await async_log_bedtime(
            coord,
            bid,
            timestamp=_parse_ts(call.data.get("timestamp")),
            comment=call.data.get("comment", ""),
            how_baby_slept=call.data.get("how_baby_slept"),
            baby_mood_on_sleep=call.data.get("baby_mood_on_sleep"),
            time_to_fall_asleep=call.data.get("time_to_fall_asleep"),
        )

    async def handle_log_wake_up(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        return await async_log_wake_up(
            coord,
            bid,
            timestamp=_parse_ts(call.data.get("timestamp")),
            comment=call.data.get("comment", ""),
            how_baby_woke=call.data.get("how_baby_woke"),
            baby_mood_on_wake_up=call.data.get("baby_mood_on_wake_up"),
        )

    async def handle_start_night_waking(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        return await async_start_night_waking(
            coord,
            bid,
            timestamp=_parse_ts(call.data.get("timestamp")),
            comment=call.data.get("comment", ""),
        )

    async def handle_end_night_waking(call: ServiceCall) -> ServiceResponse:
        coord, bid, snap = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        return await async_end_night_waking(
            coord,
            bid,
            snap,
            log_id=call.data.get("log_id", "current"),
            timestamp=_parse_ts(call.data.get("timestamp")),
            comment=call.data.get("comment", ""),
            baby_mood_on_wake_up=call.data.get("baby_mood_on_wake_up"),
        )

    async def handle_log_night_waking(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        start_dt = _parse_ts(call.data.get("start"))
        end_dt = _parse_ts(call.data.get("end")) if call.data.get("end") else start_dt
        if end_dt < start_dt:
            raise HomeAssistantError(
                "Night waking end timestamp cannot be earlier than start"
            )
        log = LogEntry(
            id=create_log_id(LOG_CATEGORY_NIGHT_WAKING, start_dt),
            category=LOG_CATEGORY_NIGHT_WAKING,
            start=start_dt,
            end=end_dt,
            is_open=False,
            comment=call.data.get("comment", ""),
            created_by_user_id=coord.user_id,
            baby_mood_on_wake_up=call.data.get("baby_mood_on_wake_up"),
        )
        return await _put_and_refresh(coord, bid, log)

    async def handle_start_nursing(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        start_dt = _parse_ts(call.data.get("timestamp"))
        side = call.data.get("breast", BREAST_LEFT)
        log = LogEntry(
            id=create_log_id(LOG_CATEGORY_NURSING, start_dt),
            category=LOG_CATEGORY_NURSING,
            start=start_dt,
            end=start_dt,
            is_open=True,
            active_breast=side,
            breast_left_seconds=0,
            breast_right_seconds=0,
            comment=call.data.get("comment", ""),
            created_by_user_id=coord.user_id,
        )
        return await _put_and_refresh(coord, bid, log)

    async def handle_switch_nursing_breast(call: ServiceCall) -> ServiceResponse:
        coord, bid, snap = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        nursing = await _find_target_log_with_refresh(
            coord,
            bid,
            snap,
            LOG_CATEGORY_NURSING,
            call.data.get("log_id", "current"),
            require_open=True,
        )
        switch_dt = _parse_ts(call.data.get("timestamp"))
        current_side = nursing.active_breast or BREAST_LEFT
        new_side = call.data.get("breast") or (
            BREAST_RIGHT if current_side == BREAST_LEFT else BREAST_LEFT
        )
        # Accumulate elapsed seconds on previous side when switching
        left_sec = nursing.breast_left_seconds or 0
        right_sec = nursing.breast_right_seconds or 0
        if nursing.start is not None and not nursing.has_open_pause:
            ref_start = nursing.end or nursing.start
            elapsed = max(0, int((switch_dt - ref_start).total_seconds()))
            if current_side == BREAST_LEFT:
                left_sec += elapsed
            else:
                right_sec += elapsed
        updated = replace(
            nursing,
            end=switch_dt,
            active_breast=new_side,
            breast_left_seconds=left_sec,
            breast_right_seconds=right_sec,
            pauses=_close_open_pauses(nursing.pauses, switch_dt),
        )
        return await _put_and_refresh(coord, bid, updated)

    async def handle_pause_nursing(call: ServiceCall) -> ServiceResponse:
        coord, bid, snap = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        nursing = await _find_target_log_with_refresh(
            coord,
            bid,
            snap,
            LOG_CATEGORY_NURSING,
            call.data.get("log_id", "current"),
            require_open=True,
        )
        if nursing.has_open_pause:
            raise HomeAssistantError("Nursing session is already paused")
        pause_dt = _parse_ts(call.data.get("timestamp"))
        updated = replace(
            nursing,
            pauses=[
                *nursing.pauses,
                Pause(start=pause_dt, end=None, breast=nursing.active_breast),
            ],
        )
        return await _put_and_refresh(coord, bid, updated)

    async def handle_resume_nursing(call: ServiceCall) -> ServiceResponse:
        coord, bid, snap = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        nursing = await _find_target_log_with_refresh(
            coord,
            bid,
            snap,
            LOG_CATEGORY_NURSING,
            call.data.get("log_id", "current"),
            require_open=True,
        )
        if not nursing.has_open_pause:
            await coord.async_refresh()
            fresh = coord.data.get(bid) if coord.data else None
            if fresh is not None:
                nursing = _find_target_log(
                    fresh,
                    LOG_CATEGORY_NURSING,
                    call.data.get("log_id", "current"),
                    require_open=True,
                )
        if not nursing.has_open_pause:
            raise HomeAssistantError("Nursing session is not currently paused")
        resume_dt = _parse_ts(call.data.get("timestamp"))
        updated = replace(
            nursing,
            active_breast=call.data.get("breast") or nursing.active_breast,
            pauses=_close_open_pauses(nursing.pauses, resume_dt),
        )
        return await _put_and_refresh(coord, bid, updated)

    async def handle_end_nursing(call: ServiceCall) -> ServiceResponse:
        coord, bid, snap = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        nursing = await _find_target_log_with_refresh(
            coord,
            bid,
            snap,
            LOG_CATEGORY_NURSING,
            call.data.get("log_id", "current"),
            require_open=True,
        )
        end_dt = _parse_ts(call.data.get("timestamp"))
        if nursing.start is not None and end_dt < nursing.start:
            raise HomeAssistantError("End timestamp cannot be earlier than start")
        left_sec = nursing.breast_left_seconds or 0
        right_sec = nursing.breast_right_seconds or 0
        if nursing.start is not None and not nursing.has_open_pause:
            ref_start = nursing.end or nursing.start
            elapsed = max(0, int((end_dt - ref_start).total_seconds()))
            if (nursing.active_breast or BREAST_LEFT) == BREAST_LEFT:
                left_sec += elapsed
            else:
                right_sec += elapsed
        updated = replace(
            nursing,
            end=end_dt,
            is_open=False,
            breast_left_seconds=left_sec,
            breast_right_seconds=right_sec,
            pauses=_close_open_pauses(nursing.pauses, end_dt),
            comment=_merge_comment(nursing.comment, call.data.get("comment", "")),
        )
        return await _put_and_refresh(coord, bid, updated)

    async def handle_log_nursing(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        start_dt = _parse_ts(call.data.get("start"))
        end_dt = _parse_ts(call.data.get("end")) if call.data.get("end") else start_dt
        if end_dt < start_dt:
            raise HomeAssistantError("End timestamp cannot be earlier than start")
        left_min = call.data.get("left_minutes")
        right_min = call.data.get("right_minutes")
        log = LogEntry(
            id=create_log_id(LOG_CATEGORY_NURSING, start_dt),
            category=LOG_CATEGORY_NURSING,
            start=start_dt,
            end=end_dt,
            is_open=False,
            active_breast=call.data.get("breast"),
            breast_left_seconds=round(left_min * 60) if left_min is not None else None,
            breast_right_seconds=round(right_min * 60)
            if right_min is not None
            else None,
            comment=call.data.get("comment", ""),
            created_by_user_id=coord.user_id,
        )
        return await _put_and_refresh(coord, bid, log)

    async def handle_log_bottle(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        ts = _parse_ts(call.data.get("timestamp"))
        log = LogEntry(
            id=create_log_id(LOG_CATEGORY_BOTTLE, ts),
            category=LOG_CATEGORY_BOTTLE,
            start=ts,
            end=ts,
            is_open=False,
            bottle_feeding_type=call.data["bottle_feeding_type"],
            feeding_amount=float(call.data["amount"]),
            comment=call.data.get("comment", ""),
            created_by_user_id=coord.user_id,
        )
        return await _put_and_refresh(coord, bid, log)

    async def handle_log_solids(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        ts = _parse_ts(call.data.get("timestamp"))
        amount = call.data.get("amount")
        log = LogEntry(
            id=create_log_id(LOG_CATEGORY_SOLIDS, ts),
            category=LOG_CATEGORY_SOLIDS,
            start=ts,
            end=ts,
            is_open=False,
            feeding_amount=float(amount) if amount is not None else None,
            comment=call.data.get("comment", ""),
            created_by_user_id=coord.user_id,
        )
        return await _put_and_refresh(coord, bid, log)

    async def handle_log_pumping(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        ts = _parse_ts(call.data.get("timestamp"))
        left = call.data.get("amount_left")
        right = call.data.get("amount_right")
        log = LogEntry(
            id=create_log_id(LOG_CATEGORY_PUMPING, ts),
            category=LOG_CATEGORY_PUMPING,
            start=ts,
            end=ts,
            is_open=False,
            amount_pumped_left=float(left) if left is not None else None,
            amount_pumped_right=float(right) if right is not None else None,
            comment=call.data.get("comment", ""),
            created_by_user_id=coord.user_id,
        )
        return await _put_and_refresh(coord, bid, log)

    async def handle_log_diaper(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        ts = _parse_ts(call.data.get("timestamp"))
        raw_content = str(call.data["content"]).upper()
        content = DIAPER_DIRTY if raw_content == "POOP" else raw_content
        weight = call.data.get("weight")
        log = LogEntry(
            id=create_log_id(LOG_CATEGORY_CHANGED_DIAPER, ts),
            category=LOG_CATEGORY_CHANGED_DIAPER,
            start=ts,
            end=ts,
            is_open=False,
            diaper_content=content,
            diaper_weight=float(weight) if weight is not None else None,
            comment=call.data.get("comment", ""),
            created_by_user_id=coord.user_id,
        )
        return await _put_and_refresh(coord, bid, log)

    async def handle_log_temperature(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        ts = _parse_ts(call.data.get("timestamp"))
        log = LogEntry(
            id=create_log_id(LOG_CATEGORY_TEMPERATURE, ts),
            category=LOG_CATEGORY_TEMPERATURE,
            start=ts,
            end=ts,
            is_open=False,
            temperature=float(call.data["temperature"]),
            comment=call.data.get("comment", ""),
            created_by_user_id=coord.user_id,
        )
        return await _put_and_refresh(coord, bid, log)

    async def handle_log_medicine(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        ts = _parse_ts(call.data.get("timestamp"))
        log = LogEntry(
            id=create_log_id(LOG_CATEGORY_MEDICINE, ts),
            category=LOG_CATEGORY_MEDICINE,
            start=ts,
            end=ts,
            is_open=False,
            medicine_name=call.data.get("medicine_name"),
            comment=call.data.get("comment", ""),
            created_by_user_id=coord.user_id,
        )
        return await _put_and_refresh(coord, bid, log)

    async def handle_update_log(call: ServiceCall) -> ServiceResponse:
        coord, bid, snap = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        log_id = call.data["log_id"]
        existing = next(
            (entry for entry in snap.all_recent_logs if entry.id == log_id),
            None,
        )
        if existing is None:
            raise HomeAssistantError(f"Log '{log_id}' not found in recent logs")

        updates: dict[str, Any] = {}
        if "start" in call.data:
            updates["start"] = _parse_ts(call.data["start"])
        if "end" in call.data:
            updates["end"] = _parse_ts(call.data["end"])
        if "comment" in call.data:
            updates["comment"] = call.data["comment"]
        if "is_open" in call.data:
            updates["is_open"] = call.data["is_open"]
        if "medicine_name" in call.data:
            updates["medicine_name"] = call.data["medicine_name"]
        if "diaper_content" in call.data:
            raw_c = str(call.data["diaper_content"]).upper()
            updates["diaper_content"] = DIAPER_DIRTY if raw_c == "POOP" else raw_c
        if "diaper_weight" in call.data:
            updates["diaper_weight"] = float(call.data["diaper_weight"])
        if "amount" in call.data:
            updates["feeding_amount"] = float(call.data["amount"])
        if "temperature" in call.data:
            updates["temperature"] = float(call.data["temperature"])

        updated = replace(existing, **updates)
        if (
            updated.start is not None
            and updated.end is not None
            and updated.end < updated.start
        ):
            raise HomeAssistantError("End timestamp cannot be earlier than start")
        return await _put_and_refresh(coord, bid, updated)

    async def handle_delete_log(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        try:
            await coord.client.delete_log(
                bid,
                call.data["log_id"],
                cascade_night_wakings=bool(
                    call.data.get("cascade_night_wakings", False)
                ),
            )
        except NapperError as err:
            raise HomeAssistantError(f"Failed to delete Napper log: {err}") from err
        await coord.async_request_refresh()
        return {"success": True}

    async def handle_get_logs(call: ServiceCall) -> ServiceResponse:
        coord, bid, snap = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        start_date = call.data.get("start_date")
        end_date = call.data.get("end_date")
        category = call.data.get("category")

        if start_date or end_date:
            today = dt_util.now().strftime("%Y-%m-%d")
            s_day = start_date or end_date or today
            e_day = end_date or start_date or today
            try:
                logs = await coord.client.get_logs_between_days(
                    bid, s_day, e_day, default_tz=dt_util.now().tzinfo
                )
            except NapperError as err:
                raise HomeAssistantError(f"Failed to fetch logs: {err}") from err
        else:
            logs = snap.all_recent_logs

        if category:
            logs = [lg for lg in logs if lg.category == category]

        return {
            "count": len(logs),
            "logs": [
                {
                    "id": lg.id,
                    "category": lg.category,
                    "start": lg.start.isoformat() if lg.start else None,
                    "end": lg.end.isoformat() if lg.end else None,
                    "is_open": lg.is_open,
                    "skipped": lg.skipped,
                    "comment": lg.comment,
                    "diaper_content": lg.diaper_content,
                    "bottle_feeding_type": lg.bottle_feeding_type,
                    "feeding_amount": lg.feeding_amount,
                    "temperature": lg.temperature,
                    "medicine_name": lg.medicine_name,
                }
                for lg in logs
            ],
        }

    async def handle_log_measurement(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        date_str = call.data.get("date") or dt_util.now().strftime("%Y-%m-%d")
        payload: dict[str, Any] = {
            "dateOfMeasurement": date_str,
            "createdByUserId": coord.user_id,
        }
        for key, wire_key in (
            ("weight", "weight"),
            ("height", "height"),
            ("head_circumference", "headCircumference"),
        ):
            if key in call.data and call.data[key] is not None:
                payload[wire_key] = float(call.data[key])
        if len(payload) <= 2:
            raise HomeAssistantError(
                "Provide at least one of weight, height, or head_circumference"
            )
        try:
            await coord.client.put_measurement(bid, payload)
        except NapperError as err:
            raise HomeAssistantError(f"Failed to save measurement: {err}") from err
        coord.mark_slow_stale()
        await coord.async_request_refresh()
        return {"date": date_str, "success": True}

    async def handle_delete_measurement(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        try:
            await coord.client.delete_measurement(bid, call.data["date"])
        except NapperError as err:
            raise HomeAssistantError(f"Failed to delete measurement: {err}") from err
        coord.mark_slow_stale()
        await coord.async_request_refresh()
        return {"success": True}

    async def handle_set_sleep_cues(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        cues = list(call.data["cues"])
        try:
            await coord.client.put_sleep_cues(bid, cues)
        except NapperError as err:
            raise HomeAssistantError(f"Failed to update sleep cues: {err}") from err
        coord.mark_slow_stale()
        await coord.async_request_refresh()
        return {"cues": cues, "success": True}

    async def handle_set_baby_status(call: ServiceCall) -> ServiceResponse:
        coord, bid, _ = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        status_id = str(uuid.uuid4())
        start_dt = _parse_ts(call.data.get("start"))
        end_dt = _parse_ts(call.data.get("end")) if call.data.get("end") else None
        try:
            await coord.client.put_status(
                bid,
                status_id=status_id,
                category=call.data["category"],
                start=start_dt,
                end=end_dt,
            )
        except NapperError as err:
            raise HomeAssistantError(f"Failed to save baby status: {err}") from err
        await coord.async_request_refresh()
        return {"status_id": status_id, "success": True}

    async def handle_clear_baby_status(call: ServiceCall) -> ServiceResponse:
        coord, bid, snap = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        category = call.data["category"]
        status_id = call.data.get("status_id")
        if not status_id:
            active = snap.status_by_category(category)
            if active is None:
                raise HomeAssistantError(f"No active {category} status found")
            status_id = active.id
        try:
            await coord.client.delete_status(bid, category, status_id)
        except NapperError as err:
            raise HomeAssistantError(f"Failed to clear baby status: {err}") from err
        await coord.async_request_refresh()
        return {"success": True}

    async def handle_toggle_bedtime_routine_item(call: ServiceCall) -> ServiceResponse:
        coord, bid, snap = resolve_baby_target(
            hass,
            device_id=call.data.get("device_id"),
            baby_id=call.data.get("baby_id"),
        )
        day = call.data.get("date") or dt_util.now().strftime("%Y-%m-%d")
        item_type = str(call.data["item_type"]).upper()
        existing_log = next(
            (rl for rl in snap.slow.routine_logs_today if rl.get("type") == "BEDTIME"),
            None,
        )
        current_items: list[dict[str, Any]] = list(
            (existing_log or {}).get("items") or []
        )
        if any(it.get("type") == item_type for it in current_items):
            next_items = [it for it in current_items if it.get("type") != item_type]
            completed = False
        else:
            next_items = [
                *current_items,
                {"type": item_type, "completedAt": dt_util.now().isoformat()},
            ]
            completed = True
        try:
            await coord.client.put_routine_log(bid, "BEDTIME", day, next_items)
        except NapperError as err:
            raise HomeAssistantError(
                f"Failed to update bedtime routine log: {err}"
            ) from err
        coord.mark_slow_stale()
        await coord.async_request_refresh()
        return {"item_type": item_type, "completed": completed, "success": True}

    # --- Register all services with schemas ---
    registrations: list[tuple[str, Any, vol.Schema, SupportsResponse]] = [
        (
            "start_nap",
            handle_start_nap,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("timestamp"): str,
                    vol.Optional("comment", default=""): str,
                    **_SLEEP_META_FIELDS,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "pause_nap",
            handle_pause_nap,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("log_id", default="current"): str,
                    vol.Optional("timestamp"): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "resume_nap",
            handle_resume_nap,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("log_id", default="current"): str,
                    vol.Optional("timestamp"): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "end_nap",
            handle_end_nap,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("log_id", default="current"): str,
                    vol.Optional("timestamp"): str,
                    vol.Optional("comment", default=""): str,
                    vol.Optional("how_baby_woke"): vol.In(PUT_LOG_HOW_BABY_WOKE),
                    vol.Optional("baby_mood_on_wake_up"): vol.In(
                        PUT_LOG_BABY_MOOD_ON_WAKE
                    ),
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "log_nap",
            handle_log_nap,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("start"): str,
                    vol.Optional("end"): str,
                    vol.Optional("comment", default=""): str,
                    **_SLEEP_META_FIELDS,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "skip_nap",
            handle_skip_nap,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("timestamp"): str,
                    vol.Optional("comment", default=""): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "log_bedtime",
            handle_log_bedtime,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("timestamp"): str,
                    vol.Optional("comment", default=""): str,
                    **_SLEEP_META_FIELDS,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "log_wake_up",
            handle_log_wake_up,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("timestamp"): str,
                    vol.Optional("comment", default=""): str,
                    vol.Optional("how_baby_woke"): vol.In(PUT_LOG_HOW_BABY_WOKE),
                    vol.Optional("baby_mood_on_wake_up"): vol.In(
                        PUT_LOG_BABY_MOOD_ON_WAKE
                    ),
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "start_night_waking",
            handle_start_night_waking,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("timestamp"): str,
                    vol.Optional("comment", default=""): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "end_night_waking",
            handle_end_night_waking,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("log_id", default="current"): str,
                    vol.Optional("timestamp"): str,
                    vol.Optional("comment", default=""): str,
                    vol.Optional("baby_mood_on_wake_up"): vol.In(
                        PUT_LOG_BABY_MOOD_ON_WAKE
                    ),
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "log_night_waking",
            handle_log_night_waking,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("start"): str,
                    vol.Optional("end"): str,
                    vol.Optional("comment", default=""): str,
                    vol.Optional("baby_mood_on_wake_up"): vol.In(
                        PUT_LOG_BABY_MOOD_ON_WAKE
                    ),
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "start_nursing",
            handle_start_nursing,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("breast", default=BREAST_LEFT): vol.In(
                        PUT_LOG_BREAST_TYPES
                    ),
                    vol.Optional("timestamp"): str,
                    vol.Optional("comment", default=""): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "switch_nursing_breast",
            handle_switch_nursing_breast,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("log_id", default="current"): str,
                    vol.Optional("breast"): vol.In(PUT_LOG_BREAST_TYPES),
                    vol.Optional("timestamp"): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "pause_nursing",
            handle_pause_nursing,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("log_id", default="current"): str,
                    vol.Optional("timestamp"): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "resume_nursing",
            handle_resume_nursing,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("log_id", default="current"): str,
                    vol.Optional("breast"): vol.In(PUT_LOG_BREAST_TYPES),
                    vol.Optional("timestamp"): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "end_nursing",
            handle_end_nursing,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("log_id", default="current"): str,
                    vol.Optional("timestamp"): str,
                    vol.Optional("comment", default=""): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "log_nursing",
            handle_log_nursing,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("start"): str,
                    vol.Optional("end"): str,
                    vol.Optional("breast"): vol.In(PUT_LOG_BREAST_TYPES),
                    vol.Optional("left_minutes"): vol.Coerce(float),
                    vol.Optional("right_minutes"): vol.Coerce(float),
                    vol.Optional("comment", default=""): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "log_bottle",
            handle_log_bottle,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Required("bottle_feeding_type"): vol.In(
                        PUT_LOG_BOTTLE_FEEDING_TYPES
                    ),
                    vol.Required("amount"): vol.Coerce(float),
                    vol.Optional("timestamp"): str,
                    vol.Optional("comment", default=""): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "log_solids",
            handle_log_solids,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("amount"): vol.Coerce(float),
                    vol.Optional("timestamp"): str,
                    vol.Optional("comment", default=""): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "log_pumping",
            handle_log_pumping,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("amount_left"): vol.Coerce(float),
                    vol.Optional("amount_right"): vol.Coerce(float),
                    vol.Optional("timestamp"): str,
                    vol.Optional("comment", default=""): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "log_diaper",
            handle_log_diaper,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Required("content"): vol.In((*PUT_LOG_DIAPER_CONTENTS, "POOP")),
                    vol.Optional("weight"): vol.Coerce(float),
                    vol.Optional("timestamp"): str,
                    vol.Optional("comment", default=""): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "log_temperature",
            handle_log_temperature,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Required("temperature"): vol.Coerce(float),
                    vol.Optional("timestamp"): str,
                    vol.Optional("comment", default=""): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "log_medicine",
            handle_log_medicine,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("medicine_name"): str,
                    vol.Optional("timestamp"): str,
                    vol.Optional("comment", default=""): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "update_log",
            handle_update_log,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Required("log_id"): str,
                    vol.Optional("start"): str,
                    vol.Optional("end"): str,
                    vol.Optional("comment"): str,
                    vol.Optional("is_open"): bool,
                    vol.Optional("medicine_name"): str,
                    vol.Optional("diaper_content"): vol.In(
                        (*PUT_LOG_DIAPER_CONTENTS, "POOP")
                    ),
                    vol.Optional("diaper_weight"): vol.Coerce(float),
                    vol.Optional("amount"): vol.Coerce(float),
                    vol.Optional("temperature"): vol.Coerce(float),
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "delete_log",
            handle_delete_log,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Required("log_id"): str,
                    vol.Optional("cascade_night_wakings", default=False): bool,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "get_logs",
            handle_get_logs,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("start_date"): str,
                    vol.Optional("end_date"): str,
                    vol.Optional("category"): vol.In(PUT_LOG_ACTIVE_CATEGORIES),
                }
            ),
            SupportsResponse.ONLY,
        ),
        (
            "log_measurement",
            handle_log_measurement,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Optional("date"): str,
                    vol.Optional("weight"): vol.Coerce(float),
                    vol.Optional("height"): vol.Coerce(float),
                    vol.Optional("head_circumference"): vol.Coerce(float),
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "delete_measurement",
            handle_delete_measurement,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Required("date"): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "set_sleep_cues",
            handle_set_sleep_cues,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Required("cues"): [vol.In(SLEEP_CUE_TYPES)],
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "set_baby_status",
            handle_set_baby_status,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Required("category"): vol.In(BABY_STATUS_CATEGORIES),
                    vol.Optional("start"): str,
                    vol.Optional("end"): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "clear_baby_status",
            handle_clear_baby_status,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Required("category"): vol.In(BABY_STATUS_CATEGORIES),
                    vol.Optional("status_id"): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
        (
            "toggle_bedtime_routine_item",
            handle_toggle_bedtime_routine_item,
            vol.Schema(
                {
                    **_TARGET_FIELDS,
                    vol.Required("item_type"): str,
                    vol.Optional("date"): str,
                }
            ),
            SupportsResponse.OPTIONAL,
        ),
    ]

    for name, handler, schema, supports_response in registrations:
        hass.services.async_register(
            DOMAIN,
            name,
            handler,
            schema=schema,
            supports_response=supports_response,
        )


async def async_unregister_services(hass: HomeAssistant) -> None:
    """Remove all Napper services when the last entry unloads."""
    for name in SERVICE_NAMES:
        if hass.services.has_service(DOMAIN, name):
            hass.services.async_remove(DOMAIN, name)
