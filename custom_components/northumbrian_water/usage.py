"""Household usage figures derived from the hourly readings.

No Home Assistant imports, so ``tools/test_parsing.py`` can load it directly.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo

AVERAGE_DAYS = 7

USAGE_BAND_LOW = "low"
USAGE_BAND_AVERAGE = "average"
USAGE_BAND_ABOVE_AVERAGE = "above_average"
USAGE_BAND_HIGH = "high"
USAGE_BANDS = (
    USAGE_BAND_LOW,
    USAGE_BAND_AVERAGE,
    USAGE_BAND_ABOVE_AVERAGE,
    USAGE_BAND_HIGH,
)

# Upper bounds of low, average and above average, in litres per household per
# day, by occupiers. Copied from window.averageUsage() in the nwl.co.uk site
# JavaScript, which nothing on the site currently calls: unofficial. The site
# records five or more occupiers as 5.
MAX_OCCUPIERS = 5
_BAND_LIMITS: dict[int, tuple[int, int, int]] = {
    1: (110, 192, 367),
    2: (192, 247, 492),
    3: (260, 342, 602),
    4: (315, 411, 684),
    5: (370, 466, 766),
}


@dataclass(frozen=True, slots=True)
class DailyAverage:
    """Mean household usage over the most recent complete days."""

    litres: float
    days: int
    first_day: date
    last_day: date


def _hours_in_day(day: date, tz: tzinfo) -> int:
    # Aware datetimes sharing a tzinfo subtract as wall clock, hence via UTC.
    start = datetime.combine(day, time(), tz).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time(), tz).astimezone(UTC)
    return round((end - start).total_seconds() / 3600)


def complete_day_totals(
    hours: Iterable[tuple[datetime, float]], tz: tzinfo
) -> dict[date, float]:
    """Return litres per local day, for the days with every hour present.

    The portal sends 24 rows for the 25 hour autumn day, so 24 is enough.
    """
    totals: dict[date, float] = defaultdict(float)
    counts: dict[date, int] = defaultdict(int)
    for start, litres in hours:
        day = start.astimezone(tz).date()
        totals[day] += litres
        counts[day] += 1
    return {
        day: total
        for day, total in totals.items()
        if counts[day] >= min(24, _hours_in_day(day, tz))
    }


def daily_average(
    hours: Iterable[tuple[datetime, float]], tz: tzinfo, days: int = AVERAGE_DAYS
) -> DailyAverage | None:
    """Average the complete days among the ``days`` ending at the newest one.

    A missing or partial day is left out rather than counted as zero.
    """
    totals = complete_day_totals(hours, tz)
    if not totals:
        return None
    last = max(totals)
    picked = {
        day: total for day, total in totals.items() if day > last - timedelta(days)
    }
    return DailyAverage(
        litres=sum(picked.values()) / len(picked),
        days=len(picked),
        first_day=min(picked),
        last_day=last,
    )


def per_person(household_litres: float, occupiers: int | None) -> float | None:
    """Return litres per person, or None without a household size."""
    if not occupiers or occupiers < 1:
        return None
    return household_litres / occupiers


def band_limits(occupiers: int | None) -> tuple[int, int, int] | None:
    """Return the band bounds for a household size, five or more sharing one."""
    if not occupiers or occupiers < 1:
        return None
    return _BAND_LIMITS[min(occupiers, MAX_OCCUPIERS)]


def usage_band(household_litres: float, occupiers: int | None) -> str | None:
    """Place household litres per day in the site's band for its size."""
    limits = band_limits(occupiers)
    if limits is None:
        return None
    for band, limit in zip(USAGE_BANDS, limits, strict=False):
        if household_litres <= limit:
            return band
    return USAGE_BAND_HIGH
