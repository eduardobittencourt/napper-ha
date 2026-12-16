"""Switch platform for Napper ongoing baby statuses."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import NapperConfigEntry
from .api import NapperError
from .const import (
    BABY_STATUS_COMMON_COLD,
    BABY_STATUS_FEVER,
    BABY_STATUS_TEETHING,
    BABY_STATUS_TRAVELING,
    BABY_STATUS_UPSET_TUMMY,
)
from .coordinator import NapperDataUpdateCoordinator
from .entity import NapperEntity


@dataclass(frozen=True, kw_only=True)
class NapperStatusSwitchDescription(SwitchEntityDescription):
    """Describe a switch tied to an ongoing Napper baby status."""

    status_category: str


STATUS_SWITCHES: tuple[NapperStatusSwitchDescription, ...] = (
    NapperStatusSwitchDescription(
        key="status_teething",
        translation_key="status_teething",
        icon="mdi:tooth-outline",
        status_category=BABY_STATUS_TEETHING,
    ),
    NapperStatusSwitchDescription(
        key="status_fever",
        translation_key="status_fever",
        icon="mdi:thermometer-alert",
        status_category=BABY_STATUS_FEVER,
    ),
    NapperStatusSwitchDescription(
        key="status_common_cold",
        translation_key="status_common_cold",
        icon="mdi:emoticon-sick-outline",
        status_category=BABY_STATUS_COMMON_COLD,
    ),
    NapperStatusSwitchDescription(
        key="status_upset_tummy",
        translation_key="status_upset_tummy",
        icon="mdi:stomach",
        status_category=BABY_STATUS_UPSET_TUMMY,
    ),
    NapperStatusSwitchDescription(
        key="status_traveling",
        translation_key="status_traveling",
        icon="mdi:airplane",
        status_category=BABY_STATUS_TRAVELING,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NapperConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up ongoing baby status switches."""
    coordinator = entry.runtime_data
    entities = [
        NapperStatusSwitch(coordinator, baby_id, description)
        for baby_id in coordinator.data
        for description in STATUS_SWITCHES
    ]
    async_add_entities(entities)


class NapperStatusSwitch(NapperEntity, SwitchEntity):
    """Switch toggling an ongoing baby status in Napper."""

    entity_description: NapperStatusSwitchDescription

    def __init__(
        self,
        coordinator: NapperDataUpdateCoordinator,
        baby_id: str,
        description: NapperStatusSwitchDescription,
    ) -> None:
        super().__init__(coordinator, baby_id, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        snap = self.snapshot
        if snap is None:
            return None
        return (
            snap.status_by_category(self.entity_description.status_category) is not None
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        snap = self.snapshot
        if snap is None:
            return None
        active = snap.status_by_category(self.entity_description.status_category)
        if active is None:
            return None
        return {
            "status_id": active.id,
            "start": active.start.isoformat() if active.start else None,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Activate this status on Napper."""
        snap = self.snapshot
        if (
            snap is not None
            and snap.status_by_category(self.entity_description.status_category)
            is not None
        ):
            return
        try:
            await self.coordinator.client.put_status(
                self._baby_id,
                status_id=str(uuid.uuid4()),
                category=self.entity_description.status_category,
                start=dt_util.now(),
            )
        except NapperError as err:
            raise HomeAssistantError(f"Failed to enable status: {err}") from err
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Deactivate this status on Napper."""
        snap = self.snapshot
        if snap is None:
            return
        active = snap.status_by_category(self.entity_description.status_category)
        if active is None:
            return
        try:
            await self.coordinator.client.delete_status(
                self._baby_id,
                self.entity_description.status_category,
                active.id,
            )
        except NapperError as err:
            raise HomeAssistantError(f"Failed to clear status: {err}") from err
        await self.coordinator.async_request_refresh()
