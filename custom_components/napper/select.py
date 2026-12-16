"""Select platform for Napper daily schedule alternatives."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import NapperConfigEntry
from .api import NapperError
from .coordinator import NapperDataUpdateCoordinator
from .entity import NapperEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NapperConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up schedule alternative select entities for each baby."""
    coordinator = entry.runtime_data
    entities = [
        NapperScheduleAlternativeSelect(coordinator, baby_id)
        for baby_id in coordinator.data
    ]
    async_add_entities(entities)


class NapperScheduleAlternativeSelect(NapperEntity, SelectEntity):
    """Select entity to pick between Napper's daily schedule alternatives."""

    _attr_translation_key = "schedule_alternative"
    _attr_icon = "mdi:calendar-edit"

    def __init__(
        self,
        coordinator: NapperDataUpdateCoordinator,
        baby_id: str,
    ) -> None:
        super().__init__(coordinator, baby_id, "schedule_alternative")

    @property
    def options(self) -> list[str]:
        snap = self.snapshot
        if snap is None or not snap.slow.schedule_alternatives:
            return ["main"]
        return [alt.type for alt in snap.slow.schedule_alternatives if alt.type]

    @property
    def current_option(self) -> str | None:
        snap = self.snapshot
        if snap is None:
            return None
        return snap.active_schedule_alternative

    async def async_select_option(self, option: str) -> None:
        """Select a daily schedule alternative via Napper API."""
        today = dt_util.now().strftime("%Y-%m-%d")
        try:
            await self.coordinator.client.pick_schedule_alternative(
                self._baby_id,
                today,
                option,
            )
        except NapperError as err:
            raise HomeAssistantError(
                f"Failed to select schedule alternative '{option}': {err}"
            ) from err
        self.coordinator.mark_slow_stale()
        await self.coordinator.async_request_refresh()
