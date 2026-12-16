"""Button platform for optional 1-click Napper sleep shortcuts (disabled by default)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import NapperConfigEntry
from .coordinator import NapperDataUpdateCoordinator
from .entity import NapperEntity
from .services import (
    async_end_nap,
    async_end_night_waking,
    async_log_bedtime,
    async_log_wake_up,
    async_pause_nap,
    async_resume_nap,
    async_skip_nap,
    async_start_nap,
    async_start_night_waking,
)
from .state import BabySnapshot


@dataclass(frozen=True, kw_only=True)
class NapperButtonDescription(ButtonEntityDescription):
    """Describe a 1-click Napper shortcut button."""

    press_fn: Callable[
        [NapperDataUpdateCoordinator, str, BabySnapshot], Awaitable[None]
    ]


async def _press_start_nap(
    coord: NapperDataUpdateCoordinator, baby_id: str, snap: BabySnapshot
) -> None:
    await async_start_nap(coord, baby_id)


async def _press_pause_resume_nap(
    coord: NapperDataUpdateCoordinator, baby_id: str, snap: BabySnapshot
) -> None:
    if snap.is_nap_paused:
        await async_resume_nap(coord, baby_id, snap)
    else:
        await async_pause_nap(coord, baby_id, snap)


async def _press_end_nap(
    coord: NapperDataUpdateCoordinator, baby_id: str, snap: BabySnapshot
) -> None:
    await async_end_nap(coord, baby_id, snap)


async def _press_skip_nap(
    coord: NapperDataUpdateCoordinator, baby_id: str, snap: BabySnapshot
) -> None:
    await async_skip_nap(coord, baby_id, snap)


async def _press_log_wake_up(
    coord: NapperDataUpdateCoordinator, baby_id: str, snap: BabySnapshot
) -> None:
    await async_log_wake_up(coord, baby_id)


async def _press_log_bedtime(
    coord: NapperDataUpdateCoordinator, baby_id: str, snap: BabySnapshot
) -> None:
    await async_log_bedtime(coord, baby_id)


async def _press_start_night_waking(
    coord: NapperDataUpdateCoordinator, baby_id: str, snap: BabySnapshot
) -> None:
    await async_start_night_waking(coord, baby_id)


async def _press_end_night_waking(
    coord: NapperDataUpdateCoordinator, baby_id: str, snap: BabySnapshot
) -> None:
    await async_end_night_waking(coord, baby_id, snap)


BUTTONS: tuple[NapperButtonDescription, ...] = (
    NapperButtonDescription(
        key="start_nap",
        translation_key="start_nap",
        icon="mdi:sleep",
        entity_registry_enabled_default=False,
        press_fn=_press_start_nap,
    ),
    NapperButtonDescription(
        key="pause_resume_nap",
        translation_key="pause_resume_nap",
        icon="mdi:play-pause",
        entity_registry_enabled_default=False,
        press_fn=_press_pause_resume_nap,
    ),
    NapperButtonDescription(
        key="end_nap",
        translation_key="end_nap",
        icon="mdi:sleep-off",
        entity_registry_enabled_default=False,
        press_fn=_press_end_nap,
    ),
    NapperButtonDescription(
        key="skip_next_nap",
        translation_key="skip_next_nap",
        icon="mdi:debug-step-over",
        entity_registry_enabled_default=False,
        press_fn=_press_skip_nap,
    ),
    NapperButtonDescription(
        key="log_wake_up",
        translation_key="log_wake_up",
        icon="mdi:weather-sunny",
        entity_registry_enabled_default=False,
        press_fn=_press_log_wake_up,
    ),
    NapperButtonDescription(
        key="log_bedtime",
        translation_key="log_bedtime",
        icon="mdi:bed",
        entity_registry_enabled_default=False,
        press_fn=_press_log_bedtime,
    ),
    NapperButtonDescription(
        key="start_night_waking",
        translation_key="start_night_waking",
        icon="mdi:moon-waning-crescent",
        entity_registry_enabled_default=False,
        press_fn=_press_start_night_waking,
    ),
    NapperButtonDescription(
        key="end_night_waking",
        translation_key="end_night_waking",
        icon="mdi:weather-night",
        entity_registry_enabled_default=False,
        press_fn=_press_end_night_waking,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NapperConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up optional Napper shortcut buttons (disabled by default)."""
    coordinator = entry.runtime_data
    entities = [
        NapperButton(coordinator, baby_id, description)
        for baby_id in coordinator.data
        for description in BUTTONS
    ]
    async_add_entities(entities)


class NapperButton(NapperEntity, ButtonEntity):
    """Optional 1-click shortcut button for Napper actions."""

    entity_description: NapperButtonDescription

    def __init__(
        self,
        coordinator: NapperDataUpdateCoordinator,
        baby_id: str,
        description: NapperButtonDescription,
    ) -> None:
        super().__init__(coordinator, baby_id, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        """Execute the configured Napper action."""
        snap = self.snapshot
        if snap is None:
            raise HomeAssistantError("Baby data is not available")
        await self.entity_description.press_fn(self.coordinator, self._baby_id, snap)
