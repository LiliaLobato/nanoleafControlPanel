"""openWeather.py

OpenWeather API wrapper for the Nanoleaf Sunrise/Sunset Controller.

Provides weather data, adverse condition detection, sun position calculation,
and darkness evaluation. Designed to be imported without side effects;
all test/demo code is behind if __name__ == "__main__".
"""

import math
import os
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Any, Optional

import requests
from dotenv import load_dotenv

from weather.noaa_solar import get_sun_elevation as _noaa_elevation
from weather.noaa_solar import get_sun_azimuth as _noaa_azimuth


# Condition codes that indicate reduced outdoor light
class WeatherFetchError(Exception):
    """Network or HTTP failure when calling the OpenWeather API.

    code is a short cause for the CYD display: "timeout", "refused", "error",
    "bad reply" or the HTTP status as text ("401" means the API key was rejected).
    """

    def __init__(self, message: str = "", code: str = "error"):
        super().__init__(message)
        self.code = code


_ADVERSE_CODE_RANGES = [
    (200, 299),  # Thunderstorm
    (300, 399),  # Drizzle
    (500, 599),  # Rain
    (600, 699),  # Snow
    (700, 799),  # Atmosphere (fog, mist, haze, smoke, etc.)
]
_ADVERSE_CLOUD_CODES = {803, 804}  # broken clouds, overcast


def estimate_window_illuminance(
    elevation_deg: float,
    azimuth_deg: float,
    clouds_pct: float,
    adverse: bool,
    window_az: float,
    obstruction_deg: float,
) -> float:
    """Estimate the illuminance (lux) the window actually receives.

    Physically-structured but approximate model. It splits clear-sky global
    horizontal illuminance into a beam (direct) and a diffuse (skylight)
    component, then projects each onto a vertical window of a given orientation,
    accounting for the obstruction (buildings) in front of it. The coefficients
    are the agreed starting point; the model is deterministic (no randomness).

    Parameters
    ----------
    elevation_deg : float
        Sun elevation angle in degrees (<=0 means below the horizon -> 0 lux).
    azimuth_deg : float
        Sun azimuth in degrees clockwise from true North.
    clouds_pct : float
        Cloud cover percentage 0-100.
    adverse : bool
        Whether the condition code implies rain/snow/fog (further dims light).
    window_az : float
        Direction the window glass faces, degrees from North.
    obstruction_deg : float
        Elevation angle below which the window's view is blocked.
    """
    if elevation_deg <= 0:
        return 0.0
    elev = math.radians(elevation_deg)
    # 1. Clear-sky global horizontal illuminance (lux)
    E_ghi = 128000.0 * math.sin(elev)
    # 2. Cloud / condition attenuation (overcast cuts ~75%, clear ~0%)
    c = max(0.0, min(1.0, clouds_pct / 100.0))
    atten = 1.0 - 0.75 * (c ** 2)
    if adverse:
        atten *= 0.6  # rain/snow/fog condition codes further cut light
    E_ghi *= atten
    # 3. Diffuse fraction rises as the sun gets lower and the sky cloudier
    df = max(0.0, min(1.0, 0.15 + 0.85 * c + 0.4 * max(0.0, (20.0 - elevation_deg)) / 20.0))
    df = min(df, 1.0)
    E_dir_h = E_ghi * (1.0 - df)  # beam on horizontal
    E_dif_h = E_ghi * df          # diffuse on horizontal
    # 4. DIRECT term reaches the window only if the sun is in front of it AND
    #    above the obstruction.
    az_diff = abs(((azimuth_deg - window_az + 180) % 360) - 180)  # 0..180
    if az_diff < 85.0 and elevation_deg > obstruction_deg:
        # Project the beam onto the vertical window plane, reduced by how
        # off-axis the sun is.
        direct = E_dir_h * math.cos(elev) * math.cos(math.radians(az_diff)) / max(math.sin(elev), 1e-3)
        direct = max(0.0, direct)
    else:
        direct = 0.0
    # 5. DIFFUSE term: a vertical window sees ~half the sky dome, reduced by the
    #    obstruction.
    sky_view = max(0.0, (90.0 - obstruction_deg) / 90.0) * 0.5
    diffuse = E_dif_h * sky_view
    return direct + diffuse


class Timezone:
    def __init__(self, raw_data: dict):
        self.utc_offset = raw_data["timezone"]
        self.sunrise_ts = raw_data["sys"]["sunrise"]
        self.sunset_ts = raw_data["sys"]["sunset"]


class Weather:
    def __init__(self, raw_data: dict):
        self.condition_id = raw_data["weather"][0]["id"]
        self.clouds = raw_data["clouds"]["all"]


class OpenWeatherLight:
    """Wrapper around the OpenWeather Current Weather API.

    Construct via __init__ (live API call) or from_cache (cached raw JSON).
    """

    def __init__(
        self,
        latitude: float,
        longitude: float,
        auth_token: str = "",
        units: str = "metric",
    ):
        self.latitude = float(latitude)
        self.longitude = float(longitude)
        self.auth_token = auth_token
        self.units = units

        raw_data = self._fetch()
        self._init_from_raw(raw_data)

    def _fetch(self) -> dict[str, Any]:
        """Make the live API call and return raw JSON.

        The auth token is kept out of the exception message so it does not
        appear in log files.

        :raises WeatherFetchError: on any network or HTTP failure
        """
        url = (
            f"https://api.openweathermap.org/data/2.5/weather"
            f"?lat={self.latitude}&lon={self.longitude}"
            f"&units={self.units}&appid={self.auth_token}"
        )
        try:
            response = requests.get(url, timeout=(3, 5))
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as exc:
            if isinstance(exc, requests.exceptions.HTTPError) and exc.response is not None:
                code = str(exc.response.status_code)
            elif isinstance(exc, requests.exceptions.Timeout):
                code = "timeout"
            elif isinstance(exc, requests.exceptions.ConnectionError):
                code = "refused"
            else:
                code = "error"
            raise WeatherFetchError(
                f"Weather API request failed (lat={self.latitude}, lon={self.longitude})",
                code=code,
            ) from exc

    def _init_from_raw(self, raw_data: dict[str, Any]) -> None:
        """Populate all fields from a raw API response dict.

        :raises WeatherFetchError: if raw_data is missing expected keys
        """
        try:
            self.raw_data = raw_data
            self.is_valid = True
            self.timestamp = raw_data["dt"]
            self.name = raw_data.get("name", "")
            self.timezone = Timezone(raw_data)
            self.weather = Weather(raw_data)
        except KeyError as exc:
            raise WeatherFetchError(
                f"Weather data missing expected field: {exc}", code="bad reply"
            ) from exc

    @classmethod
    def from_cache(
        cls,
        raw_data: dict,
        latitude: float,
        longitude: float,
    ) -> "OpenWeatherLight":
        """Reconstruct from cached raw API JSON without making a network call."""
        instance = cls.__new__(cls)
        instance.latitude = float(latitude)
        instance.longitude = float(longitude)
        instance.auth_token = ""
        instance.units = "metric"
        instance._init_from_raw(raw_data)
        return instance

    # --- Adverse conditions ---

    def has_adverse_conditions(self) -> bool:
        """True if weather condition code implies reduced outdoor light.

        Triggers on: Thunderstorm (2xx), Drizzle (3xx), Rain (5xx), Snow (6xx),
        Atmosphere/fog/mist/haze (7xx), broken/overcast clouds (803 to 804).
        Does NOT trigger on: Clear (800), few/scattered clouds (801 to 802).
        """
        code = self.weather.condition_id
        for low, high in _ADVERSE_CODE_RANGES:
            if low <= code <= high:
                return True
        return code in _ADVERSE_CLOUD_CODES

    # --- Sunrise / sunset ---

    def get_sunrise_dt(self, tz: dt_timezone = dt_timezone.utc) -> datetime:
        """Sunrise as a tz-aware datetime in the given timezone."""
        return datetime.fromtimestamp(self.timezone.sunrise_ts, tz=dt_timezone.utc).astimezone(tz)

    def get_sunset_dt(self, tz: dt_timezone = dt_timezone.utc) -> datetime:
        """Sunset as a tz-aware datetime in the given timezone."""
        return datetime.fromtimestamp(self.timezone.sunset_ts, tz=dt_timezone.utc).astimezone(tz)

    def get_adjusted_sunset(
        self,
        cloud_threshold: int = 60,
        offset_min: int = 30,
        offset_max: int = 75,
        tz: dt_timezone = dt_timezone.utc,
    ) -> datetime:
        """Sunset adjusted earlier based on cloud cover %.

        Linear interpolation from offset_min (at threshold) to offset_max (at 100%).
        Returns raw sunset if cloud cover < threshold or no adverse conditions.
        When cloud_threshold >= 100 the full offset_max is applied immediately.
        """
        sunset = self.get_sunset_dt(tz=tz)
        cloud_pct = self.weather.clouds

        if not self.has_adverse_conditions() or cloud_pct < cloud_threshold:
            return sunset

        if cloud_threshold >= 100:
            return sunset - timedelta(minutes=offset_max)

        # Linear interpolation: threshold% → offset_min, 100% → offset_max.
        # Clamp t to 1.0 in case cloud_pct > 100 (malformed API response).
        t = min((cloud_pct - cloud_threshold) / (100 - cloud_threshold), 1.0)
        offset_minutes = offset_min + (offset_max - offset_min) * t
        return sunset - timedelta(minutes=offset_minutes)

    # --- Sun elevation (NOAA formula) ---

    def get_sun_elevation(self, at: Optional[datetime] = None) -> float:
        """Sun elevation angle in degrees at the given time (or now).

        Pure math from lat/lon/UTC datetime, no API call.
        Uses the NOAA solar position algorithm.
        """
        return _noaa_elevation(self.latitude, self.longitude, at=at)

    def get_sun_azimuth(self, at: Optional[datetime] = None) -> float:
        """Sun azimuth in degrees clockwise from true North at the given time (or now).

        Pure math from lat/lon/UTC datetime, no API call.
        Uses the NOAA solar position algorithm.
        """
        return _noaa_azimuth(self.latitude, self.longitude, at=at)

    # --- Darkness detection (estimated-received-illuminance model) ---

    def estimate_received_illuminance(
        self,
        window_azimuth_deg: float,
        window_obstruction_deg: float,
        at: Optional[datetime] = None,
    ) -> float:
        """Estimated illuminance (lux) this window receives at the given time.

        Thin wrapper that supplies the current sun position (elevation + azimuth)
        and sky conditions to :func:`estimate_window_illuminance`.
        """
        return estimate_window_illuminance(
            elevation_deg=self.get_sun_elevation(at=at),
            azimuth_deg=self.get_sun_azimuth(at=at),
            clouds_pct=self.weather.clouds,
            adverse=self.has_adverse_conditions(),
            window_az=window_azimuth_deg,
            obstruction_deg=window_obstruction_deg,
        )

    def is_dark_outside(
        self,
        window_azimuth_deg: float,
        window_obstruction_deg: float,
        dark_lux_setpoint: float,
        at: Optional[datetime] = None,
    ) -> bool:
        """True if the estimated illuminance the window receives is below setpoint.

        Estimates the lux actually reaching the window from the sun position
        (elevation + azimuth), cloud cover, adverse conditions, and the window's
        orientation and obstruction, then declares darkness when that estimate is
        below ``dark_lux_setpoint`` (the caller passes the current season's
        setpoint). Below-horizon sun yields 0 lux, so night is always dark.
        """
        estimate = self.estimate_received_illuminance(
            window_azimuth_deg, window_obstruction_deg, at=at
        )
        return estimate < dark_lux_setpoint


# --- Module entry point (demo / manual testing only) ---

if __name__ == "__main__":
    load_dotenv()  # searches upward from CWD, finds project-root .env

    LATITUDE = os.getenv("OPENWEATHER_LATITUDE")
    LONGITUDE = os.getenv("OPENWEATHER_LONGITUDE")
    AUTH_TOKEN = os.getenv("OPENWEATHER_AUTH_TOKEN")

    my_weather = OpenWeatherLight(LATITUDE, LONGITUDE, AUTH_TOKEN)

    print(f"Location: {my_weather.name}")
    print(f"Condition ID: {my_weather.weather.condition_id}")
    print(f"Clouds: {my_weather.weather.clouds}%")
    print(f"Adverse conditions: {my_weather.has_adverse_conditions()}")
    print(f"Sunrise: {my_weather.get_sunrise_dt()}")
    print(f"Sunset: {my_weather.get_sunset_dt()}")
    print(f"Adjusted sunset: {my_weather.get_adjusted_sunset()}")
    print(f"Sun elevation: {my_weather.get_sun_elevation():.1f} deg")
    print(f"Sun azimuth: {my_weather.get_sun_azimuth():.1f} deg")
    est = my_weather.estimate_received_illuminance(330.0, 25.0)
    print(f"Estimated window illuminance: {est:.0f} lux")
    print(f"Dark outside (winter setpoint 5400): {my_weather.is_dark_outside(330.0, 25.0, 5400.0)}")
