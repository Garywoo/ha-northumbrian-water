"""Tests for the statistics import, against the real (in-memory) recorder.

The property that matters to the Energy dashboard: each statistic's ``sum`` is
continuous (every row adds exactly its own ``state``) and never decreases,
across refreshes, backfills and failed refreshes alike. A drop reads as a
meter reset.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from functools import partial
from itertools import pairwise
from typing import Any
from unittest.mock import MagicMock

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import (
    get_metadata,
    statistics_during_period,
)
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.northumbrian_water.api import (
    SITE_TZ,
    HourlyReading,
    NWLApiError,
)
from custom_components.northumbrian_water.const import CONF_LOOKBACK_DAYS
from custom_components.northumbrian_water.coordinator import (
    cost_statistic_id_for,
    statistic_id_for,
)

from .conftest import METER, NOW, FakePortal, make_day

pytestmark = pytest.mark.usefixtures("recorder_mock")

STAT_ID = statistic_id_for(METER.meter_serial)
COST_ID = cost_statistic_id_for(METER.meter_serial)


def _day(offset: int) -> date:
    return NOW.date() - timedelta(days=offset)


async def _setup(
    hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    hass.config.currency = "GBP"
    freezer.move_to(NOW)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)


async def _refresh(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)


async def _rows(hass: HomeAssistant, statistic_id: str) -> list[dict[str, Any]]:
    stats = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2025, 1, 1, tzinfo=SITE_TZ),
        None,
        {statistic_id},
        "hour",
        None,
        {"state", "sum"},
    )
    return stats.get(statistic_id, [])


def _all_readings(portal: FakePortal) -> list[HourlyReading]:
    return sorted(
        (r for day in portal.days.values() for r in day), key=lambda r: r.start
    )


def _assert_continuous(rows: list[dict[str, Any]], tolerance: float) -> None:
    """Every row's sum is the previous sum plus its own state; never lower."""
    assert rows
    assert rows[0]["sum"] == pytest.approx(rows[0]["state"], abs=tolerance)
    for previous, row in pairwise(rows):
        assert row["start"] - previous["start"] == 3600
        assert row["sum"] >= previous["sum"]
        assert row["sum"] == pytest.approx(
            previous["sum"] + row["state"], abs=tolerance
        )


async def test_initial_import(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    portal: FakePortal,
) -> None:
    """First refresh writes both statistics with continuous sums from zero."""
    await _setup(hass, mock_config_entry, freezer)
    readings = _all_readings(portal)

    rows = await _rows(hass, STAT_ID)
    assert len(rows) == len(readings) == 29 * 24
    assert rows[0]["start"] == readings[0].start.timestamp()
    assert [row["state"] for row in rows] == pytest.approx([r.litres for r in readings])
    _assert_continuous(rows, tolerance=1e-6)
    assert rows[-1]["sum"] == pytest.approx(sum(r.litres for r in readings))

    cost_rows = await _rows(hass, COST_ID)
    assert len(cost_rows) == len(readings)
    # Each cost sum is rounded to the penny, so allow one penny per step.
    _assert_continuous(cost_rows, tolerance=0.01)
    assert cost_rows[-1]["sum"] == pytest.approx(
        round(sum(r.cost for r in readings), 2)
    )

    metadata = await get_instance(hass).async_add_executor_job(
        partial(get_metadata, hass, statistic_ids={STAT_ID, COST_ID})
    )
    assert metadata[STAT_ID][1]["unit_of_measurement"] == "L"
    assert metadata[STAT_ID][1]["has_sum"] is True
    assert metadata[COST_ID][1]["unit_of_measurement"] == "GBP"
    # Only cores from 2025.11 have the column; older ones must not be sent it.
    if "unit_class" in metadata[STAT_ID][1]:
        assert metadata[STAT_ID][1]["unit_class"] == "volume"
        assert metadata[COST_ID][1]["unit_class"] is None


@pytest.mark.parametrize("lookback", [None, 3])
async def test_reimport_with_backfill(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    portal: FakePortal,
    lookback: int | None,
) -> None:
    """A later refresh absorbs new days and corrections without a step change."""
    if lookback is not None:
        mock_config_entry.add_to_hass(hass)
        hass.config_entries.async_update_entry(
            mock_config_entry, options={CONF_LOOKBACK_DAYS: lookback}
        )
    await _setup(hass, mock_config_entry, freezer)
    before = {row["start"]: row["sum"] for row in await _rows(hass, STAT_ID)}

    # The portal publishes yesterday and corrects an hour it already served.
    portal.days[_day(1)] = make_day(_day(1))
    corrected = portal.days[_day(2)]
    corrected[3] = HourlyReading(
        start=corrected[3].start, litres=50.0, cost=0.18, estimated=False
    )
    mock_client.async_get_hourly.reset_mock()

    await _refresh(hass, mock_config_entry)

    # Routine refreshes only reach back the lookback window, plus today.
    assert mock_client.async_get_hourly.await_count == (lookback or 10) + 1

    readings = _all_readings(portal)
    rows = await _rows(hass, STAT_ID)
    assert len(rows) == len(readings) == 30 * 24
    _assert_continuous(rows, tolerance=1e-6)
    assert rows[-1]["sum"] == pytest.approx(sum(r.litres for r in readings))
    corrected_row = next(
        row for row in rows if row["start"] == corrected[3].start.timestamp()
    )
    assert corrected_row["state"] == 50.0

    # Rows before the re-imported window are untouched.
    window_start = datetime.combine(
        _day(lookback or 10), time(), tzinfo=SITE_TZ
    ).timestamp()
    for row in rows:
        if row["start"] < window_start:
            assert row["sum"] == before[row["start"]]

    _assert_continuous(await _rows(hass, COST_ID), tolerance=0.01)


async def test_failed_refresh_keeps_statistics(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    portal: FakePortal,
) -> None:
    """One failed day aborts the refresh rather than dropping that day's usage."""
    await _setup(hass, mock_config_entry, freezer)
    before = await _rows(hass, STAT_ID)
    assert before

    async def flaky(meter: Any, day: date) -> list[HourlyReading]:
        if day == _day(5):
            raise NWLApiError("timed out")
        return await portal.get_hourly(meter, day)

    mock_client.async_get_hourly.side_effect = flaky
    await _refresh(hass, mock_config_entry)

    assert mock_config_entry.runtime_data.coordinator.last_update_success is False
    assert await _rows(hass, STAT_ID) == before


async def test_non_gbp_currency_warns(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Cost is still written in GBP, with a warning, on a non-GBP instance."""
    await _setup(hass, mock_config_entry, freezer)
    hass.config.currency = "EUR"

    await _refresh(hass, mock_config_entry)

    assert "bills in GBP but this Home Assistant uses EUR" in caplog.text
    assert await _rows(hass, COST_ID)
