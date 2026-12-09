"""Leak and high usage alerts for the Northumbrian Water integration.

The portal works these out itself from the meter's readings, the same alerts
its app pushes. They are refreshed with the readings, every few hours.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import NorthumbrianWaterConfigEntry
from .api import AlertStatus
from .coordinator import NorthumbrianWaterCoordinator
from .entity import NorthumbrianWaterEntity


@dataclass(frozen=True, kw_only=True)
class NWLBinarySensorDescription(BinarySensorEntityDescription):
    """Describes a Northumbrian Water alert."""

    value_fn: Callable[[AlertStatus], bool]


BINARY_SENSORS: tuple[NWLBinarySensorDescription, ...] = (
    NWLBinarySensorDescription(
        key="leak",
        translation_key="leak",
        device_class=BinarySensorDeviceClass.MOISTURE,
        value_fn=lambda alerts: alerts.leak,
    ),
    NWLBinarySensorDescription(
        key="high_usage",
        translation_key="high_usage",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda alerts: alerts.high_usage,
    ),
)

# Entities only read coordinator data, so updates need no limit.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NorthumbrianWaterConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the alert binary sensors."""
    coordinator = entry.runtime_data.coordinator
    async_add_entities(
        NorthumbrianWaterBinarySensor(coordinator, description)
        for description in BINARY_SENSORS
    )


class NorthumbrianWaterBinarySensor(NorthumbrianWaterEntity, BinarySensorEntity):
    """An alert the portal raises for the meter."""

    entity_description: NWLBinarySensorDescription

    def __init__(
        self,
        coordinator: NorthumbrianWaterCoordinator,
        description: NWLBinarySensorDescription,
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def _alerts(self) -> AlertStatus | None:
        data = self.coordinator.data
        return data.alerts if data is not None else None

    @property
    def available(self) -> bool:
        """Unavailable rather than off when the alerts could not be read."""
        return super().available and self._alerts is not None

    @property
    def is_on(self) -> bool | None:
        """Return whether the portal is raising this alert."""
        alerts = self._alerts
        return self.entity_description.value_fn(alerts) if alerts is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, list[int]] | None:
        """Expose the raw codes, so an alert type not yet mapped is visible."""
        alerts = self._alerts
        return {"alert_codes": list(alerts.codes)} if alerts is not None else None
