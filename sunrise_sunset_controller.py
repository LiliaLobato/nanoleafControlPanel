"""sunrise_sunset_controller.py

Cron-driven controller that applies the correct Nanoleaf light state based
on sunrise/sunset, weather, and manual overrides.

Usage (crontab) — interval must match config.cron_interval_minutes (default 2):
    */2 * * * * /usr/bin/python3 /home/pi/nanoleafControlPanel/sunrise_sunset_controller.py
"""

import dataclasses
import logging
import os
import time as _time
from datetime import datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

import filelock
from dotenv import load_dotenv

from nanoleaf.color_helper import describe_color
from controller.config import load_config
from controller.dateTime import parse_iso, season_dark_lux_setpoint
from controller.log_setup import setup_logging
from controller.phase import calculate_phase
from nanoleaf.nanoleafLight import NanoleafLight, NanoleafConnectionError
from controller.profiles import (
    apply_profile,
    calculate_effective_color_profile,
    calculate_target_profile,
    compute_daytime_brightness,
)
from controller.state import (
    get_run_lock,
    get_preview_lock,
    apply_dnd_flag,
    clear_dnd_if_expired,
    detect_manual_override,
    handle_lamp_failure,
    handle_lamp_success,
    is_lamp_in_backoff,
    load_state,
    save_state,
    should_respect_dnd,
)
from weather.weather_cache import get_weather

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Effect mode
# ---------------------------------------------------------------------------

def _active_effect_name(state: dict) -> Optional[str]:
    """Return the effect name if party_mode holds a Nanoleaf effect, else None.

    Effect mode reuses the party_mode key with kind "effect". Party color
    entries carry no "kind", so a missing key means the color path.
    """
    pm = state.get("party_mode") or {}
    if pm.get("kind", "color") != "effect":
        return None
    return pm.get("effect") or "unknown"


# ---------------------------------------------------------------------------
# Cron orchestration
# ---------------------------------------------------------------------------

def run(now: Optional[datetime] = None) -> None:
    """Execute one cron tick of the controller."""
    t0 = _time.monotonic()

    # Resolve `now` first so the timestamp reflects actual run start, not post-setup time.
    # LOCAL_TZ is read here (not at module level) so TIMEZONE env var changes take effect
    # between cron ticks and in tests that set the env var after import.
    local_tz = ZoneInfo(os.getenv("TIMEZONE", "America/Los_Angeles"))
    if now is None:
        now = datetime.now(tz=local_tz)

    config = load_config()
    setup_logging(config)

    state = load_state()
    # Written unconditionally so every save path (incl. backoff / preview-skip
    # early returns) records that the cron is alive — Phase 3 staleness model.
    state["controller_last_tick_at"] = now.isoformat()

    logger.debug("─── Run start — %s ───", now.strftime("%H:%M:%S"))

    # --- Weather ---------------------------------------------------------
    weather = get_weather(state, now, config)
    if weather:
        cache = state.get("weather_cache") or {}
        fetched_at = cache.get("fetched_at")
        if fetched_at:
            try:
                age_min = (now - parse_iso(fetched_at)).total_seconds() / 60
                logger.debug("Weather: cached %.0f min ago", age_min)
            except (ValueError, TypeError) as exc:
                logger.debug("Weather: could not parse cached fetched_at (%s)", exc)
        try:
            logger.debug("Sun elevation: %.1f°", weather.get_sun_elevation(at=now))
        except Exception as exc:
            logger.debug("Sun elevation unavailable: %s", exc)
    else:
        logger.debug("Weather: unavailable — running without weather data")

    clear_dnd_if_expired(state, now, config, weather)

    # --- Phase -----------------------------------------------------------
    phase = calculate_phase(now, weather, config, state)
    logger.debug("Phase: %s", phase)

    # The daytime manual latches (ON and OFF) are scoped to the day phase only.
    # Once the day is over, hand control back to the evening_ramp/night_ramp
    # routine. This is a no-op during the day phase itself, so a latch set later
    # this tick is unaffected. It also prevents a stale latch from leaking into
    # the next day.
    if phase != "day" and (state.get("daytime_manual_on") or state.get("daytime_manual_off")):
        state["daytime_manual_on"] = False
        state["daytime_manual_off"] = False
        logger.info("Daytime manual latches cleared — phase is now %s", phase)

    if phase == "morning_ramp":
        if state.get("late_night_override"):
            state["late_night_override"] = None
            logger.info("Late-night override cleared — morning ramp takes precedence")
        if state.get("party_mode", {}).get("active"):
            state["party_mode"] = {"active": False}
            logger.info("Party mode cleared — morning ramp takes precedence")

    # --- Profiles and power intent ----------------------------------------
    target_profile = calculate_target_profile(phase, now, weather, config, state)
    effective_color = calculate_effective_color_profile(phase, target_profile)
    dnd_active = should_respect_dnd(state, now)
    should_be_on = target_profile is not None and not dnd_active

    logger.debug(
        "Target: %s — on=%s%s",
        describe_color(effective_color),
        should_be_on,
        " (DND active)" if dnd_active else "",
    )

    # --- Lamp backoff guard ----------------------------------------------
    if is_lamp_in_backoff(state, now):
        retry_at = state.get("lamp_failure_state", {}).get("next_retry_at", "?")
        logger.debug("★ BACKOFF ACTIVE: next retry at %s", retry_at)
        logger.info("Lamp in backoff, skipping API call (phase=%s)", phase)
        save_state(state)
        logger.debug("State saved (calculated only, lamp unreachable)")
        return

    # --- Lamp contact ----------------------------------------------------
    ip    = os.getenv("NANOLEAF_IP_ADDRESS", "")
    token = os.getenv("NANOLEAF_AUTH_TOKEN", "")
    if not ip:
        logger.warning("NANOLEAF_IP_ADDRESS is not set — lamp contact will fail")
    if not token:
        logger.warning("NANOLEAF_AUTH_TOKEN is not set — lamp contact will fail")
    light = NanoleafLight(
        os.getenv("NANOLEAF_NAME", "Nanoleaf"),
        ip,
        token,
    )
    light_state = light.get_full_state()
    if not light_state:
        handle_lamp_failure(
            state, now, config,
            NanoleafConnectionError("lamp unreachable — get_full_state returned empty",
                                    code=getattr(light, "last_error_code", None) or "error"),
        )
        save_state(state)
        return

    logger.debug(
        "Lamp check: %s, HSB(%s, %s, %s)",
        "ON" if light_state.get("on") else "OFF",
        light_state.get("hue", "?"),
        light_state.get("sat", "?"),
        light_state.get("brightness", "?"),
    )

    # --- Override detection and handling ---------------------------------
    last_applied = state.get("last_applied") or {}
    override = detect_manual_override(light_state, last_applied, phase, now=now)
    logger.debug(
        "Override: %s (expected %s, actual %s)",
        override,
        "ON" if last_applied.get("power") else "OFF",
        "ON" if light_state.get("on") else "OFF",
    )

    if override == "manual_off":
        # End the late-night fade, or the next tick would turn the lamp back on.
        state["late_night_override"] = None
        if phase == "party_mode":
            # Manual-off during party is the "reset shortcut" — clear party, no DND
            state["party_mode"] = {"active": False}
            should_be_on = False
            logger.info("Manual OFF during party — party mode cleared (no DND)")
        else:
            apply_dnd_flag(state, phase, now, config)
            # A manual-off during the day cancels the manual-on latch so the
            # lamp does not force itself back on next tick.
            state["daytime_manual_on"] = False
            # It also sets a persistent manual-OFF latch during the day so the
            # lamp stays off across subsequent ticks (until the day ends, a
            # manual-on, or a really-dark override — handled in
            # calculate_target_profile).
            if phase == "day":
                state["daytime_manual_off"] = True
            should_be_on = False
            dnd_until = state.get("do_not_disturb_until")
            if dnd_until:
                logger.info("Manual OFF detected (phase=%s) — DND until %s", phase, dnd_until)
            else:
                logger.info("Manual OFF detected (phase=%s) — no DND for this phase", phase)
    elif override == "late_night_trigger":
        state["late_night_override"] = {
            "started_at": now.isoformat(),
            "until": (now + timedelta(minutes=config.late_night_fade_minutes)).isoformat(),
        }
        phase = "late_night_override"
        target_profile = calculate_target_profile(phase, now, weather, config, state)
        effective_color = calculate_effective_color_profile(phase, target_profile)
        should_be_on = True
        logger.info(
            "Late-night override triggered — until %s",
            state["late_night_override"]["until"],
        )
    elif override == "manual_on":
        state["do_not_disturb_until"] = None
        state["dnd_scope"] = None
        should_be_on = True
        if phase == "day":
            state["daytime_manual_on"] = True
            # A manual-on cancels any persistent manual-off latch.
            state["daytime_manual_off"] = False
            logger.info(
                "Daytime manual-ON latched — lamp held on until the evening/night routine takes over"
            )
        logger.info("Manual ON detected (phase=%s) — DND cleared, lamp kept ON", phase)

    # --- Dynamic daytime brightness --------------------------------------
    # During the day phase the lamp brightness is recomputed every tick from how
    # dark the room is (dimmer room -> brighter lamp, up to a ceiling; near/above
    # the dim setpoint -> down to a floor). This replaces the fixed DAYTIME_ON
    # brightness for both auto-on and manual-on. Only the brightness changes; the
    # warm DAYTIME_ON hue/sat are preserved. Needs weather; without it the fixed
    # DAYTIME_ON brightness is used as a fallback.
    if phase == "day" and should_be_on and weather is not None:
        estimate = weather.estimate_received_illuminance(
            config.window_azimuth_deg, config.window_obstruction_deg, at=now
        )
        setpoint = season_dark_lux_setpoint(now, config)
        bri = compute_daytime_brightness(
            estimate, setpoint,
            config.daytime_brightness_min_pct, config.daytime_brightness_max_pct,
        )
        effective_color = dataclasses.replace(effective_color, brightness=bri)
        logger.debug("Dynamic daytime brightness: est %.0f lux, setpoint %.0f -> %d%%", estimate, setpoint, bri)

    # --- Preview guard ---------------------------------------------------
    try:
        with get_preview_lock():
            pass  # not held; release immediately
    except filelock.Timeout:
        logger.info("Preview session active — skipping lamp changes this tick (phase=%s)", phase)
        save_state(state)
        return

    # --- Apply -----------------------------------------------------------
    # Effect mode: the lamp is running a Nanoleaf effect selected by the CLI.
    # Any color write would end it, so hold without touching the lamp. The
    # state update below still runs so manual-OFF detection keeps working.
    # When should_be_on is False (manual OFF, DND) the normal path runs.
    effect_name = _active_effect_name(state) if phase == "party_mode" else None
    if effect_name is not None and should_be_on:
        logger.info("Effect mode active (%s) — holding, no lamp write", effect_name)
    else:
        logger.debug(
            "→ Sending color %s, power %s",
            describe_color(effective_color),
            "ON" if should_be_on else "OFF",
        )
        try:
            ok = apply_profile(light, effective_color, should_be_on, light_state)
        except Exception as exc:
            handle_lamp_failure(state, now, config, exc)
            save_state(state)
            return
        if not ok:
            handle_lamp_failure(
                state, now, config, NanoleafConnectionError("apply_profile failed"),
            )
            save_state(state)
            return

    # --- State update ----------------------------------------------------
    prev_power = last_applied.get("power")
    if prev_power != should_be_on:
        logger.debug("→ Power: %s → %s", "ON" if prev_power else "OFF", "ON" if should_be_on else "OFF")
    else:
        logger.debug("→ Power: no change (staying %s)", "ON" if should_be_on else "OFF")

    state["last_applied"] = {
        "power": should_be_on,
        "profile": dataclasses.asdict(effective_color),
        "phase": phase,
        "timestamp": now.isoformat(),
    }
    if phase == "day" and prev_power != should_be_on:
        state["last_daytime_toggle_at"] = now.isoformat()

    handle_lamp_success(state)
    save_state(state)
    logger.debug("State saved")

    logger.info(
        "phase=%s override=%s color=%s on=%s",
        phase, override, describe_color(effective_color), should_be_on,
    )
    logger.debug("─── Run complete (%.2fs) ───", _time.monotonic() - t0)


# Backwards-compatible alias — tests may import _run directly.
_run = run


def main(now: Optional[datetime] = None) -> None:
    load_dotenv()
    try:
        with get_run_lock():
            try:
                run(now)
            except Exception:
                logger.exception("Unhandled exception in controller — exiting cleanly")
    except filelock.Timeout:
        logger.debug("Another controller instance is running — exiting")


if __name__ == "__main__":
    main()
