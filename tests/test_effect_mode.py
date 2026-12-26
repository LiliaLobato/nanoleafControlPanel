"""Controller tick tests for effect mode (party_mode with kind "effect").

Effect mode reuses the party_mode key and phase. While it is active and the
lamp should be on, the tick must not write to the lamp (any color write ends
a running Nanoleaf effect), but last_applied must still be recorded so a
manual OFF is detected on the next tick.
"""

from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from controller.config import Config, load_profiles
from controller.profiles import calculate_target_profile
from controller.state import _empty_state

UTC = ZoneInfo("UTC")
DEFAULT_CFG = Config()

# Lamp writes that would end a running effect (or reselect one).
WRITE_METHODS = (
    "set_hsb",
    "set_color_temp_and_brightness",
    "write_effect",
    "select_effect",
    "restore_state",
    "power_on",
    "power_off",
)


def dt(hour, minute=0) -> datetime:
    return datetime(2024, 6, 15, hour, minute, tzinfo=UTC)


def _effect_state(now, ends_at, last_power=True, **extra) -> dict:
    """State with an active effect and a fresh last_applied (override detection on)."""
    state = _empty_state()
    state["party_mode"] = {
        "active": True,
        "kind": "effect",
        "effect": "Northern Lights",
        "started_at": (now - timedelta(minutes=10)).isoformat(),
        "ends_at": ends_at.isoformat(),
        "fade_minutes": 0,
        **extra,
    }
    state["last_applied"] = {
        "power": last_power,
        "phase": "party_mode",
        "timestamp": (now - timedelta(minutes=2)).isoformat(),
    }
    return state


def _tick(state_in, now_dt, lamp_on):
    """Run one controller tick with all infrastructure mocked.

    Returns (saved_state, fake_light) so tests can inspect lamp calls.
    """
    from sunrise_sunset_controller import _run
    saved = {}
    fake_light = MagicMock()
    fake_light.get_full_state.return_value = {"on": lamp_on}
    for name in WRITE_METHODS:
        getattr(fake_light, name).return_value = True
    with (
        patch("sunrise_sunset_controller.load_state", return_value=state_in),
        patch("sunrise_sunset_controller.save_state", lambda s: saved.update({"state": s})),
        patch("sunrise_sunset_controller.load_config", return_value=DEFAULT_CFG),
        patch("sunrise_sunset_controller.setup_logging"),
        patch("sunrise_sunset_controller.get_weather", return_value=None),
        patch("sunrise_sunset_controller.NanoleafLight", return_value=fake_light),
    ):
        _run(now_dt)
    return saved.get("state"), fake_light


def _writes(light) -> list:
    return [name for name in WRITE_METHODS if getattr(light, name).called]


class TestEffectModeHold:
    def test_no_lamp_write_across_two_ticks(self):
        state1, light1 = _tick(_effect_state(dt(14, 0), dt(16, 0)), dt(14, 0), lamp_on=True)
        assert _writes(light1) == [], f"tick 1 wrote to the lamp: {_writes(light1)}"

        state2, light2 = _tick(state1, dt(14, 2), lamp_on=True)
        assert _writes(light2) == [], f"tick 2 wrote to the lamp: {_writes(light2)}"
        assert state2["party_mode"]["active"] is True
        assert state2["party_mode"]["kind"] == "effect"

    def test_last_applied_still_updated(self):
        now = dt(14, 0)
        state, _ = _tick(_effect_state(now, dt(16, 0)), now, lamp_on=True)
        la = state["last_applied"]
        assert la["power"] is True
        assert la["phase"] == "party_mode"
        assert la["timestamp"] == now.isoformat()
        assert "profile" in la

    def test_manual_on_during_effect_does_not_write(self):
        """Lamp turned back on by hand: the effect resumes on the lamp; no write."""
        state, light = _tick(
            _effect_state(dt(14, 0), dt(16, 0), last_power=False), dt(14, 0), lamp_on=True,
        )
        assert _writes(light) == []
        assert state["last_applied"]["power"] is True

    def test_kind_effect_without_profile_key_does_not_crash(self):
        now = dt(14, 0)
        state_in = _effect_state(now, dt(16, 0))
        assert "profile" not in state_in["party_mode"]

        profile = calculate_target_profile("party_mode", now, None, DEFAULT_CFG, state_in)
        assert profile == load_profiles()["PARTY"]

        state, light = _tick(state_in, now, lamp_on=True)
        assert state is not None
        assert _writes(light) == []


class TestEffectModeExit:
    def test_manual_off_clears_effect_and_lamp_stays_off(self):
        state, light = _tick(_effect_state(dt(14, 0), dt(16, 0)), dt(14, 0), lamp_on=False)
        assert state["party_mode"] == {"active": False}
        assert state["do_not_disturb_until"] is None, "manual OFF during effect must not set DND"
        assert state["last_applied"]["power"] is False
        assert _writes(light) == [], "lamp is already off; nothing should be sent"

    def test_morning_ramp_clears_effect(self):
        state, light = _tick(_effect_state(dt(6, 15), dt(8, 0)), dt(6, 15), lamp_on=True)
        assert state["party_mode"]["active"] is False
        assert state["last_applied"]["phase"] == "morning_ramp"
        assert _writes(light), "morning ramp must write its color"

    def test_first_tick_after_ends_at_writes_schedule_color(self):
        now = dt(21, 45)
        state_in = _effect_state(now, dt(21, 30))
        state, light = _tick(state_in, now, lamp_on=True)
        assert state["last_applied"]["phase"] == "night_ramp"
        written = [n for n in ("set_hsb", "set_color_temp_and_brightness")
                   if getattr(light, n).called]
        assert written, "schedule color must be written once the effect ends"


class TestPartyColorRegression:
    def test_party_without_kind_still_writes_party_color(self):
        now = dt(14, 0)
        state_in = _empty_state()
        state_in["party_mode"] = {
            "active": True,
            "ends_at": dt(16, 0).isoformat(),
            "fade_minutes": 0,
            "profile": {"mode": "hsb", "hue": 280, "saturation": 90, "brightness": 100},
        }
        state_in["last_applied"] = {
            "power": True, "phase": "party_mode",
            "timestamp": (now - timedelta(minutes=2)).isoformat(),
        }
        state, light = _tick(state_in, now, lamp_on=True)
        light.set_hsb.assert_called_once_with(280, 90, 100, on=None)
        assert state["party_mode"]["active"] is True
        assert state["last_applied"]["phase"] == "party_mode"
