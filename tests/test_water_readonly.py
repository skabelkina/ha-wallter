"""Tests for Wallter Water Controller read-only telemetry, enum sensors, and diagnostics."""

from __future__ import annotations

from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from modbus_connection.mock import MockModbusUnit
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.wallter.diagnostics import async_get_config_entry_diagnostics
from custom_components.wallter.protocol import (
    WaterCapabilities,
    WaterSettings,
    WaterSystemStatus,
)

from .conftest import patch_modbus_unit, seed_water_unit


async def test_water_4v4s_readonly_entities_and_live_updates(
    hass: HomeAssistant,
    mock_modbus_unit: MockModbusUnit,
    mock_water_config_entry: MockConfigEntry,
) -> None:
    """Verify unified leak probe enums, operational status enum, voltages, and diagnostics."""
    seed_water_unit(
        mock_modbus_unit,
        system_status=int(WaterSystemStatus.FAULT_ACTIVE),
        valve_states=0b0010,  # valve 2 closed, valves 1/3/4 open
        wet_live=0b0001,  # sensor 1 wet
        wet_latched=0b0011,  # sensor 1 wet (wet wins), sensor 2 latched
        wire_break=0b1000,  # sensor 4 disconnected; sensor 3 dry
        voltages_cv=(950, 815, 810, 120),
        valve_exercise_count=7,
        hours_since_exercise=100,
        override_remaining_sec=1800,
    )
    mock_water_config_entry.add_to_hass(hass)
    ent_reg = er.async_get(hass)

    unit_patch, _ = patch_modbus_unit(mock_modbus_unit)
    with unit_patch:
        assert await hass.config_entries.async_setup(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()

        entries = er.async_entries_for_config_entry(
            ent_reg, mock_water_config_entry.entry_id
        )
        # Only 2 water binary sensors remain: leak and sensor_fault.
        binary_ids = {e.entity_id for e in entries if e.domain == "binary_sensor"}
        assert binary_ids == {
            "binary_sensor.wallter_water_2007_leak",
            "binary_sensor.wallter_water_2007_sensor_fault",
        }

        assert (
            hass.states.get("binary_sensor.wallter_water_2007_leak").state == STATE_OFF
        )
        assert (
            hass.states.get("binary_sensor.wallter_water_2007_sensor_fault").state
            == STATE_ON
        )
        # Operational mode is armed despite orthogonal wire-break fault.
        assert hass.states.get("sensor.wallter_water_2007_status").state == "armed"

        # Combined leak probe states (priority: wet > latched > disconnected > dry)
        assert hass.states.get("sensor.wallter_water_2007_sensor_1").state == "wet"
        assert hass.states.get("sensor.wallter_water_2007_sensor_2").state == "latched"
        assert hass.states.get("sensor.wallter_water_2007_sensor_3").state == "dry"
        assert (
            hass.states.get("sensor.wallter_water_2007_sensor_4").state
            == "disconnected"
        )

        # Leak probe voltages are disabled by default; enabling them exposes live readings.
        for eid in (
            "sensor.wallter_water_2007_sensor_1_voltage",
            "sensor.wallter_water_2007_sensor_4_voltage",
        ):
            reg_entry = ent_reg.async_get(eid)
            assert reg_entry is not None
            assert reg_entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
            ent_reg.async_update_entity(eid, disabled_by=None)

        await hass.config_entries.async_reload(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()

        assert (
            hass.states.get("sensor.wallter_water_2007_sensor_1_voltage").state == "9.5"
        )
        assert (
            hass.states.get("sensor.wallter_water_2007_sensor_4_voltage").state == "1.2"
        )
        assert hass.states.get("sensor.wallter_water_2007_exercise_count").state == "7"
        assert (
            hass.states.get("sensor.wallter_water_2007_since_last_exercise").state
            == "100"
        )
        assert (
            hass.states.get("sensor.wallter_water_2007_protection_resumes_in").state
            == "30.0"
        )

        # Idle suppression via always_update=False + operational mode transitions
        fast = mock_water_config_entry.runtime_data.water_fast
        assert fast is not None
        wakeups = 0

        def _on_upd() -> None:
            nonlocal wakeups
            wakeups += 1

        unsub = fast.async_add_listener(_on_upd)
        try:
            await fast.async_refresh()
            assert wakeups == 0

            # Exercising mode
            mock_modbus_unit.holding[16] = int(WaterSystemStatus.VALVE_EXERCISING)
            await fast.async_refresh()
            await hass.async_block_till_done()
            assert wakeups == 1
            assert (
                hass.states.get("sensor.wallter_water_2007_status").state
                == "exercising"
            )

            # Override mode
            mock_modbus_unit.holding[16] = int(WaterSystemStatus.OVERRIDE_MODE)
            await fast.async_refresh()
            await hass.async_block_till_done()
            assert (
                hass.states.get("sensor.wallter_water_2007_status").state == "override"
            )

            # Leak alarm takes highest priority even if exercising bit is set
            mock_modbus_unit.holding[16] = int(
                WaterSystemStatus.ALARM_ACTIVE | WaterSystemStatus.VALVE_EXERCISING
            )
            await fast.async_refresh()
            await hass.async_block_till_done()
        finally:
            unsub()

        assert (
            hass.states.get("binary_sensor.wallter_water_2007_leak").state == STATE_ON
        )
        assert hass.states.get("sensor.wallter_water_2007_status").state == "leak_alarm"

        # Diagnostics payload checks
        diag = await async_get_config_entry_diagnostics(hass, mock_water_config_entry)
        ws = diag["water_state"]
        assert ws["system_status"] == ["alarm_active", "valve_exercising"]
        assert ws["valve_states_closed"] == {
            "valve_1": False,
            "valve_2": True,
            "valve_3": False,
            "valve_4": False,
        }
        assert ws["leak_sensors"]["sensor_1"]["voltage_v"] == 9.5
        assert ws["leak_sensors"]["sensor_1"]["leak_threshold_v"] == 9.05
        assert ws["leak_sensors"]["sensor_1"]["disconnect_threshold_v"] == 7.0
        assert ws["settings"]["cfg_exercise_interval_hr"] == 336
        assert ws["diagnostics"]["valve_exercise_count"] == 7

        assert await hass.config_entries.async_unload(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()


async def test_water_partial_sensor_mask_and_capability_gating(
    hass: HomeAssistant,
    mock_modbus_unit: MockModbusUnit,
    mock_water_config_entry: MockConfigEntry,
) -> None:
    """Only installed sensors (per active_sensors_mask) and supported capabilities are created."""
    seed_water_unit(
        mock_modbus_unit,
        active_valves_mask=0b0011,
        active_sensors_mask=0b0101,  # sensors 1 and 3 only
        capabilities=int(WaterCapabilities.HAS_ANALOG_LEAK_SENSORS),
    )
    mock_water_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_modbus_unit)

    with unit_patch:
        assert await hass.config_entries.async_setup(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()

        ent_reg = er.async_get(hass)
        entries = er.async_entries_for_config_entry(
            ent_reg, mock_water_config_entry.entry_id
        )
        keys = {
            e.unique_id.removeprefix(f"{mock_water_config_entry.entry_id}_")
            for e in entries
        }

        assert "status" in keys
        assert "sensor_1_state" in keys
        assert "sensor_3_state" in keys
        assert "sensor_1_voltage" in keys
        assert "sensor_3_voltage" in keys
        # Uninstalled sensors 2 and 4 must not exist
        assert "sensor_2_state" not in keys
        assert "sensor_4_voltage" not in keys
        # Capability-gated options omit latched / override / exercising
        probe_1 = hass.states.get("sensor.wallter_water_2007_sensor_1")
        assert probe_1 is not None
        assert probe_1.attributes["options"] == ["dry", "wet", "disconnected"]
        status = hass.states.get("sensor.wallter_water_2007_status")
        assert status is not None
        assert status.attributes["options"] == ["armed", "leak_alarm"]

        # Unsupported status bits in HR 16 must not emit values excluded from options.
        fast = mock_water_config_entry.runtime_data.water_fast
        assert fast is not None
        mock_modbus_unit.holding[16] = int(
            WaterSystemStatus.OVERRIDE_MODE | WaterSystemStatus.VALVE_EXERCISING
        )
        await fast.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get("sensor.wallter_water_2007_status").state == "armed"

        # Disabled capabilities must not create gated diagnostic entities
        assert "override_remaining_sec" not in keys
        assert "valve_exercise_count" not in keys

        assert await hass.config_entries.async_unload(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()


async def test_water_threshold_discontinuous_validation(
    mock_water_unit: MockModbusUnit,
) -> None:
    """Verify threshold validators allow 0.0 V (disabled) or active band and reject the gap."""
    settings = WaterSettings(mock_water_unit)
    await settings.write("cfg_sensor_1_leak_threshold", 0.0)
    assert mock_water_unit.holding[208] == 0
    await settings.write("cfg_sensor_1_leak_threshold", 9.05)
    assert mock_water_unit.holding[208] == 905
    with pytest.raises(ValueError, match=r"0\.00 V"):
        await settings.write("cfg_sensor_1_leak_threshold", 2.5)

    await settings.write("cfg_sensor_1_disconnect_threshold", 0.0)
    assert mock_water_unit.holding[216] == 0
    await settings.write("cfg_sensor_1_disconnect_threshold", 7.0)
    assert mock_water_unit.holding[216] == 700
    with pytest.raises(ValueError, match=r"0\.00 V"):
        await settings.write("cfg_sensor_1_disconnect_threshold", 0.5)
    with pytest.raises(ValueError, match=r"0\.00 V"):
        await settings.write("cfg_sensor_1_disconnect_threshold", 9.0)
