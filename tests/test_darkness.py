"""Tests for OpenWeatherLight.is_dark_outside()."""

from datetime import datetime, timezone

import pytest

from weather.openWeather import OpenWeatherLight
from tests.conftest import _load_fixture, _make_instance, LAT, LON

# Shared datetimes used across tests
SUMMER_NOON_UTC = datetime(2025, 6, 21, 19, 0, 0, tzinfo=timezone.utc)   # ~62 deg elevation
WINTER_NOON_UTC = datetime(2025, 12, 21, 20, 0, 0, tzinfo=timezone.utc)  # ~19 deg elevation
PRE_DAWN_UTC = datetime(2025, 3, 20, 13, 30, 0, tzinfo=timezone.utc)     # ~-8 deg elevation (below horizon)


class TestIsDarkOutside:
    """Truth table: (sun position) x (weather conditions) -> dark or not."""

    @pytest.mark.parametrize("description, fixture_name, at, cloud_override", [
        (
            "high sun + clear sky (summer noon, ~62 deg, 5% clouds)",
            "clear.json",
            SUMMER_NOON_UTC,
            None,
        ),
        (
            "high sun + overcast (summer noon, ~62 deg, well above 20 deg threshold)",
            "overcast.json",
            SUMMER_NOON_UTC,
            None,
        ),
        (
            "low sun + clear sky (winter noon, ~19 deg, clear non-adverse)",
            "clear.json",
            WINTER_NOON_UTC,
            None,
        ),
        (
            "low sun + adverse but low clouds (winter noon, rain at 50% clouds, below 75% threshold)",
            "rain.json",
            WINTER_NOON_UTC,
            50,  # override fixture clouds to 50% — below dark_cloud_threshold of 75%
        ),
    ])
    def test_not_dark_scenarios(self, description, fixture_name, at, cloud_override):
        if cloud_override is not None:
            data = _load_fixture(fixture_name)
            data["clouds"]["all"] = cloud_override
            w = OpenWeatherLight.from_cache(data, LAT, LON)
        else:
            w = _make_instance(fixture_name)

        result = w.is_dark_outside(dark_elevation_deg=20.0, dark_cloud_threshold=75, at=at)
        assert result is False, (
            f"Expected is_dark_outside() to be False for: {description}, "
            f"but got True; check elevation, adverse condition, and cloud threshold logic."
        )

    def test_below_horizon_always_dark(self, clear):
        """Sun below horizon gives dark regardless of weather."""
        result = clear.is_dark_outside(dark_elevation_deg=20.0, dark_cloud_threshold=75, at=PRE_DAWN_UTC)
        assert result is True, (
            f"Expected is_dark_outside() to be True when sun is below the horizon (pre-dawn), "
            f"but got False; elevation < 0 must always return dark."
        )

    def test_low_sun_overcast_is_dark(self):
        """Low sun (but above horizon) + overcast + high clouds gives dark."""
        data = _load_fixture("overcast.json")
        w = OpenWeatherLight.from_cache(data, LAT, LON)
        # Winter noon: elevation ~19 deg (below 20 deg threshold)
        # overcast (804) is adverse, clouds=95% > 75% threshold, elevation ~19 deg < 20 deg
        result = w.is_dark_outside(dark_elevation_deg=20.0, dark_cloud_threshold=75, at=WINTER_NOON_UTC)
        assert result is True, (
            f"Expected is_dark_outside() to be True for low sun + overcast + high clouds "
            f"(winter noon, ~19 deg elevation, 95% clouds, adverse), "
            f"but got False; all three dark conditions are met."
        )

    def test_low_sun_clear_is_dark(self, clear):
        """Clear sky but sun near the horizon → dark via the low-sun trigger alone.

        No clouds and no adverse conditions, so only the low-sun branch can fire.
        Winter noon elevation is ~19 deg; a 20 deg low-sun threshold makes it count
        as dim indoors regardless of the sky.
        """
        result = clear.is_dark_outside(
            dark_elevation_deg=20.0,
            dark_cloud_threshold=75,
            low_sun_elevation_deg=20.0,
            at=WINTER_NOON_UTC,
        )
        assert result is True, (
            "Expected is_dark_outside() to be True on a clear low-sun day when elevation "
            "is below the low-sun threshold, even with no clouds or adverse conditions."
        )
