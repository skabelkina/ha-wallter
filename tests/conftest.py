"""Shared pytest fixtures for Wallter integration tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging
from typing import Any
from unittest.mock import patch

from homeassistant.const import CONF_HOST
from modbus_connection.mock import MockModbusUnit
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.wallter.const import CONF_PROFILE, DOMAIN
from custom_components.wallter.protocol import (
    WALLTER_MAGIC,
    LightCapabilities,
    LightHwVariant,
    WallterProfile,
    WaterCapabilities,
    WaterHwVariant,
)


def u32_words(value: int) -> tuple[int, int]:
    """Encode an unsigned 32-bit integer into big-endian ``(high_word, low_word)``."""
    return (value >> 16) & 0xFFFF, value & 0xFFFF


def make_light_holding(
    *,
    channel_count: int = 24,
    hw_variant: int = LightHwVariant.MASTER_SLAVE_24Q,
    box_serial: int = 1042,
    firmware_raw: int = 1012,
    capabilities: int = int(
        LightCapabilities.HAS_SLAVE_EXPANDER
        | LightCapabilities.HAS_LONG_PRESS
        | LightCapabilities.HAS_RAW_INPUT_BUTTONS
        | LightCapabilities.HAS_SHORT_PRESS_COUNTERS
    ),
    uptime_minutes: int = 75_000,
    boot_count: int = 12,
    long_press_mask: int = 0,
    output_mask: int = 0,
    short_press_counts: dict[int, int] | None = None,
    long_press_duration_ms: int = 500,
) -> dict[int, int]:
    """Build a Wallter Light controller holding register map."""
    up_hi, up_lo = u32_words(uptime_minutes)
    boot_hi, boot_lo = u32_words(boot_count)
    regs: dict[int, int] = dict.fromkeys(range(16), 0)
    regs.update(
        {
            0: WALLTER_MAGIC,
            1: 0x0100,
            2: int(WallterProfile.LIGHT),
            3: firmware_raw,
            4: capabilities,
            5: box_serial,
            8: channel_count,
            9: hw_variant,
            18: long_press_mask & 0xFFFF,
            19: (long_press_mask >> 16) & 0xFF,
            24: output_mask & 0xFFFF,
            25: (output_mask >> 16) & 0xFF,
            64: up_hi,
            65: up_lo,
            66: boot_hi,
            67: boot_lo,
            200: long_press_duration_ms,
        }
    )
    counts = short_press_counts or {}
    for ch in range(1, channel_count + 1):
        hi, lo = u32_words(counts.get(ch, 0))
        addr = 150 + 2 * (ch - 1)
        regs[addr] = hi
        regs[addr + 1] = lo
    return regs


def make_water_holding(
    *,
    active_valves_mask: int = 0x000F,
    active_sensors_mask: int = 0x000F,
    hw_variant: int = WaterHwVariant.STANDARD_4V_4S,
    box_serial: int = 2007,
    firmware_raw: int = 1001,
    capabilities: int = int(
        WaterCapabilities.HAS_ANALOG_LEAK_SENSORS
        | WaterCapabilities.HAS_MOTORIZED_VALVES
        | WaterCapabilities.HAS_PER_SENSOR_LATCH
        | WaterCapabilities.HAS_OVERRIDE_MODE
        | WaterCapabilities.HAS_VALVE_AUTO_EXERCISE
    ),
    uptime_minutes: int = 120_500,
    boot_count: int = 5,
    system_status: int = 0,
    valve_states: int = 0,
    wet_live: int = 0,
    wet_latched: int = 0,
    wire_break: int = 0,
    voltages_cv: tuple[int, int, int, int] = (812, 815, 810, 820),
    valve_exercise_count: int = 3,
    hours_since_exercise: int = 42,
    override_remaining_sec: int = 0,
    leak_debounce_ms: int = 5000,
    override_duration_sec: int = 3600,
    exercise_interval_hr: int = 336,
    leak_thresholds_cv: tuple[int, int, int, int] = (905, 905, 905, 905),
    disconnect_thresholds_cv: tuple[int, int, int, int] = (700, 700, 700, 700),
) -> dict[int, int]:
    """Build a Wallter Water controller holding register map."""
    up_hi, up_lo = u32_words(uptime_minutes)
    boot_hi, boot_lo = u32_words(boot_count)
    ex_hi, ex_lo = u32_words(valve_exercise_count)
    hrs_hi, hrs_lo = u32_words(hours_since_exercise)
    regs: dict[int, int] = dict.fromkeys(range(16), 0)
    regs.update(
        {
            0: WALLTER_MAGIC,
            1: 0x0100,
            2: int(WallterProfile.WATER),
            3: firmware_raw,
            4: capabilities,
            5: box_serial,
            8: active_valves_mask,
            9: active_sensors_mask,
            10: hw_variant,
            16: system_status,
            24: valve_states,
            25: wet_live,
            26: wet_latched,
            27: wire_break,
            28: voltages_cv[0],
            29: voltages_cv[1],
            30: voltages_cv[2],
            31: voltages_cv[3],
            64: up_hi,
            65: up_lo,
            66: boot_hi,
            67: boot_lo,
            84: ex_hi,
            85: ex_lo,
            86: hrs_hi,
            87: hrs_lo,
            88: override_remaining_sec,
            200: leak_debounce_ms,
            201: override_duration_sec,
            202: exercise_interval_hr,
            208: leak_thresholds_cv[0],
            209: leak_thresholds_cv[1],
            210: leak_thresholds_cv[2],
            211: leak_thresholds_cv[3],
            216: disconnect_thresholds_cv[0],
            217: disconnect_thresholds_cv[1],
            218: disconnect_thresholds_cv[2],
            219: disconnect_thresholds_cv[3],
        }
    )
    return regs


def seed_light_unit(
    unit: MockModbusUnit,
    *,
    physical_inputs: dict[int, bool] | None = None,
    **kwargs: Any,
) -> MockModbusUnit:
    """Populate ``unit`` with Wallter Light controller holding & discrete registers."""
    channel_count = kwargs.get("channel_count", 24)
    unit.holding.update(make_light_holding(**kwargs))
    unit.discrete.update(dict.fromkeys(range(channel_count), False))
    if physical_inputs:
        unit.discrete.update(physical_inputs)
    return unit


def seed_water_unit(unit: MockModbusUnit, **kwargs: Any) -> MockModbusUnit:
    """Populate ``unit`` with Wallter Water controller holding registers."""
    unit.holding.update(make_water_holding(**kwargs))
    return unit


@pytest.fixture
def mock_light_unit(mock_modbus_unit: MockModbusUnit) -> MockModbusUnit:
    return seed_light_unit(mock_modbus_unit)


@pytest.fixture
def mock_water_unit(mock_modbus_unit: MockModbusUnit) -> MockModbusUnit:
    return seed_water_unit(mock_modbus_unit)


@pytest.fixture
def mock_light_config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Wallter Light #1042",
        unique_id="light_controller_1042",
        data={
            CONF_HOST: "192.168.1.50",
            CONF_PROFILE: WallterProfile.LIGHT.slug,
        },
    )


@pytest.fixture
def mock_water_config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Wallter Water #2007",
        unique_id="water_controller_2007",
        data={
            CONF_HOST: "192.168.1.51",
            CONF_PROFILE: WallterProfile.WATER.slug,
        },
    )


def assert_no_deprecations(caplog: pytest.LogCaptureFixture) -> None:
    """Assert no deprecation warnings were logged."""
    assert not [
        record
        for record in caplog.records
        if record.levelno >= logging.WARNING
        and "deprecat" in record.getMessage().lower()
    ]


def patch_modbus_unit(unit: MockModbusUnit) -> tuple[Any, Any]:
    """Patch both async_get_unit and async_get_temporary_unit to hand out ``unit``."""

    @asynccontextmanager
    async def _temp_unit(*_args: Any, **_kwargs: Any) -> AsyncIterator[MockModbusUnit]:
        yield unit

    return (
        patch("custom_components.wallter.async_get_unit", return_value=unit),
        patch(
            "custom_components.wallter.config_flow.async_get_temporary_unit",
            side_effect=_temp_unit,
        ),
    )
