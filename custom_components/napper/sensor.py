"""Sensor platform for Napper using declarative EntityDescriptions."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    UnitOfLength,
    UnitOfMass,
    UnitOfTemperature,
    UnitOfTime,
    UnitOfVolume,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import StateType

from . import NapperConfigEntry
from .const import SLEEP_STATES
from .coordinator import NapperDataUpdateCoordinator
from .entity import NapperEntity
from .state import BabySnapshot


@dataclass(frozen=True, kw_only=True)
class NapperSensorDescription(SensorEntityDescription):
    """Describe a Napper sensor entity."""

    value_fn: Callable[[BabySnapshot], StateType | datetime]
    attrs_fn: Callable[[BabySnapshot], dict[str, Any] | None] | None = None


def _latest_measurement_value(snap: BabySnapshot, key: str) -> float | None:
    for item in sorted(
        snap.slow.measurements,
        key=lambda m: str(m.get("dateOfMeasurement", "")),
        reverse=True,
    ):
        val = item.get(key)
        if val is not None and not isinstance(val, bool):
            try:
                return float(val)
            except TypeError, ValueError:
                continue
    return None


def _bedtime_routine_progress(snap: BabySnapshot) -> int | None:
    routine = next(
        (r for r in snap.slow.routines if r.get("type") == "BEDTIME"),
        None,
    )
    if not routine:
        return None
    configured = routine.get("items") or []
    if not configured:
        return 0
    log = next(
        (rl for rl in snap.slow.routine_logs_today if rl.get("type") == "BEDTIME"),
        None,
    )
    completed = len((log or {}).get("items") or [])
    return completed


def _next_nap_transition(snap: BabySnapshot) -> str | None:
    for tr in snap.slow.nap_transitions:
        if not tr.get("hasTransitioned", False):
            new_count = tr.get("newNapCount")
            min_date = tr.get("minStartDate")
            if new_count is not None:
                return f"{new_count}_naps" + (f" ({min_date})" if min_date else "")
    return None


def _sleep_patterns_stat(snap: BabySnapshot, field: str) -> float | None:
    stats = snap.slow.sleep_patterns.get("sleepStats")
    if isinstance(stats, dict) and stats.get(field) is not None:
        try:
            return round(float(stats[field]), 1)
        except TypeError, ValueError:
            return None
    return None


def _average_naps(snap: BabySnapshot) -> float | None:
    obj = snap.slow.sleep_patterns.get("numberOfNapsForBaby")
    if isinstance(obj, dict) and obj.get("average") is not None:
        try:
            return round(float(obj["average"]), 1)
        except TypeError, ValueError:
            return None
    return None


SENSORS: tuple[NapperSensorDescription, ...] = (
    # --- Core sleep state & schedule ---
    NapperSensorDescription(
        key="sleep_state",
        translation_key="sleep_state",
        device_class=SensorDeviceClass.ENUM,
        options=list(SLEEP_STATES),
        icon="mdi:baby-face-outline",
        value_fn=lambda s: s.sleep_state,
        attrs_fn=lambda s: {
            "day_mode": s.is_daymode,
            "open_nap_id": s.open_nap.id if s.open_nap else None,
            "open_night_waking_id": (
                s.open_night_waking.id if s.open_night_waking else None
            ),
        },
    ),
    NapperSensorDescription(
        key="current_sleep_start",
        translation_key="current_sleep_start",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:clock-start",
        value_fn=lambda s: s.current_sleep_start,
        attrs_fn=lambda s: (
            {
                "log_id": s.open_nap.id,
                "expected_duration_minutes": s.expected_nap_duration_minutes,
                "expected_end_time": (
                    s.expected_nap_end.isoformat() if s.expected_nap_end else None
                ),
                "paused": s.is_nap_paused,
            }
            if s.open_nap
            else None
        ),
    ),
    NapperSensorDescription(
        key="last_awake",
        translation_key="last_awake",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:sun-clock-outline",
        value_fn=lambda s: s.last_awake,
    ),
    NapperSensorDescription(
        key="next_nap",
        translation_key="next_nap",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:calendar-clock",
        value_fn=lambda s: s.next_nap.time if s.next_nap else None,
        attrs_fn=lambda s: (
            {
                "nap_number": s.next_nap.nap_number,
                "duration_minutes": s.next_nap.duration_minutes,
                "previous_wake_window_minutes": s.next_nap.previous_wake_window_minutes,
            }
            if s.next_nap
            else None
        ),
    ),
    NapperSensorDescription(
        key="next_nap_end",
        translation_key="next_nap_end",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:clock-end",
        value_fn=lambda s: s.expected_nap_end,
    ),
    NapperSensorDescription(
        key="next_nap_duration",
        translation_key="next_nap_duration",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        icon="mdi:timer-outline",
        value_fn=lambda s: s.expected_nap_duration_minutes,
    ),
    NapperSensorDescription(
        key="next_wake_window",
        translation_key="next_wake_window",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        icon="mdi:timer-sand",
        value_fn=lambda s: s.next_wake_window_minutes,
    ),
    NapperSensorDescription(
        key="next_bedtime",
        translation_key="next_bedtime",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:bed-clock",
        value_fn=lambda s: s.next_bedtime.time if s.next_bedtime else None,
    ),
    NapperSensorDescription(
        key="scheduled_wake_up",
        translation_key="scheduled_wake_up",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:weather-sunset-up",
        value_fn=lambda s: s.scheduled_wake_up.time if s.scheduled_wake_up else None,
    ),
    # --- Latest events ---
    NapperSensorDescription(
        key="last_wake_up",
        translation_key="last_wake_up",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:weather-sunny",
        value_fn=lambda s: s.last_wake_up.start if s.last_wake_up else None,
    ),
    NapperSensorDescription(
        key="last_bedtime",
        translation_key="last_bedtime",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:bed",
        value_fn=lambda s: s.last_bedtime.start if s.last_bedtime else None,
    ),
    NapperSensorDescription(
        key="last_nap",
        translation_key="last_nap",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:sleep",
        value_fn=lambda s: s.last_nap.start if s.last_nap else None,
        attrs_fn=lambda s: (
            {
                "log_id": s.last_nap.id,
                "end": s.last_nap.end.isoformat() if s.last_nap.end else None,
                "is_open": s.last_nap.is_open,
                "how_baby_slept": s.last_nap.how_baby_slept,
                "how_baby_woke": s.last_nap.how_baby_woke,
            }
            if s.last_nap
            else None
        ),
    ),
    NapperSensorDescription(
        key="last_night_waking",
        translation_key="last_night_waking",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:moon-waning-crescent",
        value_fn=lambda s: s.last_night_waking.start if s.last_night_waking else None,
        attrs_fn=lambda s: (
            {
                "log_id": s.last_night_waking.id,
                "end": (
                    s.last_night_waking.end.isoformat()
                    if s.last_night_waking.end
                    else None
                ),
                "is_open": s.last_night_waking.is_open,
            }
            if s.last_night_waking
            else None
        ),
    ),
    NapperSensorDescription(
        key="last_diaper",
        translation_key="last_diaper",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:human-baby-changing-table",
        value_fn=lambda s: s.last_diaper.start if s.last_diaper else None,
        attrs_fn=lambda s: (
            {
                "log_id": s.last_diaper.id,
                "diaper_content": s.last_diaper.diaper_content,
                "diaper_weight": s.last_diaper.diaper_weight,
            }
            if s.last_diaper
            else None
        ),
    ),
    NapperSensorDescription(
        key="last_diaper_content",
        translation_key="last_diaper_content",
        icon="mdi:water-outline",
        value_fn=lambda s: s.last_diaper.diaper_content if s.last_diaper else None,
    ),
    NapperSensorDescription(
        key="last_feeding",
        translation_key="last_feeding",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:baby-bottle-outline",
        value_fn=lambda s: s.last_feeding.start if s.last_feeding else None,
        attrs_fn=lambda s: (
            {
                "log_id": s.last_feeding.id,
                "category": s.last_feeding.category,
                "bottle_feeding_type": s.last_feeding.bottle_feeding_type,
                "feeding_amount": s.last_feeding.feeding_amount,
            }
            if s.last_feeding
            else None
        ),
    ),
    NapperSensorDescription(
        key="last_nursing",
        translation_key="last_nursing",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:mother-nurse",
        value_fn=lambda s: s.last_nursing.start if s.last_nursing else None,
        attrs_fn=lambda s: (
            {
                "log_id": s.last_nursing.id,
                "active_breast": s.last_nursing.active_breast,
                "breast_left_seconds": s.last_nursing.breast_left_seconds,
                "breast_right_seconds": s.last_nursing.breast_right_seconds,
                "is_open": s.last_nursing.is_open,
            }
            if s.last_nursing
            else None
        ),
    ),
    NapperSensorDescription(
        key="last_bottle",
        translation_key="last_bottle",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:baby-bottle",
        value_fn=lambda s: s.last_bottle.start if s.last_bottle else None,
        attrs_fn=lambda s: (
            {
                "log_id": s.last_bottle.id,
                "bottle_feeding_type": s.last_bottle.bottle_feeding_type,
                "feeding_amount": s.last_bottle.feeding_amount,
            }
            if s.last_bottle
            else None
        ),
    ),
    NapperSensorDescription(
        key="last_solids",
        translation_key="last_solids",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:food-apple-outline",
        value_fn=lambda s: s.last_solids.start if s.last_solids else None,
    ),
    NapperSensorDescription(
        key="last_pumping",
        translation_key="last_pumping",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:pump",
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.last_pumping.start if s.last_pumping else None,
        attrs_fn=lambda s: (
            {
                "log_id": s.last_pumping.id,
                "amount_pumped_left": s.last_pumping.amount_pumped_left,
                "amount_pumped_right": s.last_pumping.amount_pumped_right,
            }
            if s.last_pumping
            else None
        ),
    ),
    NapperSensorDescription(
        key="last_temperature",
        translation_key="last_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        icon="mdi:thermometer",
        value_fn=lambda s: (
            s.last_temperature.temperature if s.last_temperature else None
        ),
        attrs_fn=lambda s: (
            {
                "timestamp": (
                    s.last_temperature.start.isoformat()
                    if s.last_temperature.start
                    else None
                ),
                "previous_temperature": (
                    s.previous_temperature.temperature
                    if s.previous_temperature
                    else None
                ),
            }
            if s.last_temperature
            else None
        ),
    ),
    NapperSensorDescription(
        key="last_medicine",
        translation_key="last_medicine",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:pill",
        value_fn=lambda s: s.last_medicine.start if s.last_medicine else None,
        attrs_fn=lambda s: (
            {
                "log_id": s.last_medicine.id,
                "medicine_name": s.last_medicine.medicine_name,
            }
            if s.last_medicine
            else None
        ),
    ),
    # --- Daily totals ---
    NapperSensorDescription(
        key="today_day_sleep_minutes",
        translation_key="today_day_sleep_minutes",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        state_class=SensorStateClass.TOTAL,
        icon="mdi:clock-check-outline",
        value_fn=lambda s: s.today_day_sleep_minutes,
    ),
    NapperSensorDescription(
        key="today_naps_count",
        translation_key="today_naps_count",
        state_class=SensorStateClass.TOTAL,
        icon="mdi:counter",
        value_fn=lambda s: s.today_naps_count,
    ),
    NapperSensorDescription(
        key="today_night_wakings_count",
        translation_key="today_night_wakings_count",
        state_class=SensorStateClass.TOTAL,
        icon="mdi:weather-night-partly-cloudy",
        value_fn=lambda s: s.today_night_wakings_count,
    ),
    NapperSensorDescription(
        key="today_diapers_count",
        translation_key="today_diapers_count",
        state_class=SensorStateClass.TOTAL,
        icon="mdi:human-baby-changing-table",
        value_fn=lambda s: s.today_diapers_count,
    ),
    NapperSensorDescription(
        key="today_bottle_total",
        translation_key="today_bottle_total",
        device_class=SensorDeviceClass.VOLUME,
        native_unit_of_measurement=UnitOfVolume.MILLILITERS,
        state_class=SensorStateClass.TOTAL,
        icon="mdi:baby-bottle-outline",
        value_fn=lambda s: s.today_bottle_total,
        attrs_fn=lambda s: {
            "formula": s.today_bottle_formula,
            "breast_milk": s.today_bottle_breast_milk,
            "other": s.today_bottle_other,
        },
    ),
    # --- Secondary / per-type / slow-poll sensors (disabled by default) ---
    NapperSensorDescription(
        key="last_wet_diaper",
        translation_key="last_wet_diaper",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.last_wet_diaper.start if s.last_wet_diaper else None,
    ),
    NapperSensorDescription(
        key="last_dry_diaper",
        translation_key="last_dry_diaper",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.last_dry_diaper.start if s.last_dry_diaper else None,
    ),
    NapperSensorDescription(
        key="last_dirty_diaper",
        translation_key="last_dirty_diaper",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.last_dirty_diaper.start if s.last_dirty_diaper else None,
    ),
    NapperSensorDescription(
        key="last_mixed_diaper",
        translation_key="last_mixed_diaper",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.last_mixed_diaper.start if s.last_mixed_diaper else None,
    ),
    NapperSensorDescription(
        key="today_solids_total",
        translation_key="today_solids_total",
        state_class=SensorStateClass.TOTAL,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.today_solids_total,
    ),
    NapperSensorDescription(
        key="today_pumped_total",
        translation_key="today_pumped_total",
        device_class=SensorDeviceClass.VOLUME,
        native_unit_of_measurement=UnitOfVolume.MILLILITERS,
        state_class=SensorStateClass.TOTAL,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.today_pumped_total,
    ),
    NapperSensorDescription(
        key="latest_weight",
        translation_key="latest_weight",
        device_class=SensorDeviceClass.WEIGHT,
        native_unit_of_measurement=UnitOfMass.KILOGRAMS,
        entity_registry_enabled_default=False,
        value_fn=lambda s: _latest_measurement_value(s, "weight"),
    ),
    NapperSensorDescription(
        key="latest_height",
        translation_key="latest_height",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.CENTIMETERS,
        entity_registry_enabled_default=False,
        value_fn=lambda s: _latest_measurement_value(s, "height"),
    ),
    NapperSensorDescription(
        key="latest_head_circumference",
        translation_key="latest_head_circumference",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.CENTIMETERS,
        entity_registry_enabled_default=False,
        value_fn=lambda s: _latest_measurement_value(s, "headCircumference"),
    ),
    NapperSensorDescription(
        key="bedtime_routine_progress",
        translation_key="bedtime_routine_progress",
        icon="mdi:playlist-check",
        entity_registry_enabled_default=False,
        value_fn=_bedtime_routine_progress,
    ),
    NapperSensorDescription(
        key="average_day_sleep",
        translation_key="average_day_sleep",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        entity_registry_enabled_default=False,
        value_fn=lambda s: _sleep_patterns_stat(s, "averageDaySleep"),
    ),
    NapperSensorDescription(
        key="average_night_sleep",
        translation_key="average_night_sleep",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        entity_registry_enabled_default=False,
        value_fn=lambda s: _sleep_patterns_stat(s, "averageNightSleep"),
    ),
    NapperSensorDescription(
        key="average_naps_per_day",
        translation_key="average_naps_per_day",
        entity_registry_enabled_default=False,
        value_fn=_average_naps,
    ),
    NapperSensorDescription(
        key="next_nap_transition",
        translation_key="next_nap_transition",
        icon="mdi:transition",
        entity_registry_enabled_default=False,
        value_fn=_next_nap_transition,
    ),
    NapperSensorDescription(
        key="sleep_cues",
        translation_key="sleep_cues",
        icon="mdi:eye-outline",
        entity_registry_enabled_default=False,
        value_fn=lambda s: ", ".join(s.slow.sleep_cues) if s.slow.sleep_cues else None,
        attrs_fn=lambda s: {"cues": list(s.slow.sleep_cues)},
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NapperConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Napper sensors for all babies."""
    coordinator = entry.runtime_data
    entities = [
        NapperSensor(coordinator, baby_id, description)
        for baby_id in coordinator.data
        for description in SENSORS
    ]
    async_add_entities(entities)


class NapperSensor(NapperEntity, SensorEntity):
    """Sensor representing a Napper metric or timestamp."""

    entity_description: NapperSensorDescription

    def __init__(
        self,
        coordinator: NapperDataUpdateCoordinator,
        baby_id: str,
        description: NapperSensorDescription,
    ) -> None:
        super().__init__(coordinator, baby_id, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> StateType | datetime:
        snap = self.snapshot
        return self.entity_description.value_fn(snap) if snap else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        snap = self.snapshot
        if snap is None or self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(snap)
