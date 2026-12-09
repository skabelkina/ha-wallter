"""Tests for Wallter diagnostics support."""

from __future__ import annotations

from homeassistant.components.diagnostics import REDACTED
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from modbus_connection import ModbusConnectionError
from modbus_connection.mock import MockModbusUnit
from pytest_homeassistant.common import MockConfigEntry

from custom_components.wallter.diagnostics import async_get_config_entry_diagnostics

from .conftest import patch_modbus_unit


async def test_diagnostics_redacts_host_and_dumps_raw(
    hass: HomeAssistant,
    mock_light_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
) -> None:
    mock_light_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_light_unit)
    with unit_patch:
        assert await hass.config_entries.async_setup(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()

        diag = await async_get_config_entry_diagnostics(hass, mock_light_config_entry)

    assert diag["config_entry"][CONF_HOST] == REDACTED
    assert diag["identity"]["profile"] == "light_controller"
    assert diag["identity"]["firmware_version"] == "1.1.2"
    assert diag["identity"]["channel_count"] == 24
    assert diag["identity"]["box_serial"] == 1042
    assert diag["read_error"] is None
    assert diag["slow_report"] == {
        "updated": ["diagnostics", "light_settings"],
        "failed": {},
    }
    assert diag["light_state"]["cfg_long_press_duration_ms"] == 500
    assert diag["light_state"]["raw_input_polling_active"] is False
    assert len(diag["light_state"]["output_states"]) == 24
    assert diag["raw"]["holding"][0] == 0x574C
    assert diag["raw"]["holding"][64] == 1


async def test_diagnostics_handles_read_error(
    hass: HomeAssistant,
    mock_water_unit: MockModbusUnit,
    mock_water_config_entry: MockConfigEntry,
) -> None:
    mock_water_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_water_unit)
    with unit_patch:
        assert await hass.config_entries.async_setup(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()

        mock_water_unit.fail_requests(ModbusConnectionError("disconnected"))
        diag = await async_get_config_entry_diagnostics(hass, mock_water_config_entry)

    assert diag["read_error"] == "disconnected"
    assert diag["raw"] is None
    assert diag["identity"]["profile"] == "water_controller"
    assert diag["identity"]["active_valves"] == [1, 2, 3, 4]
    assert diag["identity"]["active_sensors"] == [1, 2, 3, 4]
