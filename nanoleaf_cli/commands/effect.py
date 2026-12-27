"""effect command — list the lamp's saved effects, hold one until a time, stop.

Effect mode reuses the party_mode state slot with ``kind: "effect"``. The CLI
selects the effect once; the controller then leaves the lamp alone until
``ends_at`` and lets the normal schedule take over afterwards.
"""

from datetime import datetime
from typing import Optional

from controller.config import load_config
from controller.state import load_state, save_state
from nanoleaf_cli._formatting import confirm_effect, print_error
from nanoleaf_cli._lamp_factory import make_light
from nanoleaf_cli.commands.party import _resolve_ends_at


def run_list(args, now=None):
    """Print the lamp's effect names, marking the running one."""
    light = make_light()
    names = light.list_effects()
    if names is None:
        print_error("could not read the effect list — check connection and auth token",
                    cause=getattr(light, "last_error_code", None))
        return
    if not names:
        print("  no effects saved on the lamp")
        return
    running = light.get_selected_effect()
    for name in names:
        marker = " (running)" if name == running else ""
        print(f"  {name}{marker}")


def _match_effect(requested: str, names: list[str]) -> Optional[str]:
    """Return the lamp's spelling of requested: exact match, then case-insensitive."""
    if requested in names:
        return requested
    folded = requested.casefold()
    for name in names:
        if name.casefold() == folded:
            return name
    return None


def run_apply(args, now=None):
    """Select an effect on the lamp and hold it until --until (or the party default end)."""
    config = load_config()
    if now is None:
        now = datetime.now().astimezone()
    ends_at = _resolve_ends_at(args, config, now)

    light = make_light()
    names = light.list_effects()
    if names is None:
        print_error("could not read the effect list — check connection and auth token",
                    cause=getattr(light, "last_error_code", None))
        return
    name = _match_effect(args.name, names)
    if name is None:
        valid = ", ".join(names) if names else "(none saved on the lamp)"
        print_error(f"unknown effect {args.name!r}; valid effects: {valid}")
        return

    if not light.get_power():
        if not light.power_on():
            print_error("could not power on lamp — check connection and auth token",
                        cause=getattr(light, "last_error_code", None))
            return

    if not light.select_effect(name):
        print_error(f"could not select effect {name!r} — effect mode not started",
                    cause=getattr(light, "last_error_code", None))
        return

    state = load_state()
    state["party_mode"] = {
        "active": True,
        "kind": "effect",
        "effect": name,
        "started_at": now.isoformat(),
        "ends_at": ends_at.isoformat(),
        "fade_minutes": 0,
    }
    save_state(state)
    confirm_effect(name, ends_at)


def run_stop(args, now=None):
    """Clear effect mode; the next controller tick restores the schedule.

    Leaves a party color session untouched: only kind "effect" is stopped.
    """
    state = load_state()
    pm = state.get("party_mode", {})
    if not pm.get("active") or pm.get("kind", "color") != "effect":
        print("  effect mode is not active")
        return
    state["party_mode"] = {"active": False}
    save_state(state)
    print("  ✓ effect mode stopped")
