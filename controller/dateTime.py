"""dateTime.py

Shared datetime/time utility functions used across the Nanoleaf controller.
"""

from datetime import datetime, time, timezone as _utc
from typing import Any, Optional


def parse_time(value: str) -> time:
    """Parse a time string in HH:MM format."""
    return datetime.strptime(value, "%H:%M").time()


def parse_month_day(value: str) -> tuple[int, int]:
    """Parse a 'MM-DD' string into a (month, day) tuple.

    Validates the calendar month/day (e.g. rejects 13-01 or 02-30). The year is
    irrelevant for season boundaries, so Feb 29 is accepted (leap-safe).
    """
    # 2020 is a leap year, so 02-29 validates; raises ValueError on a bad date.
    dt = datetime.strptime(f"2020-{value}", "%Y-%m-%d")
    return dt.month, dt.day


def current_season(now: datetime, config: Any) -> str:
    """Return the active season ("winter" or "summer") for the given date.

    Winter is Seattle's gray season, a range that WRAPS the year end
    (e.g. 10-01 .. 03-31). A date counts as winter when it is on/after
    season_winter_start OR on/before season_winter_end; everything else is
    summer. A non-wrapping range (start <= end) is also handled.
    """
    start = parse_month_day(config.season_winter_start)
    end = parse_month_day(config.season_winter_end)
    today = (now.month, now.day)
    if start <= end:
        is_winter = start <= today <= end
    else:  # wraps around year end (Oct -> Mar)
        is_winter = today >= start or today <= end
    return "winter" if is_winter else "summer"


def season_dark_lux_setpoint(now: datetime, config: Any) -> float:
    """Return the dim-illuminance setpoint for the current season."""
    if current_season(now, config) == "winter":
        return config.winter_dark_lux_setpoint
    return config.summer_dark_lux_setpoint


def parse_iso(s: str) -> datetime:
    """Parse an ISO 8601 datetime string, always returning a timezone-aware datetime.

    If the string lacks a UTC offset (e.g., written by an older controller version
    or modified externally), UTC is assumed as a conservative fallback so that
    comparisons against tz-aware `now` never raise TypeError.
    """
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=_utc.utc)
    return dt


def combine(now: datetime, t: time) -> datetime:
    """Combine today's date with a time value, preserving now's timezone.

    Uses the 3-arg datetime.combine form (Python 3.6+) which attaches the
    timezone without fold disambiguation — times in a DST fold (01:00–02:00 on
    clock-back night) resolve to the first occurrence. Acceptable for cron-tick
    usage where ±1 h imprecision is fine.
    """
    return datetime.combine(now.date(), t, tzinfo=now.tzinfo)


def get_morning_ramp_start(
    now: datetime,
    morning_latest_start: time,
    weather: Optional[Any] = None,
) -> datetime:
    """Return the morning ramp start time, guarded against stale weather caches.

    Uses sunrise from weather only when it falls on today's calendar date.
    A cached response from the previous evening carries yesterday's sunrise
    timestamp, which would make morning_ramp_start fall in the past — causing
    calculate_phase() to enter morning_ramp at midnight and clear_dnd_if_expired()
    to prematurely drop overnight DND.

    Falls back to morning_latest_start whenever weather is absent or stale.
    """
    morning_latest = combine(now, morning_latest_start)
    if weather is None:
        return morning_latest
    sunrise_dt = weather.get_sunrise_dt(tz=now.tzinfo)
    if sunrise_dt.date() != now.date():
        return morning_latest
    return min(sunrise_dt, morning_latest)
