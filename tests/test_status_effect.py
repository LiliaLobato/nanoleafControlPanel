"""Status command output for effect mode.

Effect mode shares the party_mode state key with party color mode and is
told apart by party_mode["kind"] == "effect". Party color entries have no
"kind". The lamp is always mocked and state lives in tmp_path.
"""

import json

import pytest

from tests.test_cli import _FakeStatusLamp, dt, ns, tmp_config, tmp_state  # noqa: F401


@pytest.fixture
def run_status(tmp_config, tmp_state, monkeypatch, capsys):
    """Write party_mode into a fresh state file, run status, return stdout."""
    import controller.state as _state
    import nanoleaf_cli.commands.status as _status

    monkeypatch.setattr(_status, "NanoleafLight", _FakeStatusLamp)
    monkeypatch.delenv("NANOLEAF_IP_ADDRESS", raising=False)
    monkeypatch.delenv("NANOLEAF_AUTH_TOKEN", raising=False)

    def _run(party_mode: dict) -> str:
        state = {**_state._empty_state(), "party_mode": party_mode}
        tmp_state.write_text(json.dumps(state))
        _status.run(ns(verbose=False), now=dt(14, 0))
        return capsys.readouterr().out

    return _run


def _status_line(out: str, label: str):
    """Return the status line starting with the given label, or None."""
    for line in out.splitlines():
        if line.startswith(f"  {label} "):
            return line
    return None


class TestStatusEffectMode:
    def test_effect_line_shown(self, run_status):
        out = run_status({
            "active": True,
            "kind": "effect",
            "effect": "Northern Lights",
            "started_at": "2024-06-15T13:00:00+00:00",
            "ends_at": "2024-06-15T23:30:00+00:00",
            "fade_minutes": 0,
        })
        assert _status_line(out, "effect") == "  effect      ON — Northern Lights, ends 23:30", \
            f"effect mode should print the effect line, got {out!r}"
        assert _status_line(out, "party") is None, \
            f"effect mode must not print the party line, got {out!r}"

    def test_party_line_unchanged_without_kind(self, run_status):
        out = run_status({
            "active": True,
            "profile": {"hue": 300, "saturation": 80, "brightness": 60},
            "started_at": "2024-06-15T13:00:00+00:00",
            "ends_at": "2024-06-15T23:30:00+00:00",
            "fade_minutes": 5,
        })
        assert _status_line(out, "party") == "  party       ON — ends 23:30, fade 5 min", \
            f"kind-less party state should print the original party line, got {out!r}"
        assert _status_line(out, "effect") is None, \
            f"party color mode must not print an effect line, got {out!r}"

    def test_nothing_when_inactive(self, run_status):
        out = run_status({"active": False})
        assert _status_line(out, "party") is None and _status_line(out, "effect") is None, \
            f"inactive party_mode should print neither line, got {out!r}"
