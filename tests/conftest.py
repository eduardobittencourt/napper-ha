"""Shared fixtures for napper-ha tests (100% synthetic sanitized data)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.napper.api import (
    Baby,
    BabyStatus,
    LogEntry,
    LogsByDay,
    ScheduleAlternative,
    ScheduleItem,
    TokenSet,
)
from custom_components.napper.const import (
    CONF_DEVICE_ID,
    CONF_EMAIL,
    CONF_ID_TOKEN,
    CONF_REFRESH_TOKEN,
    CONF_TOKEN_EXPIRY,
    CONF_USER_ID,
    DOMAIN,
)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: Any) -> None:
    """Enable loading custom_components/napper in HA test harness."""


def make_baby(
    baby_id: str = "baby-1", name: str = "Maya", *, is_owner: bool = False
) -> Baby:
    """Build a synthetic Baby instance."""
    return Baby(
        id=baby_id,
        name=name,
        gender="GIRL",
        birthday=datetime(2026, 3, 1, tzinfo=UTC),
        is_owner=is_owner,
        is_nursing=True,
        use_autopilot=True,
        selected_num_of_naps=2,
        premium_entitlement="premium",
    )


def make_config_entry(
    *,
    entry_id: str = "entry-1",
    email: str = "parent@example.com",
    user_id: str = "user-1",
    options: dict[str, Any] | None = None,
) -> MockConfigEntry:
    """Create a MockConfigEntry with synthetic tokens."""
    return MockConfigEntry(
        domain=DOMAIN,
        entry_id=entry_id,
        unique_id=user_id,
        title="Napper (Maya)",
        data={
            CONF_EMAIL: email,
            CONF_USER_ID: user_id,
            CONF_DEVICE_ID: "00000000-0000-4000-8000-000000000001",
            CONF_ID_TOKEN: "fake-id-token",
            CONF_REFRESH_TOKEN: "fake-refresh-token",
            CONF_TOKEN_EXPIRY: int(
                (datetime.now(UTC) + timedelta(days=20)).timestamp()
            ),
        },
        options=options or {},
    )


def make_mock_client(
    *,
    babies: list[Baby] | None = None,
    logs_by_day: LogsByDay | None = None,
    schedule: list[ScheduleItem] | None = None,
    statuses: list[BabyStatus] | None = None,
    alternatives: list[ScheduleAlternative] | None = None,
) -> AsyncMock:
    """Create a fully mocked NapperClient returning synthetic v6.89.0 data."""
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    client = AsyncMock()
    client.tokens = TokenSet(
        id_token="fake-id-token",
        refresh_token="fake-refresh-token",
        expires_at=int((now + timedelta(days=20)).timestamp()),
        user_id="user-1",
    )
    client.device_id = "00000000-0000-4000-8000-000000000001"
    client.get_babies.return_value = babies if babies is not None else [make_baby()]

    default_logs = logs_by_day or LogsByDay(
        logs=[
            LogEntry(
                id="LOG_2026-12-16_WOKE_UP",
                category="WOKE_UP",
                start=now - timedelta(hours=5),
                end=now - timedelta(hours=5),
                is_open=False,
            ),
            LogEntry(
                id="LOG_diaper-1_CHANGED_DIAPER",
                category="CHANGED_DIAPER",
                start=now - timedelta(hours=2),
                end=now - timedelta(hours=2),
                diaper_content="DIRTY",
                diaper_weight=55.0,
                comment="normal",
            ),
            LogEntry(
                id="LOG_bottle-1_BOTTLE",
                category="BOTTLE",
                start=now - timedelta(hours=1),
                end=now - timedelta(hours=1),
                bottle_feeding_type="FORMULA",
                feeding_amount=150.0,
            ),
            LogEntry(
                id="LOG_med-1_MEDICINE",
                category="MEDICINE",
                start=now - timedelta(minutes=30),
                end=now - timedelta(minutes=30),
                medicine_name="Vitamin D",
            ),
            LogEntry(
                id="LOG_temp-1_TEMPERATURE",
                category="TEMPERATURE",
                start=now - timedelta(minutes=20),
                end=now - timedelta(minutes=20),
                temperature=36.7,
            ),
        ],
        logs_previous_day=[],
        bedtime_previous_day=LogEntry(
            id="LOG_2026-12-15_BED_TIME",
            category="BED_TIME",
            start=now - timedelta(hours=16),
            end=now - timedelta(hours=16),
        ),
    )
    client.get_logs_by_day.return_value = default_logs
    default_schedule = (
        schedule
        if schedule is not None
        else [
            ScheduleItem(
                type="NAP",
                time=now + timedelta(hours=1),
                duration_minutes=60,
                nap_number=1,
                completed=False,
                previous_wake_window_minutes=150,
            ),
            ScheduleItem(
                type="BED_TIME",
                time=now + timedelta(hours=7),
                completed=False,
            ),
        ]
    )
    client.get_today.return_value = (default_logs.logs, default_schedule)
    client.get_predicted_schedule.return_value = default_schedule
    client.get_statuses.return_value = (
        statuses
        if statuses is not None
        else [BabyStatus(id="st-1", category="TEETHING", start=now - timedelta(days=1))]
    )
    client.get_schedule_alternatives.return_value = (
        alternatives
        if alternatives is not None
        else [
            ScheduleAlternative(
                type="main",
                items=[ScheduleItem(type="NAP", time=now + timedelta(hours=1))],
            ),
            ScheduleAlternative(
                type="two_naps",
                items=[
                    ScheduleItem(type="NAP", time=now + timedelta(hours=1)),
                    ScheduleItem(type="NAP", time=now + timedelta(hours=4)),
                ],
            ),
        ]
    )
    client.get_sleep_patterns.return_value = {
        "sleepStats": {"averageDaySleep": 145.5, "averageNightSleep": 660},
        "numberOfNapsForBaby": {"average": 2.0, "numberOfObservations": 14},
    }
    client.get_sleep_stats.return_value = []
    client.get_nap_transitions.return_value = [
        {
            "hasTransitioned": False,
            "newNapCount": 1,
            "minStartDate": "2027-04-01",
        }
    ]
    client.get_measurements.return_value = [
        {
            "dateOfMeasurement": "2026-12-10",
            "weight": 8.4,
            "height": 71.2,
            "headCircumference": 44.5,
        }
    ]
    client.get_sleep_cues.return_value = ["RUBBING_EYES", "YAWNING"]
    client.get_routines.return_value = [
        {"type": "BEDTIME", "items": [{"type": "BATH"}, {"type": "READING"}]}
    ]
    client.get_routine_logs.return_value = [
        {"type": "BEDTIME", "items": [{"type": "BATH", "completedAt": now.isoformat()}]}
    ]
    client.get_logs_summary.return_value = {"numOfLogs": 42}
    client.get_logs_between_days.return_value = default_logs.logs
    client.put_log.return_value = []
    return client
