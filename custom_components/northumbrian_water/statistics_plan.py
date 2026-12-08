"""Decide what a refresh re-imports so the running sum never breaks.

Kept free of Home Assistant imports so ``tools/test_parsing.py`` can check it
without an HA install. The coordinator does the recorder I/O and asks this
module what to make of the answers.
"""

from __future__ import annotations

from datetime import date, datetime, tzinfo
from typing import NamedTuple


class LastStatistic(NamedTuple):
    """The newest stored row of one statistic."""

    start: datetime
    sum: float | None


def refresh_window_days(
    today: date,
    days: int,
    last_start: datetime | None,
    max_days: int,
    site_tz: tzinfo,
) -> int:
    """Return how many days before ``today`` the refresh should start.

    ``days`` is the usual window and ``last_start`` the start of the newest
    stored statistic. After downtime longer than the window the gap would
    otherwise never be imported, so reach back to that statistic's day in
    ``site_tz``, but no further than ``max_days``. An older gap stays empty;
    the baseline still carries the sum across it.
    """
    if last_start is None:
        return days
    gap = (today - last_start.astimezone(site_tz).date()).days
    return max(days, min(gap, max_days))


def baseline_from_last(
    first_hour: datetime, last: LastStatistic | None
) -> float | None:
    """Return the sum the window continues from, or None to look it up.

    If the newest stored row ends before ``first_hour`` its sum is the
    baseline, however old it is, so a long outage never resets the total. If it
    overlaps the window its sum already counts window hours, and the caller
    must find the row just before ``first_hour`` instead. A row without a sum
    is looked up too: taking it as zero would be exactly the reset to avoid.
    """
    if last is None:
        return 0.0
    if last.start < first_hour and last.sum is not None:
        return float(last.sum)
    return None
