"""Tests for the config, reauth and options flows."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.northumbrian_water.api import (
    NWLApiError,
    NWLAuthError,
    NWLSessionError,
)
from custom_components.northumbrian_water.const import (
    CONF_LOOKBACK_DAYS,
    CONF_METER_SERIAL,
    DOMAIN,
)

from .conftest import ENTRY_DATA, METER, OTHER_METER, PASSWORD

pytestmark = pytest.mark.usefixtures("recorder_mock", "mock_setup_entry")

USER_INPUT = {CONF_EMAIL: " user@example.com ", CONF_PASSWORD: PASSWORD}


async def test_user_single_meter(
    hass: HomeAssistant, mock_client: MagicMock, mock_setup_entry: AsyncMock
) -> None:
    """One meter on the login creates the entry straight away."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == f"Account Number {METER.account_id}"
    # The email is stored trimmed.
    assert result["data"] == ENTRY_DATA
    assert result["result"].unique_id == METER.meter_serial
    mock_client.async_login.assert_awaited_once()
    assert len(mock_setup_entry.mock_calls) == 1


async def test_user_multiple_meters(
    hass: HomeAssistant, mock_client: MagicMock
) -> None:
    """Several meters on the login go through the meter picker."""
    mock_client.async_discover_meters.return_value = [METER, OTHER_METER]

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "meter"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_METER_SERIAL: OTHER_METER.meter_serial}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    # The serial disambiguates two meters on the same account.
    assert (
        result["title"]
        == f"Account Number {OTHER_METER.account_id} ({OTHER_METER.meter_serial})"
    )
    assert result["result"].unique_id == OTHER_METER.meter_serial
    assert result["data"][CONF_METER_SERIAL] == OTHER_METER.meter_serial


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (NWLAuthError("refused"), "invalid_auth"),
        # Subclasses NWLAuthError but must not blame the password.
        (NWLSessionError("dropped"), "cannot_connect"),
        (NWLApiError("boom"), "cannot_connect"),
    ],
)
async def test_user_errors_recover(
    hass: HomeAssistant, mock_client: MagicMock, error: Exception, expected: str
) -> None:
    """Each portal error shows on the form, and a retry then succeeds."""
    mock_client.async_login.side_effect = error

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": expected}

    mock_client.async_login.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_unknown_error_recover(
    hass: HomeAssistant, mock_client: MagicMock
) -> None:
    """An unexpected exception shows 'unknown', and a retry then succeeds."""
    mock_client.async_discover_meters.side_effect = KeyError("Accounts")

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "unknown"}

    mock_client.async_discover_meters.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_already_configured(
    hass: HomeAssistant, mock_client: MagicMock, mock_config_entry: MockConfigEntry
) -> None:
    """The same meter cannot be added twice."""
    mock_config_entry.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(
    hass: HomeAssistant, mock_client: MagicMock, mock_config_entry: MockConfigEntry
) -> None:
    """A new password is stored and the entry reloaded."""
    mock_config_entry.add_to_hass(hass)

    result = await mock_config_entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["description_placeholders"]["email"] == ENTRY_DATA[CONF_EMAIL]

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new-password"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_config_entry.data[CONF_PASSWORD] == "new-password"
    assert mock_config_entry.data[CONF_EMAIL] == ENTRY_DATA[CONF_EMAIL]


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (NWLAuthError("refused"), "invalid_auth"),
        (NWLSessionError("dropped"), "cannot_connect"),
        (NWLApiError("boom"), "cannot_connect"),
    ],
)
async def test_reauth_errors_recover(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    error: Exception,
    expected: str,
) -> None:
    """Reauth shows portal errors on the form and recovers on retry."""
    mock_config_entry.add_to_hass(hass)
    mock_client.async_login.side_effect = error

    result = await mock_config_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new-password"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": expected}

    mock_client.async_login.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new-password"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"


async def test_reauth_meter_missing(
    hass: HomeAssistant, mock_client: MagicMock, mock_config_entry: MockConfigEntry
) -> None:
    """Reauth refuses a login that no longer lists the entry's meter."""
    mock_config_entry.add_to_hass(hass)
    mock_client.async_discover_meters.return_value = [OTHER_METER]

    result = await mock_config_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new-password"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "meter_missing"}
    assert mock_config_entry.data[CONF_PASSWORD] == PASSWORD

    mock_client.async_discover_meters.return_value = [OTHER_METER, METER]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new-password"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"


async def test_options_flow(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """The lookback window can be changed and is stored as an int."""
    mock_config_entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_LOOKBACK_DAYS: 21.0}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    lookback = mock_config_entry.options[CONF_LOOKBACK_DAYS]
    assert lookback == 21
    assert isinstance(lookback, int)
