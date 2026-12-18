"""Unit tests for sensors, buttons, switches, selects, and coordinator edge cases."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.napper.api import (
    LogEntry,
    LogsByDay,
    NapperApiError,
    NapperAuthError,
    Pause,
    TokenSet,
)
from custom_components.napper.button import BUTTONS, NapperButton
from custom_components.napper.coordinator import NapperDataUpdateCoordinator
from custom_components.napper.select import NapperScheduleAlternativeSelect
from custom_components.napper.sensor import (
    SENSORS,
    NapperSensor,
    _average_naps,
    _bedtime_routine_progress,
    _latest_measurement_value,
    _next_nap_transition,
    _sleep_patterns_stat,
)
from custom_components.napper.state import SlowBabyData, derive_baby_snapshot
from custom_components.napper.switch import STATUS_SWITCHES, NapperStatusSwitch

from .conftest import make_baby, make_config_entry, make_mock_client


async def test_sensor_helpers_and_all_descriptions(hass: HomeAssistant) -> None:
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    client = make_mock_client()
    entry = make_config_entry()
    entry.add_to_hass(hass)
    coord = NapperDataUpdateCoordinator(hass, entry, client=client)
    await coord.async_refresh()

    snap = coord.data["baby-1"]
    assert _latest_measurement_value(snap, "weight") == 8.4
    assert _latest_measurement_value(snap, "height") == 71.2
    assert _latest_measurement_value(snap, "headCircumference") == 44.5
    assert _latest_measurement_value(snap, "missing") is None
    assert _bedtime_routine_progress(snap) == 1
    assert _next_nap_transition(snap) == "1_naps (2027-04-01)"
    assert _sleep_patterns_stat(snap, "averageDaySleep") == 145.5
    assert _average_naps(snap) == 2.0

    # Exercise every sensor description (including disabled-by-default ones)
    for desc in SENSORS:
        entity = NapperSensor(coord, "baby-1", desc)
        _ = entity.native_value
        _ = entity.extra_state_attributes

    # Missing/malformed slow data edge cases
    bad_slow = SlowBabyData(
        measurements=[
            {"dateOfMeasurement": "2026-12-10", "weight": "bad"},
            {"dateOfMeasurement": "2026-12-09", "weight": True},
        ],
        routines=[],
        routine_logs_today=[],
        nap_transitions=[{"hasTransitioned": True, "newNapCount": 2}],
        sleep_patterns={
            "sleepStats": {"averageDaySleep": "bad"},
            "numberOfNapsForBaby": {"average": "bad"},
        },
    )
    empty_snap = derive_baby_snapshot(
        make_baby(), LogsByDay(), [], [], now=now, slow=bad_slow
    )
    assert _latest_measurement_value(empty_snap, "weight") is None
    assert _bedtime_routine_progress(empty_snap) is None
    assert _next_nap_transition(empty_snap) is None
    assert _sleep_patterns_stat(empty_snap, "averageDaySleep") is None
    assert _average_naps(empty_snap) is None

    # Empty routine items -> 0
    zero_routine_snap = derive_baby_snapshot(
        make_baby(),
        LogsByDay(),
        [],
        [],
        now=now,
        slow=SlowBabyData(routines=[{"type": "BEDTIME", "items": []}]),
    )
    assert _bedtime_routine_progress(zero_routine_snap) == 0
    await coord.async_shutdown()


async def test_all_buttons_press_and_unavailable_guard(hass: HomeAssistant) -> None:
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    open_nap = LogEntry(
        id="LOG_nap_NAP",
        category="NAP",
        start=now - timedelta(minutes=20),
        end=now - timedelta(minutes=20),
        is_open=True,
    )
    open_nw = LogEntry(
        id="LOG_nw_NIGHT_WAKING",
        category="NIGHT_WAKING",
        start=now - timedelta(minutes=10),
        end=now - timedelta(minutes=10),
        is_open=True,
    )
    client = make_mock_client(logs_by_day=LogsByDay(logs=[open_nap, open_nw]))
    entry = make_config_entry()
    entry.add_to_hass(hass)
    coord = NapperDataUpdateCoordinator(hass, entry, client=client)
    await coord.async_refresh()

    for desc in BUTTONS:
        btn = NapperButton(coord, "baby-1", desc)
        await btn.async_press()

    # Paused nap -> pause_resume_nap resumes instead of pausing
    paused_nap = LogEntry(
        id="LOG_nap_NAP",
        category="NAP",
        start=now - timedelta(minutes=20),
        end=now - timedelta(minutes=20),
        is_open=True,
        pauses=[Pause(start=now - timedelta(minutes=5), end=None)],
    )
    client.get_logs_by_day.return_value = LogsByDay(logs=[paused_nap])
    await coord.async_refresh()
    pause_desc = next(b for b in BUTTONS if b.key == "pause_resume_nap")
    await NapperButton(coord, "baby-1", pause_desc).async_press()

    # Missing baby snapshot raises HomeAssistantError
    missing_btn = NapperButton(coord, "missing-baby", BUTTONS[0])
    with pytest.raises(HomeAssistantError, match="not available"):
        await missing_btn.async_press()
    await coord.async_shutdown()


async def test_switch_and_select_edge_cases(hass: HomeAssistant) -> None:
    client = make_mock_client()
    entry = make_config_entry()
    entry.add_to_hass(hass)
    coord = NapperDataUpdateCoordinator(hass, entry, client=client)
    await coord.async_refresh()

    teething_desc = STATUS_SWITCHES[0]
    fever_desc = STATUS_SWITCHES[1]

    # Missing baby snapshot
    missing_sw = NapperStatusSwitch(coord, "missing", teething_desc)
    assert missing_sw.is_on is None
    assert missing_sw.extra_state_attributes is None
    await missing_sw.async_turn_off()

    # Already on -> turn_on is no-op; already off -> turn_off is no-op
    sw_teething = NapperStatusSwitch(coord, "baby-1", teething_desc)
    assert sw_teething.extra_state_attributes is not None
    await sw_teething.async_turn_on()
    client.put_status.assert_not_awaited()

    sw_fever = NapperStatusSwitch(coord, "baby-1", fever_desc)
    await sw_fever.async_turn_off()
    client.delete_status.assert_not_awaited()

    # API error on switch turn_on / turn_off raises HomeAssistantError
    client.put_status.side_effect = NapperApiError("fail")
    with pytest.raises(HomeAssistantError, match="Failed to enable status"):
        await sw_fever.async_turn_on()

    client.delete_status.side_effect = NapperApiError("fail")
    with pytest.raises(HomeAssistantError, match="Failed to clear status"):
        await sw_teething.async_turn_off()

    # Select missing snapshot & API error
    missing_sel = NapperScheduleAlternativeSelect(coord, "missing")
    assert missing_sel.options == ["main"]
    assert missing_sel.current_option is None

    sel = NapperScheduleAlternativeSelect(coord, "baby-1")
    client.pick_schedule_alternative.side_effect = NapperApiError("bad alt")
    with pytest.raises(HomeAssistantError, match="Failed to select schedule"):
        await sel.async_select_option("two_naps")
    await coord.async_shutdown()


async def test_coordinator_errors_and_token_persistence(hass: HomeAssistant) -> None:
    client = make_mock_client()
    entry = make_config_entry()
    entry.add_to_hass(hass)

    # Default client creation path + user_id fallback
    with patch("custom_components.napper.coordinator.async_get_clientsession"):
        coord_default = NapperDataUpdateCoordinator(hass, entry)
        assert coord_default.user_id == "user-1"
        coord_default.client._tokens = None
        assert coord_default.user_id == "user-1"

    coord = NapperDataUpdateCoordinator(hass, entry, client=client)

    # Persist rotated tokens into config entry
    await coord._async_persist_tokens(
        TokenSet(
            id_token="new-id",
            refresh_token="new-ref",
            expires_at=9999999999,
            user_id="user-99",
        )
    )
    assert entry.data["id_token"] == "new-id"
    assert entry.data["user_id"] == "user-99"

    # Optional slow fetch error does not fail coordinator refresh
    client.get_sleep_patterns.side_effect = NapperApiError("non-fatal slow error")
    data = await coord._async_update_data()
    assert "baby-1" in data
    assert data["baby-1"].slow.sleep_patterns == {}

    # Auth error in slow fetch propagates -> ConfigEntryAuthFailed
    client.get_sleep_patterns.side_effect = NapperAuthError("expired")
    coord.mark_slow_stale()
    with pytest.raises(ConfigEntryAuthFailed):
        await coord._async_update_data()

    # General NapperError in fast fetch -> UpdateFailed
    client.get_sleep_patterns.side_effect = None
    client.get_logs_by_day.side_effect = NapperApiError("server down")
    with pytest.raises(UpdateFailed):
        await coord._async_update_data()
    await coord.async_shutdown()
    await coord_default.async_shutdown()
