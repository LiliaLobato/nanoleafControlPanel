"""Unit tests for the `nanoleaf-cli effect` command (list, apply, stop).

The lamp is always a fake injected by patching make_light; state.json and
config.json are redirected to tmp_path. No network calls.
"""

import argparse
import json
from datetime import datetime

import pytest

from nanoleaf_cli._args import build_parser

EFFECTS = ["Color Burst", "Flames", "Forest", "Northern Lights",
           "Pulse Pop Beats", "Snowfall"]


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp_config(tmp_path, monkeypatch):
    """Redirect CONFIG_PATH to a temp file and clear the mtime cache."""
    import controller.config as _cfg
    import nanoleaf_cli._config_io as _config_io

    cfg_path = tmp_path / "config.json"
    monkeypatch.setattr(_cfg, "CONFIG_PATH", cfg_path)
    monkeypatch.setattr(_config_io, "_cfg_module", _cfg)
    _cfg._config_cache.clear()
    yield cfg_path
    _cfg._config_cache.clear()


@pytest.fixture
def tmp_state(tmp_path, monkeypatch):
    """Redirect STATE_PATH and STATE_DIR to a temp directory."""
    import controller.state as _state
    monkeypatch.setattr(_state, "STATE_DIR", tmp_path)
    monkeypatch.setattr(_state, "STATE_PATH", tmp_path / "state.json")
    return tmp_path / "state.json"


class FakeEffectLamp:
    """Records calls; configurable effect list, running effect, power and results."""

    def __init__(self, effects=None, selected="*Solid*", on=True,
                 select_ok=True, power_on_ok=True):
        self.effects = list(EFFECTS) if effects is None else effects
        self.selected = selected
        self.on = on
        self.select_ok = select_ok
        self.power_on_ok = power_on_ok
        self.calls: list = []

    def list_effects(self):
        self.calls.append(("list_effects",))
        return None if self.effects is None else list(self.effects)

    def get_selected_effect(self):
        self.calls.append(("get_selected_effect",))
        return self.selected

    def select_effect(self, name):
        self.calls.append(("select_effect", name))
        return self.select_ok

    def get_power(self):
        self.calls.append(("get_power",))
        return self.on

    def power_on(self):
        self.calls.append(("power_on",))
        if self.power_on_ok:
            self.on = True
        return self.power_on_ok

    def names(self):
        return [c[0] for c in self.calls]


@pytest.fixture
def lamp(monkeypatch):
    """Install a FakeEffectLamp behind make_light; tests tweak its attributes."""
    import nanoleaf_cli.commands.effect as _effect
    fake = FakeEffectLamp()
    monkeypatch.setattr(_effect, "make_light", lambda: fake)
    return fake


def now():
    return datetime(2024, 6, 15, 20, 0, 0).astimezone()


def apply_ns(name, until=None):
    return argparse.Namespace(name=name, until=until, verbose=False)


def read_pm(state_path):
    return json.loads(state_path.read_text())["party_mode"]


def write_pm(state_path, pm):
    state_path.write_text(json.dumps({"party_mode": pm}))


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------

class TestEffectArgs:
    def test_subcommands_route_to_handlers(self):
        from nanoleaf_cli.commands import effect

        p = build_parser()
        assert p.parse_args(["effect", "list"]).func is effect.run_list
        a = p.parse_args(["effect", "apply", "Northern Lights", "--until", "23:30"])
        assert a.func is effect.run_apply
        assert (a.name, a.until) == ("Northern Lights", "23:30")
        a = p.parse_args(["effect", "apply", "Flames"])
        assert a.until is None, "--until should default to None (config default applies)"
        assert p.parse_args(["effect", "stop"]).func is effect.run_stop

    def test_missing_action_or_name_exits(self):
        p = build_parser()
        with pytest.raises(SystemExit):
            p.parse_args(["effect"])
        with pytest.raises(SystemExit):
            p.parse_args(["effect", "apply"])
        with pytest.raises(SystemExit):
            p.parse_args(["effect", "bogus"])

    def test_effect_has_no_fade_flags(self):
        with pytest.raises(SystemExit):
            build_parser().parse_args(["effect", "apply", "Flames", "--fade", "true"])


# ---------------------------------------------------------------------------
# effect list
# ---------------------------------------------------------------------------

class TestEffectList:
    def test_prints_names_and_marks_running(self, lamp, capsys):
        from nanoleaf_cli.commands.effect import run_list
        lamp.selected = "Northern Lights"

        run_list(argparse.Namespace())

        lines = capsys.readouterr().out.splitlines()
        assert [ln.strip() for ln in lines] == [
            "Color Burst", "Flames", "Forest", "Northern Lights (running)",
            "Pulse Pop Beats", "Snowfall",
        ]

    def test_solid_color_marks_nothing(self, lamp, capsys):
        from nanoleaf_cli.commands.effect import run_list

        run_list(argparse.Namespace())

        assert "(running)" not in capsys.readouterr().out

    def test_unreadable_list_exits_with_error(self, lamp, capsys):
        from nanoleaf_cli.commands.effect import run_list
        lamp.effects = None

        with pytest.raises(SystemExit) as exc:
            run_list(argparse.Namespace())

        assert exc.value.code == 1
        assert "effect list" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# effect apply
# ---------------------------------------------------------------------------

class TestEffectApply:
    def test_exact_match_selects_and_saves_effect_state(self, lamp, tmp_config, tmp_state, capsys):
        from nanoleaf_cli.commands.effect import run_apply

        run_apply(apply_ns("Northern Lights", until="23:30"), now=now())

        assert ("select_effect", "Northern Lights") in lamp.calls
        assert "power_on" not in lamp.names(), "lamp already on: no power_on"
        pm = read_pm(tmp_state)
        assert set(pm) == {"active", "kind", "effect", "started_at", "ends_at", "fade_minutes"}
        assert pm["active"] is True
        assert pm["kind"] == "effect"
        assert pm["effect"] == "Northern Lights"
        assert pm["fade_minutes"] == 0
        assert pm["started_at"] == now().isoformat()
        ends_at = datetime.fromisoformat(pm["ends_at"])
        assert (ends_at.hour, ends_at.minute, ends_at.date()) == (23, 30, now().date())
        out = capsys.readouterr().out
        assert "✓ Effect mode ON: Northern Lights until 23:30" in out

    def test_case_insensitive_name_normalized_to_lamp_spelling(self, lamp, tmp_config, tmp_state):
        from nanoleaf_cli.commands.effect import run_apply

        run_apply(apply_ns("northern LIGHTS", until="23:30"), now=now())

        assert ("select_effect", "Northern Lights") in lamp.calls
        assert read_pm(tmp_state)["effect"] == "Northern Lights"

    def test_unknown_name_errors_lists_valid_and_writes_nothing(self, lamp, tmp_config, tmp_state, capsys):
        from nanoleaf_cli.commands.effect import run_apply

        with pytest.raises(SystemExit):
            run_apply(apply_ns("Aurora"), now=now())

        err = capsys.readouterr().err
        assert "Aurora" in err and "Northern Lights" in err and "Snowfall" in err
        assert "select_effect" not in lamp.names()
        assert not tmp_state.exists(), "no state should be saved for an unknown effect"

    def test_unreadable_list_errors_before_select(self, lamp, tmp_config, tmp_state):
        from nanoleaf_cli.commands.effect import run_apply
        lamp.effects = None

        with pytest.raises(SystemExit):
            run_apply(apply_ns("Flames"), now=now())

        assert "select_effect" not in lamp.names()
        assert not tmp_state.exists()

    def test_lamp_off_powers_on_before_select(self, lamp, tmp_config, tmp_state):
        from nanoleaf_cli.commands.effect import run_apply
        lamp.on = False

        run_apply(apply_ns("Flames", until="23:30"), now=now())

        names = lamp.names()
        assert "power_on" in names and "select_effect" in names
        assert names.index("power_on") < names.index("select_effect")
        assert read_pm(tmp_state)["effect"] == "Flames"

    def test_power_on_failure_errors_without_select(self, lamp, tmp_config, tmp_state):
        from nanoleaf_cli.commands.effect import run_apply
        lamp.on = False
        lamp.power_on_ok = False

        with pytest.raises(SystemExit):
            run_apply(apply_ns("Flames"), now=now())

        assert "select_effect" not in lamp.names()
        assert not tmp_state.exists()

    def test_select_failure_saves_no_state(self, lamp, tmp_config, tmp_state, capsys):
        from nanoleaf_cli.commands.effect import run_apply
        lamp.select_ok = False
        write_pm(tmp_state, {"active": False})

        with pytest.raises(SystemExit) as exc:
            run_apply(apply_ns("Flames"), now=now())

        assert exc.value.code == 1
        assert read_pm(tmp_state) == {"active": False}, "state must be unchanged on select failure"
        assert "Flames" in capsys.readouterr().err

    def test_until_in_past_rolls_to_tomorrow(self, lamp, tmp_config, tmp_state):
        from nanoleaf_cli.commands.effect import run_apply

        run_apply(apply_ns("Flames", until="19:00"), now=now())

        ends_at = datetime.fromisoformat(read_pm(tmp_state)["ends_at"])
        assert ends_at > now() and (ends_at.hour, ends_at.minute) == (19, 0)

    def test_no_until_uses_party_default_end(self, lamp, tmp_config, tmp_state):
        from controller.config import load_config
        from nanoleaf_cli.commands.effect import run_apply

        run_apply(apply_ns("Flames"), now=now())

        t = load_config().party_default_end
        ends_at = datetime.fromisoformat(read_pm(tmp_state)["ends_at"])
        assert (ends_at.hour, ends_at.minute) == (t.hour, t.minute)
        assert ends_at > now()

    def test_invalid_until_errors_before_any_lamp_call(self, lamp, tmp_config, tmp_state):
        from nanoleaf_cli.commands.effect import run_apply

        with pytest.raises(SystemExit):
            run_apply(apply_ns("Flames", until="25:99"), now=now())

        assert lamp.calls == []
        assert not tmp_state.exists()


# ---------------------------------------------------------------------------
# effect stop
# ---------------------------------------------------------------------------

class TestEffectStop:
    def test_stops_active_effect(self, tmp_state, capsys):
        from nanoleaf_cli.commands.effect import run_stop
        write_pm(tmp_state, {"active": True, "kind": "effect", "effect": "Flames",
                             "started_at": now().isoformat(),
                             "ends_at": now().isoformat(), "fade_minutes": 0})

        run_stop(argparse.Namespace())

        assert read_pm(tmp_state) == {"active": False}
        assert "✓ effect mode stopped" in capsys.readouterr().out

    def test_leaves_party_color_session_alone(self, tmp_state, capsys):
        from nanoleaf_cli.commands.effect import run_stop
        party = {"active": True, "started_at": now().isoformat(),
                 "ends_at": now().isoformat(), "fade_minutes": 30,
                 "profile": {"hue": 300, "saturation": 100, "brightness": 80}}
        write_pm(tmp_state, party)

        run_stop(argparse.Namespace())

        assert read_pm(tmp_state) == party, "party color mode must not be stopped"
        assert "effect mode is not active" in capsys.readouterr().out

    def test_inactive_reports_not_active(self, tmp_state, capsys):
        from nanoleaf_cli.commands.effect import run_stop

        run_stop(argparse.Namespace())
        assert "effect mode is not active" in capsys.readouterr().out

        write_pm(tmp_state, {"active": False})
        run_stop(argparse.Namespace())
        assert "effect mode is not active" in capsys.readouterr().out
        assert read_pm(tmp_state) == {"active": False}
