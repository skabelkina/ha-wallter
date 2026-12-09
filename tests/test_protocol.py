"""Tests for Wallter protocol decoding and device setup."""

from __future__ import annotations

from modbus_connection.mock import MockModbusUnit
import pytest

from custom_components.wallter.device import WallterDevice
from custom_components.wallter.protocol import (
    InvalidMagicError,
    LightCapabilities,
    LightHwVariant,
    UnsupportedProfileError,
    UnsupportedProtocolError,
    WallterProfile,
    WallterProtocolError,
    WaterCapabilities,
    WaterSystemStatus,
    bit_is_set,
    decode_firmware_version,
    decode_protocol_version,
    flag_names,
)

from .conftest import seed_light_unit, seed_water_unit


def test_version_decoders() -> None:
    assert decode_protocol_version(0x0100) == (1, 0)
    assert decode_protocol_version(0x0105) == (1, 5)
    assert decode_protocol_version(0x0201) == (2, 1)

    assert decode_firmware_version(1000) == "1.0.0"
    assert decode_firmware_version(1001) == "1.0.1"
    assert decode_firmware_version(1023) == "1.2.3"
    assert decode_firmware_version(2159) == "2.15.9"


async def test_light_24q_identity_and_common_diagnostics(
    mock_light_unit: MockModbusUnit,
) -> None:
    device = WallterDevice(mock_light_unit)
    await device.async_ensure_setup()

    identity = device.identity
    assert identity.profile is WallterProfile.LIGHT
    assert identity.protocol_version == "1.0"
    assert identity.firmware_version == "1.1.2"
    assert identity.model_name == "Wallter Light 24Q"
    assert identity.hw_version == "Multi-controller 24Q"
    assert identity.channel_count == 24
    assert identity.box_serial == 1042
    assert identity.serial_number == "1042"
    assert identity.unique_id == "light_controller_1042"
    assert identity.default_name == "Wallter Light #1042"
    assert LightCapabilities.HAS_SLAVE_EXPANDER in identity.capabilities
    assert LightCapabilities.HAS_SHORT_PRESS_COUNTERS in identity.capabilities

    report = await device.async_update_slow()
    assert report.updated == {"diagnostics", "light_settings"}
    assert not report.failed
    assert device.diagnostics.uptime_minutes == 75_000
    assert device.diagnostics.boot_count == 12
    assert device.light_settings is not None
    assert device.light_settings.cfg_long_press_duration == 500


async def test_light_20q_identity(mock_modbus_unit: MockModbusUnit) -> None:
    seed_light_unit(
        mock_modbus_unit,
        channel_count=20,
        hw_variant=LightHwVariant.STANDALONE_20Q,
        box_serial=1020,
        capabilities=int(
            LightCapabilities.HAS_LONG_PRESS
            | LightCapabilities.HAS_SHORT_PRESS_COUNTERS
        ),
    )
    device = WallterDevice(mock_modbus_unit)
    await device.async_ensure_setup()

    identity = device.identity
    assert identity.model_name == "Wallter Light 20Q"
    assert identity.hw_version == "Standalone 20Q"
    assert identity.channel_count == 20
    assert identity.serial_number == "1020"
    assert identity.unique_id == "light_controller_1020"
    assert identity.default_name == "Wallter Light #1020"


async def test_water_identity_and_masks(mock_modbus_unit: MockModbusUnit) -> None:
    seed_water_unit(
        mock_modbus_unit,
        active_valves_mask=0b0101,
        active_sensors_mask=0b1011,
        box_serial=2007,
        firmware_raw=1001,
    )
    device = WallterDevice(mock_modbus_unit)
    await device.async_ensure_setup()

    identity = device.identity
    assert identity.profile is WallterProfile.WATER
    assert identity.model_name == "Wallter Water 4V4S"
    assert identity.hw_version == "Standard 4V 4S"
    assert identity.firmware_version == "1.0.1"
    assert identity.active_valves == (1, 3)
    assert identity.active_sensors == (1, 2, 4)
    assert identity.unique_id == "water_controller_2007"
    assert identity.default_name == "Wallter Water #2007"
    assert WaterCapabilities.HAS_MOTORIZED_VALVES in identity.capabilities


async def test_unknown_hw_variant_fallback(mock_modbus_unit: MockModbusUnit) -> None:
    seed_light_unit(mock_modbus_unit, hw_variant=99, box_serial=1001)
    light_device = WallterDevice(mock_modbus_unit)
    await light_device.async_ensure_setup()
    assert light_device.identity.model_name == "Wallter Light"
    assert light_device.identity.hw_version == "Variant 99"
    assert light_device.identity.default_name == "Wallter Light #1001"

    seed_water_unit(mock_modbus_unit, hw_variant=77, box_serial=2001)
    water_device = WallterDevice(mock_modbus_unit)
    await water_device.async_ensure_setup()
    assert water_device.identity.model_name == "Wallter Water"
    assert water_device.identity.hw_version == "Variant 77"
    assert water_device.identity.default_name == "Wallter Water #2001"


async def test_identity_validation_errors(mock_modbus_unit: MockModbusUnit) -> None:
    seed_light_unit(mock_modbus_unit)
    mock_modbus_unit.holding[0] = 0x1234
    with pytest.raises(InvalidMagicError):
        await WallterDevice(mock_modbus_unit).async_ensure_setup()

    seed_light_unit(mock_modbus_unit)
    mock_modbus_unit.holding[1] = 0x0200
    with pytest.raises(UnsupportedProtocolError):
        await WallterDevice(mock_modbus_unit).async_ensure_setup()

    seed_light_unit(mock_modbus_unit)
    mock_modbus_unit.holding[2] = 99
    with pytest.raises(UnsupportedProfileError):
        await WallterDevice(mock_modbus_unit).async_ensure_setup()

    seed_light_unit(mock_modbus_unit, box_serial=0)
    with pytest.raises(WallterProtocolError):
        await WallterDevice(mock_modbus_unit).async_ensure_setup()

    seed_light_unit(mock_modbus_unit, channel_count=0)
    with pytest.raises(WallterProtocolError):
        await WallterDevice(mock_modbus_unit).async_ensure_setup()

    seed_light_unit(mock_modbus_unit, channel_count=25)
    with pytest.raises(WallterProtocolError):
        await WallterDevice(mock_modbus_unit).async_ensure_setup()


def test_identity_before_setup_raises(mock_modbus_unit: MockModbusUnit) -> None:
    device = WallterDevice(mock_modbus_unit)
    with pytest.raises(RuntimeError):
        _ = device.identity


def test_bit_and_flag_helpers() -> None:
    assert bit_is_set(None, 1) is None
    assert bit_is_set(0b0101, 1) is True
    assert bit_is_set(0b0101, 2) is False
    assert bit_is_set(0b0101, 3) is True

    assert flag_names(WaterSystemStatus.NONE) == []
    assert flag_names(
        WaterSystemStatus.ALARM_ACTIVE | WaterSystemStatus.OVERRIDE_MODE
    ) == ["alarm_active", "override_mode"]


async def test_light_20q_component_group_bounds(
    mock_modbus_unit: MockModbusUnit,
) -> None:
    seed_light_unit(
        mock_modbus_unit,
        channel_count=20,
        hw_variant=LightHwVariant.STANDALONE_20Q,
        short_press_counts={1: 3, 20: 9},
        physical_inputs={0: True, 19: True},
    )
    device = WallterDevice(mock_modbus_unit)
    await device.async_ensure_setup()
    await device.async_update_light_fast(include_physical_inputs=True)

    counts = device.light_short_press_counts()
    assert counts is not None
    assert len(counts) == 20
    assert counts[0] == 3
    assert counts[19] == 9
    assert device.light_physical_inputs_mask() == (1 << 0) | (1 << 19)
