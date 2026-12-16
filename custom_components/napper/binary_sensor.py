"""Binary sensor platform for Napper."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import NapperConfigEntry
from .coordinator import NapperDataUpdateCoordinator
from .entity import NapperEntity
from .state import BabySnapshot


@dataclass(frozen=True, kw_only=True)
class NapperBinarySensorDescription(BinarySensorEntityDescription):
    """Describe a Napper binary sensor."""

    is_on_fn: Callable[[BabySnapshot], bool]
    attrs_fn: Callable[[BabySnapshot], dict[str, Any] | None] | None = None


def _sleeping_attrs(s: BabySnapshot) -> dict[str, Any]:
    attrs: dict[str, Any] = {
        "sleep_state": s.sleep_state,
        "day_mode": s.is_daymode,
    }
    if s.current_sleep_start is not None:
        attrs["sleep_started_at"] = s.current_sleep_start.isoformat()
    if s.open_nap is not None:
        attrs["nap_log_id"] = s.open_nap.id
    return attrs


def _nursing_attrs(s: BabySnapshot) -> dict[str, Any] | None:
    if s.open_nursing is None:
        return None
    return {
        "log_id": s.open_nursing.id,
        "start": s.open_nursing.start.isoformat() if s.open_nursing.start else None,
        "active_breast": s.open_nursing.active_breast,
        "breast_left_seconds": s.open_nursing.breast_left_seconds,
        "breast_right_seconds": s.open_nursing.breast_right_seconds,
        "paused": s.open_nursing.has_open_pause,
    }


def _night_waking_attrs(s: BabySnapshot) -> dict[str, Any] | None:
    if s.open_night_waking is None:
        return None
    return {
        "log_id": s.open_night_waking.id,
        "start": (
            s.open_night_waking.start.isoformat() if s.open_night_waking.start else None
        ),
    }


BINARY_SENSORS: tuple[NapperBinarySensorDescription, ...] = (
    NapperBinarySensorDescription(
        key="sleeping",
        translation_key="sleeping",
        icon="mdi:sleep",
        is_on_fn=lambda s: s.is_asleep,
        attrs_fn=_sleeping_attrs,
    ),
    NapperBinarySensorDescription(
        key="night_sleeping",
        translation_key="night_sleeping",
        icon="mdi:weather-night",
        is_on_fn=lambda s: s.is_asleep_for_night and s.open_night_waking is None,
    ),
    NapperBinarySensorDescription(
        key="day_mode",
        translation_key="day_mode",
        icon="mdi:weather-sunny",
        is_on_fn=lambda s: s.is_daymode,
    ),
    NapperBinarySensorDescription(
        key="napping",
        translation_key="napping",
        icon="mdi:power-sleep",
        is_on_fn=lambda s: s.is_napping,
    ),
    NapperBinarySensorDescription(
        key="nap_paused",
        translation_key="nap_paused",
        icon="mdi:pause-circle-outline",
        is_on_fn=lambda s: s.is_nap_paused,
    ),
    NapperBinarySensorDescription(
        key="night_waking",
        translation_key="night_waking",
        icon="mdi:moon-waning-crescent",
        is_on_fn=lambda s: s.open_night_waking is not None,
        attrs_fn=_night_waking_attrs,
    ),
    NapperBinarySensorDescription(
        key="nursing",
        translation_key="nursing",
        icon="mdi:mother-nurse",
        is_on_fn=lambda s: s.open_nursing is not None,
        attrs_fn=_nursing_attrs,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NapperConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Napper binary sensors for all babies in the account."""
    coordinator = entry.runtime_data
    entities = [
        NapperBinarySensor(coordinator, baby_id, description)
        for baby_id in coordinator.data
        for description in BINARY_SENSORS
    ]
    async_add_entities(entities)


class NapperBinarySensor(NapperEntity, BinarySensorEntity):
    """Binary sensor representing a live Napper baby state."""

    entity_description: NapperBinarySensorDescription

    def __init__(
        self,
        coordinator: NapperDataUpdateCoordinator,
        baby_id: str,
        description: NapperBinarySensorDescription,
    ) -> None:
        super().__init__(coordinator, baby_id, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        snap = self.snapshot
        return self.entity_description.is_on_fn(snap) if snap else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        snap = self.snapshot
        if snap is None or self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(snap)
