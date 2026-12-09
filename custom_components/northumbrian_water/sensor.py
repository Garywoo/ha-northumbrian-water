"""Diagnostic sensors for the Northumbrian Water integration.

The consumption history itself lives in the statistics tables, not in entity
state, because the portal publishes readings well after the fact. These sensors
exist so the integration's health is visible at a glance and so automations can
react when fresh readings land.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import NorthumbrianWaterConfigEntry
from .api import (
    METER_STATUSES,
    SITE_TZ,
    AccountInfo,
    Instalment,
    Transaction,
    last_payment,
)
from .const import CURRENCY_GBP
from .coordinator import ImportResult, NorthumbrianWaterCoordinator
from .entity import NorthumbrianWaterEntity


@dataclass(frozen=True, kw_only=True)
class NWLSensorDescription(SensorEntityDescription):
    """Describes a Northumbrian Water diagnostic sensor."""

    value_fn: Callable[[ImportResult], float | int | datetime | None]


SENSORS: tuple[NWLSensorDescription, ...] = (
    NWLSensorDescription(
        key="last_reading_time",
        translation_key="last_reading_time",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        # Off unless asked for: useful when something looks wrong, noise
        # otherwise. Enable it from the entity's settings.
        entity_registry_enabled_default=False,
        value_fn=lambda data: data.latest_reading_start,
    ),
    NWLSensorDescription(
        key="last_full_day_usage",
        translation_key="last_full_day_usage",
        device_class=SensorDeviceClass.WATER,
        # Deliberately no state_class. This is a daily total that arrives days
        # late, not a measurement, and the consumption history is fed to the
        # Energy dashboard as external statistics instead. Giving it a state
        # class makes the dashboard offer it as a water source, where it can
        # only ever fail validation with "last_reset missing", and would have
        # HA record statistics that double-count the imported ones.
        native_unit_of_measurement=UnitOfVolume.LITERS,
        suggested_display_precision=0,
        value_fn=lambda data: data.latest_day_litres,
    ),
    NWLSensorDescription(
        key="last_full_day_cost",
        translation_key="last_full_day_cost",
        device_class=SensorDeviceClass.MONETARY,
        # No state_class, for the same reason as latest_day_usage: this is a
        # daily total that arrives days late, and the Energy dashboard is fed
        # the cost as an external statistic instead.
        native_unit_of_measurement=CURRENCY_GBP,
        suggested_display_precision=2,
        value_fn=lambda data: data.latest_day_cost,
    ),
    NWLSensorDescription(
        key="hours_in_last_import",
        translation_key="hours_in_last_import",
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=False,
        value_fn=lambda data: data.hours_imported,
    ),
)


def _iso(day: date | None) -> str | None:
    return day.isoformat() if day else None


def _plan_attributes(data: ImportResult) -> dict[str, Any]:
    """Return the payment plan's instalments still to come.

    Left out when the plan could not be read; an empty list means no plan.
    """
    if data.instalments is None:
        return {}
    today = datetime.now(SITE_TZ).date()
    upcoming: list[Instalment] = [
        item for item in data.instalments if item.due_date >= today
    ]
    return {
        "instalments": [
            {"due_date": item.due_date.isoformat(), "amount": item.amount}
            for item in upcoming
        ],
        "plan_remaining": round(sum(item.amount for item in upcoming), 2),
    }


@dataclass(frozen=True, kw_only=True)
class NWLAccountSensorDescription(SensorEntityDescription):
    """Describes a sensor fed by the account's billing and meter details."""

    value_fn: Callable[[AccountInfo], float | int | str | date | None]
    attributes_fn: Callable[[AccountInfo], dict[str, Any]] | None = None
    # Attributes from other calls of the same refresh, such as the plan.
    result_attributes_fn: Callable[[ImportResult], dict[str, Any]] | None = None


# Billing figures carry no state_class: they are statements the portal makes
# about the account, not measurements, and long-term statistics of them would
# mean nothing.
ACCOUNT_SENSORS: tuple[NWLAccountSensorDescription, ...] = (
    NWLAccountSensorDescription(
        key="account_balance",
        translation_key="account_balance",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_GBP,
        suggested_display_precision=2,
        # Positive is credit, as the website shows it.
        value_fn=lambda account: account.balance,
    ),
    NWLAccountSensorDescription(
        key="next_payment",
        translation_key="next_payment",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_GBP,
        suggested_display_precision=2,
        value_fn=lambda account: account.next_payment_amount,
        result_attributes_fn=_plan_attributes,
    ),
    NWLAccountSensorDescription(
        key="next_payment_date",
        translation_key="next_payment_date",
        device_class=SensorDeviceClass.DATE,
        value_fn=lambda account: account.next_payment_date,
    ),
    NWLAccountSensorDescription(
        key="last_bill",
        translation_key="last_bill",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_GBP,
        suggested_display_precision=2,
        value_fn=lambda account: account.last_bill_amount,
        attributes_fn=lambda account: {
            "period_start": _iso(account.last_bill_period_start),
            "period_end": _iso(account.last_bill_period_end),
        },
    ),
    NWLAccountSensorDescription(
        key="next_bill_date",
        translation_key="next_bill_date",
        device_class=SensorDeviceClass.DATE,
        value_fn=lambda account: account.next_bill_date,
    ),
    NWLAccountSensorDescription(
        key="meter_status",
        translation_key="meter_status",
        device_class=SensorDeviceClass.ENUM,
        options=list(METER_STATUSES),
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda account: account.meter_status,
        attributes_fn=lambda account: {
            "status_code": account.meter_status_raw,
            "status_date": _iso(account.meter_status_date),
            "installed_date": _iso(account.meter_installed_date),
            "location": account.meter_location,
        },
    ),
    NWLAccountSensorDescription(
        key="billing_basis",
        translation_key="billing_basis",
        device_class=SensorDeviceClass.ENUM,
        options=["metered", "unmetered"],
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda account: (
            None
            if account.metered is None
            else "metered"
            if account.metered
            else "unmetered"
        ),
        attributes_fn=lambda account: {"rateable_value": account.rateable_value},
    ),
    NWLAccountSensorDescription(
        key="occupiers",
        translation_key="occupiers",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda account: account.occupiers,
    ),
)


@dataclass(frozen=True, kw_only=True)
class NWLPaymentSensorDescription(SensorEntityDescription):
    """Describes a sensor fed by the newest payment in the history."""

    value_fn: Callable[[Transaction], float | date | None]
    attributes_fn: Callable[[Transaction], dict[str, Any]] | None = None


PAYMENT_SENSORS: tuple[NWLPaymentSensorDescription, ...] = (
    NWLPaymentSensorDescription(
        key="last_payment",
        translation_key="last_payment",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_GBP,
        suggested_display_precision=2,
        # The portal signs payments negative; report what was paid.
        value_fn=lambda payment: abs(payment.amount),
        attributes_fn=lambda payment: {"payment_method": payment.method},
    ),
    NWLPaymentSensorDescription(
        key="last_payment_date",
        translation_key="last_payment_date",
        device_class=SensorDeviceClass.DATE,
        value_fn=lambda payment: payment.day,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NorthumbrianWaterConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the diagnostic sensors."""
    coordinator = entry.runtime_data.coordinator
    async_add_entities(
        NorthumbrianWaterSensor(coordinator, description) for description in SENSORS
    )
    async_add_entities(
        NorthumbrianWaterAccountSensor(coordinator, description)
        for description in ACCOUNT_SENSORS
    )
    async_add_entities(
        NorthumbrianWaterPaymentSensor(coordinator, description)
        for description in PAYMENT_SENSORS
    )


class NorthumbrianWaterSensor(NorthumbrianWaterEntity, SensorEntity):
    """A sensor reporting on the most recent import."""

    entity_description: NWLSensorDescription

    def __init__(
        self,
        coordinator: NorthumbrianWaterCoordinator,
        description: NWLSensorDescription,
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | int | datetime | None:
        """Return the value derived from the last import."""
        if self.coordinator.data is None:
            return None
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, str | int | float] | None:
        """Expose the statistic id so it is easy to find in the Energy dashboard."""
        if self.entity_description.key != "hours_in_last_import":
            return None
        data = self.coordinator.data
        if data is None:
            return None
        return {
            "statistic_id": data.statistic_id,
            "cost_statistic_id": data.cost_statistic_id or "",
            "days_with_data": data.days_with_data,
        }


class NorthumbrianWaterAccountSensor(NorthumbrianWaterEntity, SensorEntity):
    """A sensor reporting a billing or meter fact from the portal account."""

    entity_description: NWLAccountSensorDescription

    def __init__(
        self,
        coordinator: NorthumbrianWaterCoordinator,
        description: NWLAccountSensorDescription,
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def _account(self) -> AccountInfo | None:
        data = self.coordinator.data
        return data.account if data else None

    @property
    def available(self) -> bool:
        """Unavailable while the account details cannot be read."""
        return super().available and self._account is not None

    @property
    def native_value(self) -> float | int | str | date | None:
        """Return the value from the account details."""
        account = self._account
        return self.entity_description.value_fn(account) if account else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the details that qualify the value."""
        account = self._account
        description = self.entity_description
        if account is None:
            return None
        attributes: dict[str, Any] = {}
        if description.attributes_fn is not None:
            attributes.update(description.attributes_fn(account))
        if description.result_attributes_fn is not None:
            attributes.update(description.result_attributes_fn(self.coordinator.data))
        return attributes or None


class NorthumbrianWaterPaymentSensor(NorthumbrianWaterEntity, SensorEntity):
    """A sensor reporting the newest payment in the account's history."""

    entity_description: NWLPaymentSensorDescription

    def __init__(
        self,
        coordinator: NorthumbrianWaterCoordinator,
        description: NWLPaymentSensorDescription,
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def _transactions(self) -> list[Transaction] | None:
        data = self.coordinator.data
        return data.transactions if data else None

    @property
    def available(self) -> bool:
        """Unavailable while the payment history cannot be read."""
        return super().available and self._transactions is not None

    @property
    def native_value(self) -> float | date | None:
        """Return the newest payment's figure; unknown if there is none."""
        payment = last_payment(self._transactions or [])
        return self.entity_description.value_fn(payment) if payment else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the details that qualify the value."""
        payment = last_payment(self._transactions or [])
        if payment is None or self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(payment)
