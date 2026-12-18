"""End-to-end integration, entity, diagnostics, and 1:1 service tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.napper.api import LogEntry, LogsByDay, Pause
from custom_components.napper.const import DOMAIN
from custom_components.napper.diagnostics import async_get_config_entry_diagnostics

from .conftest import make_baby, make_config_entry, make_mock_client


async def _setup_integration(hass: HomeAssistant, mock_client: object) -> object:
    entry = make_config_entry()
    entry.add_to_hass(hass)
    with patch(
        "custom_components.napper.coordinator.NapperClient",
        return_value=mock_client,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


async def test_setup_entities_switch_select_and_diagnostics(
    hass: HomeAssistant,
) -> None:
    client = make_mock_client()
    entry = await _setup_integration(hass, client)

    # Core binary sensors & sensors present
    assert hass.states.get("binary_sensor.maya_sleeping").state == "off"
    assert hass.states.get("binary_sensor.maya_day_mode").state == "on"
    assert hass.states.get("sensor.maya_sleep_state").state == "awake"
    assert hass.states.get("sensor.maya_last_diaper_content").state == "DIRTY"
    assert hass.states.get("sensor.maya_today_bottle_total").state == "150.0"
    assert hass.states.get("sensor.maya_next_wake_window").state == "150"
    assert hass.states.get("sensor.maya_last_temperature").state == "36.7"
    assert (
        hass.states.get("sensor.maya_last_medicine").attributes["medicine_name"]
        == "Vitamin D"
    )

    # Status switches enabled by default
    assert hass.states.get("switch.maya_status_teething").state == "on"
    assert hass.states.get("switch.maya_status_fever").state == "off"

    # Toggle fever on and teething off
    await hass.services.async_call(
        "switch",
        "turn_on",
        {"entity_id": "switch.maya_status_fever"},
        blocking=True,
    )
    client.put_status.assert_awaited_once()
    assert client.put_status.call_args.kwargs["category"] == "FEVER"

    await hass.services.async_call(
        "switch",
        "turn_off",
        {"entity_id": "switch.maya_status_teething"},
        blocking=True,
    )
    client.delete_status.assert_awaited_once_with("baby-1", "TEETHING", "st-1")

    # Schedule alternative select
    sel_state = hass.states.get("select.maya_schedule_alternative")
    assert sel_state is not None
    assert sel_state.state == "main"
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.maya_schedule_alternative", "option": "two_naps"},
        blocking=True,
    )
    client.pick_schedule_alternative.assert_awaited_once()

    # Shortcut buttons registered but disabled by default
    ent_reg = er.async_get(hass)
    btn_entry = ent_reg.async_get("button.maya_start_nap")
    assert btn_entry is not None
    assert btn_entry.disabled_by == er.RegistryEntryDisabler.INTEGRATION

    # Diagnostics redact sensitive fields
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["entry"]["id_token"] == "**REDACTED**"
    assert diag["entry"]["refresh_token"] == "**REDACTED**"
    assert diag["entry"]["email"] == "**REDACTED**"
    assert diag["babies_count"] == 1
    assert "Maya" not in str(diag)

    # Unload removes services when last entry unloads
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert not hass.services.has_service(DOMAIN, "start_nap")


async def test_services_nap_pause_resume_end_and_error_guards(
    hass: HomeAssistant,
) -> None:
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    client = make_mock_client()
    await _setup_integration(hass, client)

    # end_nap when no open nap MUST raise (never silently log WOKE_UP)
    with pytest.raises(HomeAssistantError, match="No open NAP"):
        await hass.services.async_call(DOMAIN, "end_nap", {}, blocking=True)
    client.put_log.assert_not_awaited()

    # start_nap
    resp = await hass.services.async_call(
        DOMAIN,
        "start_nap",
        {
            "timestamp": now.isoformat(),
            "how_baby_slept": "IN_BED",
            "time_to_fall_asleep": "QUICK",
            "comment": "calm & sleepy",
        },
        blocking=True,
        return_response=True,
    )
    assert resp["success"] is True
    saved: LogEntry = client.put_log.call_args.args[1]
    assert saved.category == "NAP"
    assert saved.is_open is True
    assert saved.how_baby_slept == "IN_BED"
    assert saved.time_to_fall_asleep == "QUICK"

    # Simulate open nap returned on refresh -> pause -> resume -> end
    open_nap = LogEntry(
        id="LOG_open_NAP",
        category="NAP",
        start=now,
        end=now,
        is_open=True,
    )
    client.get_logs_by_day.return_value = LogsByDay(logs=[open_nap])
    await hass.services.async_call(
        DOMAIN,
        "pause_nap",
        {"timestamp": (now + timedelta(minutes=10)).isoformat()},
        blocking=True,
    )
    # Refresh coordinator with open nap -> pause -> resume -> end
    paused_nap = LogEntry(
        id="LOG_open_NAP",
        category="NAP",
        start=now,
        end=now,
        is_open=True,
        pauses=[Pause(start=now + timedelta(minutes=10), end=None)],
    )
    client.get_logs_by_day.return_value = LogsByDay(logs=[paused_nap])
    await hass.services.async_call(
        DOMAIN,
        "resume_nap",
        {"timestamp": (now + timedelta(minutes=15)).isoformat()},
        blocking=True,
    )
    resumed: LogEntry = client.put_log.call_args.args[1]
    assert not resumed.has_open_pause

    client.get_logs_by_day.return_value = LogsByDay(logs=[open_nap])
    await hass.services.async_call(
        DOMAIN,
        "end_nap",
        {
            "timestamp": (now + timedelta(minutes=45)).isoformat(),
            "how_baby_woke": "WOKE_UP_NATURALLY",
            "baby_mood_on_wake_up": "GOOD",
        },
        blocking=True,
    )
    closed: LogEntry = client.put_log.call_args.args[1]
    assert closed.is_open is False
    assert closed.how_baby_woke == "WOKE_UP_NATURALLY"
    assert closed.baby_mood_on_wake_up == "GOOD"


async def test_services_feeding_diaper_health_and_extras(hass: HomeAssistant) -> None:
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    client = make_mock_client()
    await _setup_integration(hass, client)

    # Diaper POOP alias maps to DIRTY + weight
    await hass.services.async_call(
        DOMAIN,
        "log_diaper",
        {"content": "POOP", "weight": 62.5, "comment": "heavy"},
        blocking=True,
    )
    diaper_log: LogEntry = client.put_log.call_args.args[1]
    assert diaper_log.diaper_content == "DIRTY"
    assert diaper_log.diaper_weight == 62.5

    # Bottle OTHER type
    await hass.services.async_call(
        DOMAIN,
        "log_bottle",
        {"bottle_feeding_type": "OTHER", "amount": 90},
        blocking=True,
    )
    bottle_log: LogEntry = client.put_log.call_args.args[1]
    assert bottle_log.bottle_feeding_type == "OTHER"
    assert bottle_log.feeding_amount == 90.0

    # Medicine with medicine_name
    await hass.services.async_call(
        DOMAIN,
        "log_medicine",
        {"medicine_name": "Paracetamol", "comment": "5 drops"},
        blocking=True,
    )
    med_log: LogEntry = client.put_log.call_args.args[1]
    assert med_log.medicine_name == "Paracetamol"

    # Nursing completed converts minutes -> seconds on wire
    await hass.services.async_call(
        DOMAIN,
        "log_nursing",
        {
            "start": now.isoformat(),
            "end": (now + timedelta(minutes=15)).isoformat(),
            "left_minutes": 8,
            "right_minutes": 7,
        },
        blocking=True,
    )
    nurs_log: LogEntry = client.put_log.call_args.args[1]
    assert nurs_log.breast_left_seconds == 480
    assert nurs_log.breast_right_seconds == 420

    # get_logs with date range calls /logs-between-days
    res = await hass.services.async_call(
        DOMAIN,
        "get_logs",
        {"start_date": "2026-12-10", "end_date": "2026-12-16", "category": "BOTTLE"},
        blocking=True,
        return_response=True,
    )
    client.get_logs_between_days.assert_awaited_once()
    assert res["count"] == 1

    # Growth measurement + sleep cues + bedtime routine toggle + delete_log cascade
    await hass.services.async_call(
        DOMAIN,
        "log_measurement",
        {"date": "2026-12-16", "weight": 8.6, "height": 72.0},
        blocking=True,
    )
    client.put_measurement.assert_awaited_once()

    await hass.services.async_call(
        DOMAIN,
        "set_sleep_cues",
        {"cues": ["YAWNING", "RUBBING_EYES"]},
        blocking=True,
    )
    client.put_sleep_cues.assert_awaited_once_with(
        "baby-1", ["YAWNING", "RUBBING_EYES"]
    )

    await hass.services.async_call(
        DOMAIN,
        "toggle_bedtime_routine_item",
        {"item_type": "READING"},
        blocking=True,
    )
    client.put_routine_log.assert_awaited_once()

    await hass.services.async_call(
        DOMAIN,
        "delete_log",
        {"log_id": "LOG_2026-12-15_BED_TIME", "cascade_night_wakings": True},
        blocking=True,
    )
    client.delete_log.assert_awaited_once_with(
        "baby-1", "LOG_2026-12-15_BED_TIME", cascade_night_wakings=True
    )


async def test_multi_baby_requires_explicit_target(hass: HomeAssistant) -> None:
    client = make_mock_client(
        babies=[make_baby("baby-1", "Maya"), make_baby("baby-2", "Noah")]
    )
    entry = await _setup_integration(hass, client)

    with pytest.raises(HomeAssistantError, match="Multiple babies"):
        await hass.services.async_call(DOMAIN, "log_wake_up", {}, blocking=True)

    dev_reg = dr.async_get(hass)
    device = dev_reg.async_get_device_by_identifier((DOMAIN, "baby-2"), entry.entry_id)
    assert device is not None
    await hass.services.async_call(
        DOMAIN,
        "log_wake_up",
        {"device_id": device.id},
        blocking=True,
    )
    assert client.put_log.call_args.args[0] == "baby-2"


async def test_nursing_night_waking_and_update_services(hass: HomeAssistant) -> None:
    now = datetime(2026, 12, 16, 2, 0, tzinfo=UTC)
    client = make_mock_client()
    await _setup_integration(hass, client)

    # Start -> switch -> pause -> resume -> end nursing
    await hass.services.async_call(
        DOMAIN,
        "start_nursing",
        {"breast": "LEFT", "timestamp": now.isoformat()},
        blocking=True,
    )
    open_nursing = LogEntry(
        id="LOG_nurs_NURSING",
        category="NURSING",
        start=now,
        end=now,
        is_open=True,
        active_breast="LEFT",
        breast_left_seconds=0,
        breast_right_seconds=0,
    )
    client.get_logs_by_day.return_value = LogsByDay(logs=[open_nursing])
    await hass.services.async_call(
        DOMAIN,
        "switch_nursing_breast",
        {"timestamp": (now + timedelta(minutes=5)).isoformat()},
        blocking=True,
    )
    switched: LogEntry = client.put_log.call_args.args[1]
    assert switched.active_breast == "RIGHT"
    assert switched.breast_left_seconds == 300

    client.get_logs_by_day.return_value = LogsByDay(logs=[switched])
    await hass.services.async_call(
        DOMAIN,
        "pause_nursing",
        {"timestamp": (now + timedelta(minutes=7)).isoformat()},
        blocking=True,
    )
    paused: LogEntry = client.put_log.call_args.args[1]
    assert paused.has_open_pause

    client.get_logs_by_day.return_value = LogsByDay(logs=[paused])
    await hass.services.async_call(
        DOMAIN,
        "resume_nursing",
        {"timestamp": (now + timedelta(minutes=8)).isoformat()},
        blocking=True,
    )
    resumed: LogEntry = client.put_log.call_args.args[1]
    assert not resumed.has_open_pause

    client.get_logs_by_day.return_value = LogsByDay(logs=[resumed])
    await hass.services.async_call(
        DOMAIN,
        "end_nursing",
        {"timestamp": (now + timedelta(minutes=10)).isoformat()},
        blocking=True,
    )
    ended: LogEntry = client.put_log.call_args.args[1]
    assert ended.is_open is False

    # Night waking start -> end + completed span
    await hass.services.async_call(
        DOMAIN,
        "start_night_waking",
        {"timestamp": now.isoformat()},
        blocking=True,
    )
    open_nw = LogEntry(
        id="LOG_nw_NIGHT_WAKING",
        category="NIGHT_WAKING",
        start=now,
        end=now,
        is_open=True,
    )
    client.get_logs_by_day.return_value = LogsByDay(logs=[open_nw])
    await hass.services.async_call(
        DOMAIN,
        "end_night_waking",
        {"timestamp": (now + timedelta(minutes=20)).isoformat()},
        blocking=True,
    )
    closed_nw: LogEntry = client.put_log.call_args.args[1]
    assert closed_nw.is_open is False

    # Post-midnight bedtime + skip_nap + update_log + status services
    await hass.services.async_call(
        DOMAIN,
        "log_bedtime",
        {"timestamp": "2026-12-16T00:30:00-03:00"},
        blocking=True,
    )
    bt: LogEntry = client.put_log.call_args.args[1]
    assert bt.id == "LOG_2026-12-15_BED_TIME"

    await hass.services.async_call(DOMAIN, "skip_nap", {}, blocking=True)
    skipped: LogEntry = client.put_log.call_args.args[1]
    assert skipped.skipped is True

    client.get_logs_by_day.return_value = LogsByDay(logs=[closed_nw])
    await hass.services.async_call(
        DOMAIN,
        "update_log",
        {"log_id": "LOG_nw_NIGHT_WAKING", "comment": "settled quickly"},
        blocking=True,
    )
    assert client.put_log.call_args.args[1].comment == "settled quickly"


async def test_remaining_services_and_error_guards(hass: HomeAssistant) -> None:
    from custom_components.napper.api import NapperApiError

    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    client = make_mock_client()
    await _setup_integration(hass, client)

    # log_nap & log_night_waking completed spans
    await hass.services.async_call(
        DOMAIN,
        "log_nap",
        {
            "start": (now - timedelta(hours=1)).isoformat(),
            "end": now.isoformat(),
            "comment": "good nap",
        },
        blocking=True,
    )
    await hass.services.async_call(
        DOMAIN,
        "log_night_waking",
        {
            "start": (now - timedelta(minutes=30)).isoformat(),
            "end": now.isoformat(),
            "comment": "brief",
        },
        blocking=True,
    )

    # log_solids, log_pumping, log_temperature
    await hass.services.async_call(
        DOMAIN,
        "log_solids",
        {"amount": 75, "comment": "banana"},
        blocking=True,
    )
    await hass.services.async_call(
        DOMAIN,
        "log_pumping",
        {"amount_left": 50, "amount_right": 45, "comment": "morning"},
        blocking=True,
    )
    await hass.services.async_call(
        DOMAIN,
        "log_temperature",
        {"temperature": 36.8, "comment": "normal"},
        blocking=True,
    )

    # set_baby_status, clear_baby_status (auto-resolve & missing error)
    await hass.services.async_call(
        DOMAIN,
        "set_baby_status",
        {
            "category": "TRAVELING",
            "start": now.isoformat(),
            "end": (now + timedelta(days=1)).isoformat(),
        },
        blocking=True,
    )
    client.put_status.assert_awaited()

    await hass.services.async_call(
        DOMAIN,
        "clear_baby_status",
        {"category": "TEETHING"},
        blocking=True,
    )
    client.delete_status.assert_awaited_with("baby-1", "TEETHING", "st-1")

    with pytest.raises(HomeAssistantError, match="No active FEVER"):
        await hass.services.async_call(
            DOMAIN,
            "clear_baby_status",
            {"category": "FEVER"},
            blocking=True,
        )

    # delete_measurement + log_measurement without metrics raises
    await hass.services.async_call(
        DOMAIN,
        "delete_measurement",
        {"date": "2026-12-10"},
        blocking=True,
    )
    client.delete_measurement.assert_awaited_with("baby-1", "2026-12-10")

    with pytest.raises(HomeAssistantError, match="Provide at least one"):
        await hass.services.async_call(
            DOMAIN,
            "log_measurement",
            {"date": "2026-12-16"},
            blocking=True,
        )

    # toggle_bedtime_routine_item uncheck branch (BATH is already completed)
    res_toggle = await hass.services.async_call(
        DOMAIN,
        "toggle_bedtime_routine_item",
        {"item_type": "BATH"},
        blocking=True,
        return_response=True,
    )
    assert res_toggle["completed"] is False

    # get_logs without dates uses cached recent logs
    res_recent = await hass.services.async_call(
        DOMAIN,
        "get_logs",
        {},
        blocking=True,
        return_response=True,
    )
    assert res_recent["count"] >= 1

    # update_log all fields + not found + end < start
    await hass.services.async_call(
        DOMAIN,
        "update_log",
        {
            "log_id": "LOG_diaper-1_CHANGED_DIAPER",
            "start": (now - timedelta(hours=2)).isoformat(),
            "end": (now - timedelta(hours=1)).isoformat(),
            "comment": "updated",
            "is_open": False,
            "medicine_name": "Med",
            "diaper_content": "POOP",
            "diaper_weight": 50.0,
            "amount": 100.0,
            "temperature": 36.6,
        },
        blocking=True,
    )
    with pytest.raises(HomeAssistantError, match="not found"):
        await hass.services.async_call(
            DOMAIN,
            "update_log",
            {"log_id": "LOG_missing_NAP", "comment": "nope"},
            blocking=True,
        )
    bad_update_payload = {
        "log_id": "LOG_diaper-1_CHANGED_DIAPER",
        "start": now.isoformat(),
        "end": (now - timedelta(hours=1)).isoformat(),
    }
    with pytest.raises(HomeAssistantError, match="earlier than start"):
        await hass.services.async_call(
            DOMAIN,
            "update_log",
            bad_update_payload,
            blocking=True,
        )

    # Invalid timestamp & unknown device/baby guards
    with pytest.raises(HomeAssistantError, match="Invalid ISO-8601 timestamp"):
        await hass.services.async_call(
            DOMAIN,
            "log_solids",
            {"timestamp": "not-a-timestamp"},
            blocking=True,
        )
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            "log_solids",
            {"baby_id": "nonexistent-baby"},
            blocking=True,
        )

    # API error propagation across write services
    client.delete_log.side_effect = NapperApiError("delete failed")
    with pytest.raises(HomeAssistantError, match="Failed to delete"):
        await hass.services.async_call(
            DOMAIN,
            "delete_log",
            {"log_id": "LOG_1_NAP"},
            blocking=True,
        )
    client.get_logs_between_days.side_effect = NapperApiError("fetch failed")
    with pytest.raises(HomeAssistantError, match="Failed to fetch logs"):
        await hass.services.async_call(
            DOMAIN,
            "get_logs",
            {"start_date": "2026-12-10"},
            blocking=True,
            return_response=True,
        )
    client.put_measurement.side_effect = NapperApiError("meas failed")
    with pytest.raises(HomeAssistantError, match="Failed to save measurement"):
        await hass.services.async_call(
            DOMAIN,
            "log_measurement",
            {"weight": 8.5},
            blocking=True,
        )
    client.delete_measurement.side_effect = NapperApiError("del meas failed")
    with pytest.raises(HomeAssistantError, match="Failed to delete measurement"):
        await hass.services.async_call(
            DOMAIN,
            "delete_measurement",
            {"date": "2026-12-10"},
            blocking=True,
        )
    client.put_sleep_cues.side_effect = NapperApiError("cues failed")
    with pytest.raises(HomeAssistantError, match="Failed to update sleep cues"):
        await hass.services.async_call(
            DOMAIN,
            "set_sleep_cues",
            {"cues": ["YAWNING"]},
            blocking=True,
        )
    client.put_status.side_effect = NapperApiError("status failed")
    with pytest.raises(HomeAssistantError, match="Failed to save baby status"):
        await hass.services.async_call(
            DOMAIN,
            "set_baby_status",
            {"category": "FEVER"},
            blocking=True,
        )
    client.delete_status.side_effect = NapperApiError("clear failed")
    with pytest.raises(HomeAssistantError, match="Failed to clear baby status"):
        await hass.services.async_call(
            DOMAIN,
            "clear_baby_status",
            {"category": "TEETHING"},
            blocking=True,
        )
    client.put_routine_log.side_effect = NapperApiError("routine failed")
    with pytest.raises(HomeAssistantError, match="Failed to update bedtime routine"):
        await hass.services.async_call(
            DOMAIN,
            "toggle_bedtime_routine_item",
            {"item_type": "READING"},
            blocking=True,
        )
