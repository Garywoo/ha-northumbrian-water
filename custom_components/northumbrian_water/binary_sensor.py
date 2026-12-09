"""Supply incident sensor for the Northumbrian Water integration.

On while the portal lists a water supply incident in progress near the
property, as the account page's notification banner does.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import NorthumbrianWaterConfigEntry
from .const import DOMAIN
from .coordinator import NorthumbrianWaterIncidentCoordinator

# Entities only read coordinator data, so updates need no limit.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NorthumbrianWaterConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the supply incident sensor."""
    async_add_entities([SupplyIncidentBinarySensor(entry.runtime_data.incidents)])


class SupplyIncidentBinarySensor(
    CoordinatorEntity[NorthumbrianWaterIncidentCoordinator], BinarySensorEntity
):
    """Whether a supply incident is in progress near the property."""

    _attr_has_entity_name = True
    _attr_translation_key = "supply_incident"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: NorthumbrianWaterIncidentCoordinator) -> None:
        super().__init__(coordinator)
        serial = coordinator.meter.meter_serial
        self._attr_unique_id = f"{serial}_supply_incident"
        # The meter's device, described in full as NorthumbrianWaterEntity
        # does: this platform may be set up first. That base is tied to the
        # readings coordinator, so it cannot be used here.
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, serial)},
            manufacturer="Northumbrian Water",
            name=f"NWL Water Meter ({serial})",
            model="Smart water meter",
            serial_number=serial,
        )

    @property
    def is_on(self) -> bool | None:
        """Return whether any incident is in progress."""
        incidents = self.coordinator.data
        return bool(incidents) if incidents is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """List the incidents, oldest first."""
        incidents = self.coordinator.data
        if incidents is None:
            return None
        return {
            "incidents": [
                {
                    "name": incident.name,
                    "started": incident.started.isoformat(),
                    "planned": incident.planned,
                }
                for incident in incidents
            ]
        }
