"""Diagnostics support for the Wallter integration."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_MAC
from modbus_connection import ModbusError

from .protocol import WallterProfile, bit_is_set, flag_names

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import WallterConfigEntry, WallterRuntimeData

TO_REDACT = {CONF_HOST, CONF_MAC}


def _bitmask_map(prefix: str, mask: int | None, count: int) -> dict[str, bool] | None:
    """Decode a bitmask into a human-readable ``{prefix01: bool, ...}`` dict."""
    if mask is None:
        return None
    return {
        f"{prefix}{idx:02d}": bool(mask & (1 << (idx - 1)))
        for idx in range(1, count + 1)
    }


def _light_diagnostics(runtime_data: WallterRuntimeData) -> dict[str, Any]:
    """Return decoded live telemetry and settings for a ``light_controller``."""
    device = runtime_data.device
    count = device.identity.channel_count
    counts = device.light_short_press_counts()
    return {
        "output_states": _bitmask_map("ch", device.light_output_mask(), count),
        "long_press_states": _bitmask_map("btn", device.light_long_press_mask(), count),
        "short_press_counts": (
            {f"btn{idx:02d}": val for idx, val in enumerate(counts, start=1)}
            if counts is not None
            else None
        ),
        "cfg_long_press_duration_ms": (
            device.light_settings.cfg_long_press_duration
            if device.light_settings is not None
            else None
        ),
        "raw_input_polling_active": (
            runtime_data.light_fast.raw_input_polling_active
            if runtime_data.light_fast is not None
            else False
        ),
    }


def _water_diagnostics(runtime_data: WallterRuntimeData) -> dict[str, Any]:
    """Return decoded live telemetry, diagnostics, and settings for a ``water_controller``."""
    device = runtime_data.device
    identity = device.identity
    wf = device.water_fast
    wd = device.water_diagnostics
    ws = device.water_settings

    status_flags = (
        flag_names(wf.system_status)
        if wf is not None and wf.system_status is not None
        else []
    )

    voltages = device.water_sensor_voltages()
    valve_mask = wf.valve_states if wf is not None else None
    wet_live = wf.leak_sensor_wet_live if wf is not None else None
    wet_latched = wf.leak_sensor_wet_latched if wf is not None else None
    wire_break = wf.leak_sensor_wire_break if wf is not None else None

    sensors: dict[str, dict[str, Any]] = {}
    for sensor in identity.active_sensors:
        leak_thr = (
            getattr(ws, f"cfg_sensor_{sensor}_leak_threshold")
            if ws is not None
            else None
        )
        disc_thr = (
            getattr(ws, f"cfg_sensor_{sensor}_disconnect_threshold")
            if ws is not None
            else None
        )
        sensors[f"sensor_{sensor}"] = {
            "wet_live": bit_is_set(wet_live, sensor),
            "wet_latched": bit_is_set(wet_latched, sensor),
            "wire_break": bit_is_set(wire_break, sensor),
            "voltage_v": voltages[sensor - 1],
            "leak_threshold_v": round(float(leak_thr), 2)
            if leak_thr is not None
            else None,
            "disconnect_threshold_v": round(float(disc_thr), 2)
            if disc_thr is not None
            else None,
        }

    return {
        "system_status": status_flags,
        "valve_states_closed": (
            {
                f"valve_{valve}": bool(bit_is_set(valve_mask, valve))
                for valve in identity.active_valves
            }
            if valve_mask is not None
            else None
        ),
        "leak_sensors": sensors,
        "diagnostics": (
            {
                "valve_exercise_count": wd.valve_exercise_count,
                "hours_since_exercise": wd.hours_since_exercise,
                "override_remaining_sec": wd.override_remaining_sec,
            }
            if wd is not None
            else None
        ),
        "settings": (
            {
                "cfg_leak_debounce_ms": ws.cfg_leak_debounce,
                "cfg_override_duration_sec": ws.cfg_override_duration_sec,
                "cfg_exercise_interval_hr": ws.cfg_exercise_interval_hr,
            }
            if ws is not None
            else None
        ),
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: WallterConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a Wallter config entry, including raw register dump."""
    runtime_data = entry.runtime_data
    device = runtime_data.device
    identity = device.identity
    raw = read_error = None
    try:
        raw = await device.async_read_raw()
    except ModbusError as err:
        read_error = str(err) or type(err).__name__

    payload: dict[str, Any] = {
        "config_entry": dict(entry.data),
        "identity": {
            "profile": identity.profile.slug,
            "protocol_version": identity.protocol_version,
            "firmware_version": identity.firmware_version,
            "model": identity.model_name,
            "hw_version": identity.hw_version,
            "hw_variant_raw": identity.hw_variant_raw,
            "box_serial": identity.box_serial,
            "capabilities": identity.capability_names,
            "channel_count": identity.channel_count,
            "active_valves": list(identity.active_valves),
            "active_sensors": list(identity.active_sensors),
        },
        "slow_report": (
            {
                "updated": sorted(runtime_data.slow.data.updated),
                "failed": {
                    name: str(err)
                    for name, err in runtime_data.slow.data.failed.items()
                },
            }
            if runtime_data.slow.data is not None
            else None
        ),
        "connected": device.connected,
        "read_error": read_error,
        "raw": raw,
    }

    if identity.profile is WallterProfile.LIGHT:
        payload["light_state"] = _light_diagnostics(runtime_data)
    elif identity.profile is WallterProfile.WATER:
        payload["water_state"] = _water_diagnostics(runtime_data)

    return async_redact_data(payload, TO_REDACT)
