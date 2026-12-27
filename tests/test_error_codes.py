"""Short failure causes kept for the CYD display (lamp, weather, CLI)."""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
import requests as requests_lib

from controller.config import Config
from controller.state import _empty_state as default_state, handle_lamp_failure
from nanoleaf.nanoleafLight import NanoleafConnectionError, NanoleafLight
from nanoleaf_cli._formatting import print_error
from weather.openWeather import OpenWeatherLight, WeatherFetchError


def _resp(status, body=""):
    r = MagicMock()
    r.status_code = status
    r.text = body
    return r


@pytest.fixture
def light():
    return NanoleafLight(name="T", ip="192.168.1.100", auth_token="tok")


@pytest.mark.parametrize("side_effect,code", [
    (requests_lib.exceptions.Timeout("t"), "timeout"),
    (requests_lib.exceptions.ConnectionError("c"), "refused"),
    (requests_lib.exceptions.RequestException("r"), "error"),
])
def test_network_failures_keep_cause(light, side_effect, code):
    with patch("requests.request", side_effect=side_effect):
        assert light.power_on() is False
    assert light.last_error_code == code


@pytest.mark.parametrize("status", [401, 403, 500])
def test_http_failures_keep_status(light, status):
    with patch("requests.request", return_value=_resp(status)):
        assert light.get_full_state(retries=0) == {}
    assert light.last_error_code == str(status)


def test_success_clears_cause(light):
    with patch("requests.request", return_value=_resp(401)):
        light.power_on()
    with patch("requests.request", return_value=_resp(204)):
        assert light.power_on() is True
    assert light.last_error_code is None


def test_bad_reply_shape(light):
    with patch("requests.request", return_value=_resp(200, "{}")):
        assert light.get_full_state(retries=0) == {}
    assert light.last_error_code == "bad reply"


def test_lamp_failure_records_code():
    state = default_state()
    now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
    handle_lamp_failure(state, now, Config(), NanoleafConnectionError("x", code="401"))
    assert state["last_error"]["code"] == "401"


def test_lamp_failure_without_code_is_none():
    state = default_state()
    now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
    handle_lamp_failure(state, now, Config(), RuntimeError("x"))
    assert state["last_error"]["code"] is None


def _weather_error(exc):
    with patch("requests.get", side_effect=exc):
        with pytest.raises(WeatherFetchError) as info:
            OpenWeatherLight(1.0, 2.0, "key")
    return info.value.code


def test_weather_key_rejected_is_401():
    resp = MagicMock(status_code=401)
    assert _weather_error(requests_lib.exceptions.HTTPError(response=resp)) == "401"


def test_weather_timeout():
    assert _weather_error(requests_lib.exceptions.Timeout("t")) == "timeout"


def test_print_error_writes_cause_line(capsys):
    with pytest.raises(SystemExit):
        print_error("boom", cause="401")
    err = capsys.readouterr().err
    assert "error: boom" in err and "cause: 401" in err


def test_print_error_without_cause(capsys):
    with pytest.raises(SystemExit):
        print_error("boom")
    assert "cause:" not in capsys.readouterr().err
