"""Base entity class for Napper baby devices."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import NapperDataUpdateCoordinator
from .state import BabySnapshot


class NapperEntity(CoordinatorEntity[NapperDataUpdateCoordinator]):
    """Base entity bound to a specific Napper baby device."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: NapperDataUpdateCoordinator,
        baby_id: str,
        key: str,
    ) -> None:
        super().__init__(coordinator)
        self._baby_id = baby_id
        self._attr_unique_id = f"{baby_id}_{key}"
        snapshot = coordinator.data.get(baby_id) if coordinator.data else None
        baby_name = snapshot.baby.name if snapshot else "Baby"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, baby_id)},
            name=baby_name,
            manufacturer=MANUFACTURER,
            model="Baby Profile",
        )

    @property
    def snapshot(self) -> BabySnapshot | None:
        """Return current derived BabySnapshot for this entity's baby."""
        if not self.coordinator.data:
            return None
        return self.coordinator.data.get(self._baby_id)

    @property
    def available(self) -> bool:
        """Return True when coordinator is healthy and this baby is present."""
        return super().available and self.snapshot is not None
