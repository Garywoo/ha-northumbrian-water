"""Decide what a refresh re-imports so the running sum never breaks.

Kept free of Home Assistant imports so ``tools/test_parsing.py`` can check it
without an HA install. The coordinator does the recorder I/O and asks this
module what to make of the answers.
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

# The portal's day boundaries, which the refresh window follows.
_SITE_TZ = ZoneInfo("Europe/London")


def window_days(
    today: date, days: int, last_start: datetime | None, max_days: int
) -> int:
    """Return how many days before ``today`` the refresh should start.

    ``days`` is the usual window and ``last_start`` the start of the newest
    stored statistic. After downtime longer than the window the gap would
    otherwise never be imported, so reach back to the day of that statistic,
    but no further than ``max_days``. An older gap stays empty; the baseline
    still carries the sum across it.
    """
    if last_start is None:
        return days
    gap = (today - last_start.astimezone(_SITE_TZ).date()).days
    return max(days, min(gap, max_days))


def baseline_from_last(
    first_hour: datetime, last_start: datetime | None, last_sum: float | None
) -> float | None:
    """Return the sum the window continues from, or None to look it up.

    ``last_start`` and ``last_sum`` describe the newest stored statistic. If it
    ends before ``first_hour`` its sum is the baseline, however old it is, so a
    long outage never resets the total. If it overlaps the window its sum
    already counts window hours, and the caller must find the row just before
    ``first_hour`` instead.
    """
    if last_start is None:
        return 0.0
    if last_start < first_hour:
        return float(last_sum) if last_sum is not None else 0.0
    return None
