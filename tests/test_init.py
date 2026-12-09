"""Tests for entry setup and unload, the sensors and diagnostics."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.northumbrian_water.api import (
    NWLApiError,
    NWLAuthError,
    NWLSessionError,
)
from custom_components.northumbrian_water.const import DOMAIN
from custom_components.northumbrian_water.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import METER, NOW, FakePortal

pytestmark = pytest.mark.usefixtures("recorder_mock")


async def _setup(
    hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(NOW)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_setup_and_unload(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_client: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """The entry binds the stored meter, refreshes, and unloads cleanly."""
    await _setup(hass, mock_config_entry, freezer)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    mock_client.async_bind_account.assert_awaited_once_with(METER)
    # First refresh reaches back 30 days plus today.
    assert mock_client.async_get_hourly.await_count == 31

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.NOT_LOADED


@pytest.mark.parametrize(
    ("error", "state"),
    [
        # A dropped portal session is retried, never a reauth prompt.
        (NWLSessionError("dropped"), ConfigEntryState.SETUP_RETRY),
        (NWLAuthError("refused"), ConfigEntryState.SETUP_ERROR),
        (NWLApiError("boom"), ConfigEntryState.SETUP_RETRY),
    ],
)
@pytest.mark.parametrize("failing_call", ["async_bind_account", "async_get_hourly"])
async def test_setup_errors(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    failing_call: str,
    error: Exception,
    state: ConfigEntryState,
) -> None:
    """Portal errors during bind or first refresh map to the right entry state."""
    getattr(mock_client, failing_call).side_effect = error

    await _setup(hass, mock_config_entry, freezer)

    assert mock_config_entry.state is state
    reauth_flows = [
        flow
        for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        if flow["context"]["source"] == SOURCE_REAUTH
    ]
    assert bool(reauth_flows) is (state is ConfigEntryState.SETUP_ERROR)


async def test_sensors(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
    mock_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    portal: FakePortal,
) -> None:
    """The enabled sensors report the newest complete day."""
    await _setup(hass, mock_config_entry, freezer)

    newest_day = NOW.date() - timedelta(days=2)
    readings = portal.days[newest_day]
    expected = {
        "last_full_day_usage": round(sum(r.litres for r in readings), 1),
        "last_full_day_cost": round(sum(r.cost for r in readings), 2),
    }
    for key, value in expected.items():
        entity_id = entity_registry.async_get_entity_id(
            "sensor", DOMAIN, f"{METER.meter_serial}_{key}"
        )
        assert entity_id is not None
        state = hass.states.get(entity_id)
        assert state is not None
        assert float(state.state) == pytest.approx(value)

    # Diagnostic sensors are registered but disabled by default.
    for key in ("last_reading_time", "hours_in_last_import"):
        entity_id = entity_registry.async_get_entity_id(
            "sensor", DOMAIN, f"{METER.meter_serial}_{key}"
        )
        assert entity_id is not None
        entry = entity_registry.async_get(entity_id)
        assert entry is not None
        assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_no_readings_yet(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    portal: FakePortal,
) -> None:
    """A brand-new meter with nothing published still sets up."""
    portal.days.clear()

    await _setup(hass, mock_config_entry, freezer)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    data = mock_config_entry.runtime_data.coordinator.data
    assert data.hours_imported == 0
    assert data.latest_reading_start is None


async def test_diagnostics_redacted(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_client: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Diagnostics carry no credentials or identifiers."""
    await _setup(hass, mock_config_entry, freezer)

    # Called directly: the HTTP route would need an auth token, which the
    # frozen clock invalidates.
    diagnostics = await async_get_config_entry_diagnostics(hass, mock_config_entry)

    assert set(diagnostics["entry_data"].values()) == {"**REDACTED**"}
    assert diagnostics["last_update_success"] is True
    assert diagnostics["last_import"]["hours_imported"] == 29 * 24
    assert diagnostics["last_import"]["latest_reading_start"].startswith(
        str(NOW.date() - timedelta(days=2))
    )
    text = repr(diagnostics)
    for secret in (METER.meter_serial, METER.account_id, METER.address):
        assert secret not in text
