"""Tests for Wallter setup, unload, device registry, and common diagnostic sensors."""

from __future__ import annotations

import logging
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_MAC
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from modbus_connection import ModbusConnectionError
from modbus_connection.mock import MockModbusUnit
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.wallter.const import (
    CONF_PROFILE,
    DOMAIN,
    MODBUS_CONNECT_DELAY,
    MODBUS_MESSAGE_SPACING,
    MODBUS_TIMEOUT,
)
from custom_components.wallter.protocol import WallterProfile

from .conftest import assert_no_deprecations, patch_modbus_unit


async def test_setup_and_unload_light(
    hass: HomeAssistant,
    mock_light_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING)
    mock_light_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_light_unit)
    with unit_patch:
        assert await hass.config_entries.async_setup(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_light_config_entry.state is ConfigEntryState.LOADED
        device_reg = dr.async_get(hass)
        device = device_reg.async_get_device_by_identifier(
            (DOMAIN, mock_light_config_entry.entry_id),
            mock_light_config_entry.entry_id,
        )
        assert device is not None
        assert device.name == "Wallter Light #1042"
        assert device.manufacturer == "Wallter"
        assert device.model == "Wallter Light 24Q"
        assert device.sw_version == "1.1.2"
        assert device.hw_version == "Multi-controller 24Q"
        assert device.serial_number == "1042"

        uptime = hass.states.get("sensor.wallter_light_1042_uptime")
        assert uptime is not None
        assert uptime.state == "1250.0"

        ent_reg = er.async_get(hass)
        boot_entry = ent_reg.async_get("sensor.wallter_light_1042_reboots")
        assert boot_entry is not None
        assert boot_entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION

        ent_reg.async_update_entity(boot_entry.entity_id, disabled_by=None)
        await hass.config_entries.async_reload(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()
        boots = hass.states.get("sensor.wallter_light_1042_reboots")
        assert boots is not None
        assert boots.state == "12"

        assert await hass.config_entries.async_unload(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_light_config_entry.state is ConfigEntryState.NOT_LOADED
    assert_no_deprecations(caplog)


async def test_setup_configures_unit_timeout_and_pacing(
    hass: HomeAssistant,
    mock_light_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
) -> None:
    """Setup configures timeout, inter-frame pacing, and connect delay before first I/O."""
    mock_light_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_light_unit)
    with (
        unit_patch,
        patch.object(
            mock_light_unit, "require_timeout", wraps=mock_light_unit.require_timeout
        ) as req_timeout,
        patch.object(
            mock_light_unit,
            "set_message_spacing",
            wraps=mock_light_unit.set_message_spacing,
        ) as set_spacing,
        patch.object(
            mock_light_unit,
            "require_connect_delay",
            wraps=mock_light_unit.require_connect_delay,
        ) as req_delay,
    ):
        assert await hass.config_entries.async_setup(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()

        req_timeout.assert_called_once_with(MODBUS_TIMEOUT)
        set_spacing.assert_called_once_with(MODBUS_MESSAGE_SPACING)
        req_delay.assert_called_once_with(MODBUS_CONNECT_DELAY)

        assert await hass.config_entries.async_unload(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()


async def test_setup_and_unload_water(
    hass: HomeAssistant,
    mock_water_unit: MockModbusUnit,
    mock_water_config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING)
    mock_water_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_water_unit)
    with unit_patch:
        assert await hass.config_entries.async_setup(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_water_config_entry.state is ConfigEntryState.LOADED
    device_reg = dr.async_get(hass)
    device = device_reg.async_get_device_by_identifier(
        (DOMAIN, mock_water_config_entry.entry_id),
        mock_water_config_entry.entry_id,
    )
    assert device is not None
    assert device.model == "Wallter Water 4V4S"
    assert device.sw_version == "1.0.1"
    assert device.serial_number == "2007"

    uptime = hass.states.get("sensor.wallter_water_2007_uptime")
    assert uptime is not None
    assert float(uptime.state) == pytest.approx(120_500 / 60, rel=1e-4)

    assert await hass.config_entries.async_unload(mock_water_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_water_config_entry.state is ConfigEntryState.NOT_LOADED
    assert_no_deprecations(caplog)


async def test_setup_registers_mac_connection(
    hass: HomeAssistant,
    mock_water_unit: MockModbusUnit,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Wallter Water #2007",
        unique_id="water_controller_2007",
        data={
            CONF_HOST: "192.168.1.51",
            CONF_PROFILE: WallterProfile.WATER.slug,
            CONF_MAC: "e0:dc:a0:00:00:01",
        },
    )
    entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_water_unit)
    with unit_patch:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    device_reg = dr.async_get(hass)
    device = device_reg.async_get_device_by_connection(
        (dr.CONNECTION_NETWORK_MAC, "e0:dc:a0:00:00:01"),
        entry.entry_id,
    )
    assert device is not None
    assert (dr.CONNECTION_NETWORK_MAC, "e0:dc:a0:00:00:01") in device.connections
    assert device.serial_number == "2007"
    assert_no_deprecations(caplog)


async def test_setup_retries_on_connection_error(
    hass: HomeAssistant,
    mock_light_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
) -> None:
    mock_light_unit.fail_requests(ModbusConnectionError("offline"))
    mock_light_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_light_unit)
    with unit_patch:
        await hass.config_entries.async_setup(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_light_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_invalid_magic_enters_setup_error(
    hass: HomeAssistant,
    mock_light_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
) -> None:
    mock_light_unit.holding[0] = 0x9999
    mock_light_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_light_unit)
    with unit_patch:
        assert not await hass.config_entries.async_setup(
            mock_light_config_entry.entry_id
        )
        await hass.async_block_till_done()

    assert mock_light_config_entry.state is ConfigEntryState.SETUP_ERROR


async def test_setup_conflict_enters_setup_error(
    hass: HomeAssistant,
    mock_light_config_entry: MockConfigEntry,
) -> None:
    mock_light_config_entry.add_to_hass(hass)
    with patch(
        "custom_components.wallter.async_get_unit",
        side_effect=HomeAssistantError("different link settings"),
    ):
        assert not await hass.config_entries.async_setup(
            mock_light_config_entry.entry_id
        )
        await hass.async_block_till_done()

    assert mock_light_config_entry.state is ConfigEntryState.SETUP_ERROR


async def test_unload_failure_enters_failed_unload(
    hass: HomeAssistant,
    mock_light_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
) -> None:
    mock_light_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_light_unit)
    with unit_patch:
        assert await hass.config_entries.async_setup(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()

    with patch.object(
        hass.config_entries,
        "async_unload_platforms",
        return_value=False,
    ):
        assert not await hass.config_entries.async_unload(
            mock_light_config_entry.entry_id
        )
        await hass.async_block_till_done()

    assert mock_light_config_entry.state is ConfigEntryState.FAILED_UNLOAD
