"""Shared fixtures.

The portal client is replaced at the ``api.py`` class boundary, so no test
touches the network. ``FakePortal`` holds the hourly readings the mocked client
serves, letting a test change what the "portal" publishes between refreshes.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Generator
from dataclasses import dataclass, field
from datetime import date, datetime, time
from unittest.mock import AsyncMock, MagicMock, create_autospec, patch

import pytest
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.northumbrian_water.api import (
    SITE_TZ,
    HourlyReading,
    MeterInfo,
    NorthumbrianWaterClient,
    NWLApiError,
)
from custom_components.northumbrian_water.const import (
    CONF_ACCOUNT_ID,
    CONF_ADDRESS,
    CONF_METER_SERIAL,
    CONF_PERSON_ID,
    CONF_PREMISE_ID,
    DOMAIN,
)

EMAIL = "user@example.com"
PASSWORD = "hunter2"
METER = MeterInfo(
    account_id="1234567890",
    premise_id="P-1",
    person_id="person-1",
    meter_serial="21M123456",
    address="1 Test Street, Newcastle",
)
OTHER_METER = MeterInfo(
    account_id="1234567890",
    premise_id="P-2",
    person_id="person-1",
    meter_serial="21M999999",
    address="2 Test Street, Newcastle",
)
ENTRY_DATA = {
    CONF_EMAIL: EMAIL,
    CONF_PASSWORD: PASSWORD,
    CONF_ACCOUNT_ID: METER.account_id,
    CONF_PREMISE_ID: METER.premise_id,
    CONF_PERSON_ID: METER.person_id,
    CONF_METER_SERIAL: METER.meter_serial,
    CONF_ADDRESS: METER.address,
}

# The plugin logs every SQL statement the test recorder runs, which buries
# test output.
logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)

# Mid-winter, so no day in any test window crosses a clock change.
NOW = datetime(2026, 1, 20, 12, 0, tzinfo=SITE_TZ)


def make_day(day: date, litres_offset: float = 0.0) -> list[HourlyReading]:
    """Return 24 deterministic hourly readings for one UK local day."""
    readings = []
    for hour in range(24):
        litres = float(hour % 5) + day.day / 10 + litres_offset
        readings.append(
            HourlyReading(
                start=datetime.combine(day, time(hour), tzinfo=SITE_TZ),
                litres=litres,
                cost=round(litres * 0.0035, 2),
                estimated=False,
            )
        )
    return readings


@dataclass
class FakePortal:
    """Hourly readings served by the mocked client, keyed by UK local day."""

    days: dict[date, list[HourlyReading]] = field(default_factory=dict)

    async def get_hourly(self, meter: MeterInfo, day: date) -> list[HourlyReading]:
        return list(self.days.get(day, []))


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load the integration from custom_components."""


@pytest.fixture
def mock_recorder_before_hass(async_test_recorder: object) -> None:
    """Prepare the test recorder before ``hass``; the manifest depends on it.

    Without this, requesting ``recorder_mock`` after ``hass`` fails.
    """


@pytest.fixture
def portal() -> FakePortal:
    """Portal with the 30 days before ``NOW`` published, minus the last two."""
    today = NOW.date()
    fake = FakePortal()
    for offset in range(2, 31):
        day = date.fromordinal(today.toordinal() - offset)
        fake.days[day] = make_day(day)
    return fake


@pytest.fixture
def mock_client(portal: FakePortal) -> Generator[MagicMock]:
    """Replace NorthumbrianWaterClient everywhere the integration builds one.

    Every portal call not set up below fails like an unreachable portal, so a
    test never consumes a meaningless mock value, and a call added later
    exercises its failure path until a test gives it data.
    """
    client = create_autospec(NorthumbrianWaterClient, instance=True)
    for name, _ in inspect.getmembers(
        NorthumbrianWaterClient, inspect.iscoroutinefunction
    ):
        getattr(client, name).side_effect = NWLApiError(f"{name} is not mocked")
    client.async_login.side_effect = None
    client.async_discover_meters.side_effect = None
    client.async_discover_meters.return_value = [METER]
    client.async_bind_account.side_effect = None
    client.async_get_hourly.side_effect = portal.get_hourly
    with (
        patch(
            "custom_components.northumbrian_water.NorthumbrianWaterClient",
            return_value=client,
        ),
        patch(
            "custom_components.northumbrian_water.config_flow.NorthumbrianWaterClient",
            return_value=client,
        ),
    ):
        yield client


@pytest.fixture
def mock_setup_entry() -> Generator[AsyncMock]:
    """Stop config flow tests from setting up the entry they create."""
    with patch(
        "custom_components.northumbrian_water.async_setup_entry", return_value=True
    ) as mock:
        yield mock


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """A config entry for METER."""
    return MockConfigEntry(
        domain=DOMAIN,
        title=f"Account Number {METER.account_id}",
        unique_id=METER.meter_serial,
        data=dict(ENTRY_DATA),
    )
