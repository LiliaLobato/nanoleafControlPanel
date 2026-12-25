"""Tests for the estimated-received-illuminance darkness model.

Covers get_sun_azimuth, estimate_window_illuminance, OpenWeatherLight.is_dark_outside
(new illuminance-based signature), and the seasonal setpoint selection.
"""

from datetime import datetime, timezone

import pytest

from weather.noaa_solar import get_sun_azimuth, get_sun_elevation
from weather.openWeather import OpenWeatherLight, estimate_window_illuminance
from controller.config import Config
from controller.dateTime import current_season, season_dark_lux_setpoint
from tests.conftest import _load_fixture, _make_instance, LAT, LON

# Shared datetimes used across tests
SUMMER_NOON_UTC = datetime(2025, 6, 21, 19, 0, 0, tzinfo=timezone.utc)
WINTER_NOON_UTC = datetime(2025, 12, 21, 20, 0, 0, tzinfo=timezone.utc)   # ~19 deg, az ~178
WINTER_MORNING_UTC = datetime(2025, 12, 21, 17, 0, 0, tzinfo=timezone.utc)  # az < 180
WINTER_AFTERNOON_UTC = datetime(2025, 12, 21, 23, 0, 0, tzinfo=timezone.utc)  # az > 180

# Window / model constants (user's room: one N–NW window, 2nd floor, tall bldgs in front)
WIN_AZ = 330.0
WIN_OBSTRUCTION = 25.0
WINTER_SETPOINT = 5400.0
SUMMER_SETPOINT = 2700.0


def _patched_instance(fixture_name, elevation, azimuth):
    """Build a weather instance with sun elevation/azimuth pinned (no NOAA/date dependence)."""
    w = _make_instance(fixture_name)
    w.get_sun_elevation = lambda at=None: elevation
    w.get_sun_azimuth = lambda at=None: azimuth
    return w


class TestSunAzimuth:
    """get_sun_azimuth returns sensible compass directions (deg clockwise from N)."""

    def test_near_solar_noon_is_south(self):
        az = get_sun_azimuth(LAT, LON, at=WINTER_NOON_UTC)
        assert abs(az - 180.0) <= 8.0, f"near solar noon az should be ~180 (S), got {az:.1f}"

    def test_morning_is_east_of_south(self):
        az = get_sun_azimuth(LAT, LON, at=WINTER_MORNING_UTC)
        assert az < 180.0, f"morning az should be < 180 (toward E/SE), got {az:.1f}"

    def test_afternoon_is_west_of_south(self):
        az = get_sun_azimuth(LAT, LON, at=WINTER_AFTERNOON_UTC)
        assert az > 180.0, f"afternoon az should be > 180 (toward W/SW), got {az:.1f}"


class TestEstimateWindowIlluminance:
    """Structural / monotonicity sanity checks on the model function."""

    def test_below_horizon_is_zero(self):
        assert estimate_window_illuminance(-5, 330, 0, False, WIN_AZ, WIN_OBSTRUCTION) == 0.0

    def test_direct_gated_off_when_sun_not_in_front(self):
        """Sun >85 deg off the window azimuth -> no direct beam (only diffuse)."""
        in_arc = estimate_window_illuminance(40, WIN_AZ, 0, False, WIN_AZ, WIN_OBSTRUCTION)
        out_arc = estimate_window_illuminance(40, 180, 0, False, WIN_AZ, WIN_OBSTRUCTION)  # az_diff=150
        assert out_arc < in_arc, "out-of-arc sun must contribute less than in-arc sun"

    def test_direct_gated_off_below_obstruction(self):
        """Sun below the obstruction angle -> no direct beam even if in front."""
        below = estimate_window_illuminance(20, WIN_AZ, 0, False, WIN_AZ, WIN_OBSTRUCTION)  # 20<25
        diffuse_only = estimate_window_illuminance(20, 180, 0, False, WIN_AZ, WIN_OBSTRUCTION)
        assert below == pytest.approx(diffuse_only), "below-obstruction must be diffuse-only"

    def test_higher_sun_more_diffuse_lux(self):
        """Higher sun yields more diffuse skylight.

        Tested in the out-of-arc (diffuse-only) regime: a higher sun brightens
        the whole sky dome. (The DIRECT beam on a VERTICAL window actually falls
        as the sun climbs — grazing light hits the glass more squarely — so
        in-arc "higher = brighter" does not hold; that is a real property of the
        vertical-window projection, not a bug.)
        """
        lo = estimate_window_illuminance(30, 180, 0, False, WIN_AZ, WIN_OBSTRUCTION)  # out of arc
        hi = estimate_window_illuminance(60, 180, 0, False, WIN_AZ, WIN_OBSTRUCTION)
        assert hi > lo

    def test_more_clouds_less_lux(self):
        """With the sun in front of the window, more cloud -> less received lux.

        (An out-of-arc window can see MORE light under cloud, because an overcast
        dome is a uniformly bright diffuse source while a clear sky sends most of
        its light as a beam that misses the window — so this is tested in-arc.)
        """
        clear = estimate_window_illuminance(40, WIN_AZ, 0, False, WIN_AZ, 0.0)
        cloudy = estimate_window_illuminance(40, WIN_AZ, 90, False, WIN_AZ, 0.0)
        assert cloudy < clear


class TestIsDarkOutside:
    """is_dark_outside with the new illuminance-based signature."""

    def test_winter_anchor_is_dark(self):
        """User's winter anchor: clear, elev ~13, az ~205 (SW) -> below winter setpoint."""
        w = _patched_instance("clear.json", elevation=13.0, azimuth=205.0)
        assert w.is_dark_outside(WIN_AZ, WIN_OBSTRUCTION, WINTER_SETPOINT) is True

    def test_bright_summer_is_not_dark(self):
        """Bright summer-like reference: clear, elev ~55, az ~180 -> above winter setpoint."""
        w = _patched_instance("clear.json", elevation=55.0, azimuth=180.0)
        assert w.is_dark_outside(WIN_AZ, WIN_OBSTRUCTION, WINTER_SETPOINT) is False

    def test_overcast_moderate_elevation_is_dark(self):
        """Genuinely dark overcast sky reads dark even at a moderate sun elevation."""
        # overcast.json: code 804 (adverse), clouds 95%
        w = _patched_instance("overcast.json", elevation=30.0, azimuth=180.0)
        assert w.is_dark_outside(WIN_AZ, WIN_OBSTRUCTION, WINTER_SETPOINT) is True

    def test_night_always_dark(self, clear):
        """Below-horizon sun -> 0 lux -> always dark regardless of sky."""
        w = _patched_instance("clear.json", elevation=-8.0, azimuth=90.0)
        assert w.is_dark_outside(WIN_AZ, WIN_OBSTRUCTION, WINTER_SETPOINT) is True

    def test_estimate_received_illuminance_uses_sun_position(self):
        w = _patched_instance("clear.json", elevation=13.0, azimuth=205.0)
        est = w.estimate_received_illuminance(WIN_AZ, WIN_OBSTRUCTION)
        assert est == pytest.approx(
            estimate_window_illuminance(13.0, 205.0, w.weather.clouds,
                                        w.has_adverse_conditions(), WIN_AZ, WIN_OBSTRUCTION)
        )


class TestSeasonSelection:
    """current_season handles the wrap-around winter range and picks the right setpoint."""

    @pytest.fixture
    def config(self):
        return Config()

    @pytest.mark.parametrize("month, day, expected", [
        (1, 15, "winter"),    # mid-winter
        (7, 15, "summer"),    # mid-summer
        (10, 1, "winter"),    # winter_start boundary (inclusive)
        (3, 31, "winter"),    # winter_end boundary (inclusive)
        (4, 1, "summer"),     # day after winter_end
        (9, 30, "summer"),    # day before winter_start
    ])
    def test_current_season(self, config, month, day, expected):
        now = datetime(2025, month, day, 12, 0, tzinfo=timezone.utc)
        assert current_season(now, config) == expected

    def test_setpoint_selected_per_season(self, config):
        jan = datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc)
        jul = datetime(2025, 7, 15, 12, 0, tzinfo=timezone.utc)
        assert season_dark_lux_setpoint(jan, config) == config.winter_dark_lux_setpoint
        assert season_dark_lux_setpoint(jul, config) == config.summer_dark_lux_setpoint

    def test_winter_anchor_dark_under_winter_setpoint(self, config):
        w = _patched_instance("clear.json", elevation=13.0, azimuth=205.0)
        setpoint = config.winter_dark_lux_setpoint
        assert w.is_dark_outside(config.window_azimuth_deg, config.window_obstruction_deg, setpoint) is True

    def test_summer_midday_not_dark_under_summer_setpoint(self, config):
        w = _patched_instance("clear.json", elevation=55.0, azimuth=180.0)
        setpoint = config.summer_dark_lux_setpoint
        assert w.is_dark_outside(config.window_azimuth_deg, config.window_obstruction_deg, setpoint) is False
