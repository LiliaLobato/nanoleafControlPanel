"""Tests for sun elevation calculation and Julian date helper."""

from datetime import datetime, timedelta, timezone
from math import asin, atan2, cos, degrees, radians, sin

import pytest

from weather.noaa_solar import _julian_date
from tests.conftest import LAT, LON, _make_instance, needs_location


def _almanac_elevation(t, lat, lon):
    """Sun elevation by the Astronomical Almanac low precision formula, independent of noaa_solar."""
    n = (t - datetime(2000, 1, 1, 12, tzinfo=timezone.utc)).total_seconds() / 86400
    g = radians(357.528 + 0.9856003 * n)
    ecl = radians(280.460 + 0.9856474 * n + 1.915 * sin(g) + 0.020 * sin(2 * g))
    tilt = radians(23.439 - 4e-7 * n)
    ra, dec = atan2(cos(tilt) * sin(ecl), cos(ecl)), asin(sin(tilt) * sin(ecl))
    hour = radians((18.697374558 + 24.06570982441908 * n) % 24 * 15 + lon) - ra
    return degrees(asin(sin(radians(lat)) * sin(dec) + cos(radians(lat)) * cos(dec) * cos(hour)))


def _solar(year, month, day, hour):
    """UTC time of a mean solar hour at the configured longitude."""
    return datetime(year, month, day, tzinfo=timezone.utc) + timedelta(hours=hour - LON / 15)


class TestSunElevation:
    """Cross-check against an independent formula, at the location in the local .env (0, 0 without one)."""

    def _make_weather(self):
        return _make_instance("clear.json")

    @pytest.mark.parametrize("day", [(2025, 3, 20), (2025, 6, 21), (2025, 9, 22), (2025, 12, 21)])
    @pytest.mark.parametrize("hour", [0, 6, 9, 12, 15, 18])
    def test_known_elevations(self, day, hour):
        at = _solar(*day, hour)
        elevation = self._make_weather().get_sun_elevation(at=at)
        off = abs(elevation - _almanac_elevation(at, LAT, LON))
        assert off < 0.5, f"{day} solar hour {hour}: NOAA formula is {off:.2f} deg off the independent one"

    @needs_location
    def test_noon_is_higher_in_local_summer(self):
        w = self._make_weather()
        june, december = (w.get_sun_elevation(at=_solar(2025, m, 21, 12)) for m in (6, 12))
        assert (june > december) == (LAT > 0)

    def test_below_horizon_negative(self):
        """At solar midnight on an equinox the sun is below the horizon."""
        assert self._make_weather().get_sun_elevation(at=_solar(2025, 3, 20, 0)) < 0

    def test_rejects_naive_datetime(self):
        """Must raise ValueError for naive (non-tz-aware) datetime."""
        w = self._make_weather()
        with pytest.raises(ValueError, match="timezone-aware"):
            w.get_sun_elevation(at=datetime(2025, 6, 21, 12, 0, 0))

    def test_defaults_to_now(self):
        """Calling with no argument should return a float (uses current time)."""
        w = self._make_weather()
        elev = w.get_sun_elevation()
        assert isinstance(elev, float), (
            f"Expected get_sun_elevation() with no args to return a float, "
            f"got {type(elev).__name__}; the default 'at=None' path must resolve to now."
        )
        assert -90 <= elev <= 90, (
            f"Expected sun elevation to be between -90 and 90 deg, "
            f"got {elev:.2f} deg; result is physically impossible."
        )


class TestJulianDate:
    """Tests for the internal _julian_date helper.

    _julian_date accepts any datetime (naive or aware) and uses .hour/.minute/.second
    directly. The public get_sun_elevation() converts to UTC before calling it, so the
    public API is safe. Passing a naive datetime to _julian_date is unsupported — it
    will produce a result as if the time were UTC, which is silently wrong for non-UTC
    inputs. No test covers the naive-datetime path because it is an unsupported usage;
    this comment documents the implicit contract.
    """

    def test_j2000_epoch(self):
        """J2000.0 epoch (2000-01-01 12:00 UTC) should be JD 2451545.0."""
        j2000 = datetime(2000, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        jd = _julian_date(j2000)
        assert abs(jd - 2451545.0) < 0.0001, (
            f"Expected JD 2451545.0 for J2000.0 epoch, "
            f"got {jd:.4f}; Julian date formula is incorrect for this reference point."
        )

    def test_known_date(self):
        """2025-06-21 00:00 UTC should give a known JD value near 2460847.5."""
        dt = datetime(2025, 6, 21, 0, 0, 0, tzinfo=timezone.utc)
        jd = _julian_date(dt)
        assert abs(jd - 2460847.5) < 0.01, (
            f"Expected JD ~2460847.5 for 2025-06-21 00:00 UTC, "
            f"got {jd:.4f}; Julian date formula produced an unexpected result."
        )
