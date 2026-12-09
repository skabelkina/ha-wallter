"""Top-level Wallter Modbus device object over ``modbus-connection``."""

from __future__ import annotations

from collections.abc import Iterable
import logging
from typing import TYPE_CHECKING

from modbus_connection.model import ComponentGroup, Device, Raw, UpdateReport

from .protocol import (
    LIGHT_CHANNEL_CMD_BASE_HR,
    MAX_WATER_SENSORS,
    WATER_LEAK_ALARM_ACK_HR,
    WATER_OVERRIDE_MODE_HR,
    WATER_VALVE_CMD_BASE_HR,
    CommonDiagnostics,
    DeviceIdentity,
    ExerciseInterval,
    Identity,
    LightButtonCounter,
    LightCapabilities,
    LightFastTelemetry,
    LightPhysicalInput,
    LightSettings,
    WallterProfile,
    WaterDiagnostics,
    WaterFastTelemetry,
    WaterSettings,
    parse_identity,
)

if TYPE_CHECKING:
    from modbus_connection import ModbusUnit

_LOGGER = logging.getLogger(__name__)

_SLOW_COMPONENTS: tuple[str, ...] = ("diagnostics", "light_settings", "water_settings")
_LIGHT_FAST_COMPONENTS: tuple[str, ...] = ("light_fast", "light_button_counters")
_LIGHT_FAST_WITH_INPUTS: tuple[str, ...] = (
    "light_fast",
    "light_button_counters",
    "light_physical_inputs",
)
_ALL_COMPONENTS: tuple[str, ...] = (
    "identity_regs",
    *_SLOW_COMPONENTS,
    *_LIGHT_FAST_WITH_INPUTS,
    "water_fast",
)


def _combine_24bit(low_16: int | None, high_8: int | None, count: int) -> int | None:
    """Combine a 16-bit low register and 8-bit high register, masked to ``count`` bits."""
    if low_16 is None or high_8 is None:
        return None
    mask = (1 << count) - 1
    return (low_16 | ((high_8 & 0xFF) << 16)) & mask


class WallterDevice(Device):
    """Self-describing Wallter Modbus TCP controller."""

    def __init__(self, unit: ModbusUnit) -> None:
        """Initialize the Wallter controller wrapper."""
        super().__init__(unit)
        self.identity_regs = Identity(unit)
        self.diagnostics: CommonDiagnostics = CommonDiagnostics(unit)

        self.light_fast: LightFastTelemetry | None = None
        self.light_button_counters: ComponentGroup | None = None
        self.light_physical_inputs: ComponentGroup | None = None
        self.light_settings: LightSettings | None = None

        self.water_fast: WaterFastTelemetry | None = None
        self.water_settings: WaterSettings | None = None

        self._button_counters: tuple[LightButtonCounter, ...] = ()
        self._physical_inputs: tuple[LightPhysicalInput, ...] = ()
        self._identity: DeviceIdentity | None = None

    @property
    def identity(self) -> DeviceIdentity:
        """Return validated ``DeviceIdentity`` populated during setup."""
        if self._identity is None:
            raise RuntimeError("WallterDevice has not completed setup yet")
        return self._identity

    @property
    def water_diagnostics(self) -> WaterDiagnostics | None:
        """Return typed ``WaterDiagnostics`` component when running on Profile 2."""
        if isinstance(self.diagnostics, WaterDiagnostics):
            return self.diagnostics
        return None

    @property
    def connected(self) -> bool:
        """Return whether the underlying Modbus TCP transport is currently connected."""
        return self.modbus_unit.connected

    async def _async_setup(self) -> None:
        """Read and validate the HR 0..15 identity header once on connect."""
        await self.identity_regs.async_update(notify=False)
        identity = parse_identity(self.identity_regs)
        self._identity = identity

        if identity.profile is WallterProfile.LIGHT:
            self._setup_light_components(identity)
        elif identity.profile is WallterProfile.WATER:
            self._setup_water_components()

        _LOGGER.debug(
            "Detected Wallter %s (fw=%s, proto=%s, serial=%s, caps=%s)",
            identity.model_name,
            identity.firmware_version,
            identity.protocol_version,
            identity.serial_number,
            identity.capability_names,
        )

    def _setup_light_components(self, identity: DeviceIdentity) -> None:
        """Instantiate profile-1 components sized to ``channel_count``."""
        self.light_fast = LightFastTelemetry(self.modbus_unit)
        self.light_settings = LightSettings(self.modbus_unit)

        channels = range(1, identity.channel_count + 1)
        if LightCapabilities.HAS_SHORT_PRESS_COUNTERS in identity.capabilities:
            self._button_counters = tuple(
                LightButtonCounter(self.modbus_unit, index=ch) for ch in channels
            )
            self.light_button_counters = ComponentGroup(
                self.modbus_unit, self._button_counters
            )

        if LightCapabilities.HAS_RAW_INPUT_BUTTONS in identity.capabilities:
            self._physical_inputs = tuple(
                LightPhysicalInput(self.modbus_unit, index=ch) for ch in channels
            )
            self.light_physical_inputs = ComponentGroup(
                self.modbus_unit, self._physical_inputs
            )

    def _setup_water_components(self) -> None:
        """Instantiate profile-2 water controller components."""
        self.diagnostics = WaterDiagnostics(self.modbus_unit)
        self.water_fast = WaterFastTelemetry(self.modbus_unit)
        self.water_settings = WaterSettings(self.modbus_unit)

    def light_output_mask(self) -> int | None:
        """Return 24-bit relay output bitmask for active channels."""
        if self.light_fast is None:
            return None
        return _combine_24bit(
            self.light_fast.output_states_1_16,
            self.light_fast.output_states_17_24,
            self.identity.channel_count,
        )

    def light_long_press_mask(self) -> int | None:
        """Return 24-bit long-press/hold bitmask for active channels."""
        if self.light_fast is None:
            return None
        return _combine_24bit(
            self.light_fast.long_press_1_16,
            self.light_fast.long_press_17_24,
            self.identity.channel_count,
        )

    def light_short_press_counts(self) -> tuple[int, ...] | None:
        """Return per-channel short-press counters in ``1..channel_count`` order."""
        if not self._button_counters:
            return None
        values: list[int] = []
        for counter in self._button_counters:
            if counter.count is None:
                return None
            values.append(int(counter.count))
        return tuple(values)

    def light_physical_inputs_mask(self) -> int | None:
        """Return bitmask of raw FC02 physical inputs when polled."""
        if not self._physical_inputs:
            return None
        mask = 0
        for idx, contact in enumerate(self._physical_inputs):
            if contact.pressed is None:
                return None
            if contact.pressed:
                mask |= 1 << idx
        return mask

    def water_sensor_voltages(self) -> tuple[float | None, ...]:
        """Return rounded probe voltages for sensors 1..4."""
        if (wf := self.water_fast) is None:
            return (None,) * MAX_WATER_SENSORS
        raw = (
            wf.leak_sensor_1_voltage,
            wf.leak_sensor_2_voltage,
            wf.leak_sensor_3_voltage,
            wf.leak_sensor_4_voltage,
        )
        return tuple(round(float(v), 2) if v is not None else None for v in raw)

    async def async_update_light_fast(
        self, *, include_physical_inputs: bool = False
    ) -> UpdateReport:
        """Refresh fast telemetry, button counters, and optional FC02 physical inputs."""
        targets = (
            _LIGHT_FAST_WITH_INPUTS
            if include_physical_inputs
            else _LIGHT_FAST_COMPONENTS
        )
        return await self.async_poll(targets)

    async def async_update_water_fast(self) -> UpdateReport:
        """Refresh water controller fast telemetry (HR 16..31)."""
        return await self.async_poll(("water_fast",))

    async def async_update_slow(self) -> UpdateReport:
        """Refresh slow-changing diagnostics and settings."""
        return await self.async_poll(_SLOW_COMPONENTS)

    async def _write_int32_flag(self, address: int, value: bool) -> None:
        """Write a big-endian FC16 ``int32`` boolean command (0 or 1)."""
        await self.modbus_unit.write_registers(address, [0, int(value)])

    def _require_exercise_interval(self) -> tuple[WaterDiagnostics, int]:
        """Return ``(water_diagnostics, interval_hr)`` when auto-exercise is enabled."""
        if self.water_settings is None or self.water_diagnostics is None:
            raise RuntimeError("Water controller components are not initialized")
        interval = self.water_settings.cfg_exercise_interval_hr
        if interval is None or interval < 1:
            raise ValueError("Valve auto-exercise is disabled (interval is 0 h)")
        return self.water_diagnostics, interval

    async def async_set_channel(self, channel: int, state: bool) -> None:
        """Write an ON/OFF relay command to ``chXX_cmd`` via FC16 ``int32``."""
        if not 1 <= channel <= self.identity.channel_count:
            raise ValueError(
                f"channel {channel} is outside 1..{self.identity.channel_count}"
            )
        await self._write_int32_flag(
            LIGHT_CHANNEL_CMD_BASE_HR + 2 * (channel - 1), state
        )

    async def async_set_valve_closed(self, valve: int, closed: bool) -> None:
        """Write a motorized valve close/open command via FC16 ``int32`` (1=Closed)."""
        if valve not in self.identity.active_valves:
            raise ValueError(f"valve {valve} is not active on this controller")
        await self._write_int32_flag(WATER_VALVE_CMD_BASE_HR + 2 * (valve - 1), closed)

    async def async_ack_leak_alarm(self) -> None:
        """Send momentary dry-only leak alarm acknowledge (FC16 ``int32(1)``)."""
        await self._write_int32_flag(WATER_LEAK_ALARM_ACK_HR, True)

    async def async_set_override_mode(self, enabled: bool) -> None:
        """Enable or disable timed wet-override mode (FC16 ``int32``)."""
        await self._write_int32_flag(WATER_OVERRIDE_MODE_HR, enabled)

    async def async_set_exercise_interval(self, interval: ExerciseInterval) -> None:
        """Write autonomous valve exercise cadence (0/168/336 h) via FC06."""
        if self.water_settings is None:
            raise RuntimeError("WaterSettings is not initialized")
        await self.water_settings.write("cfg_exercise_interval_hr", int(interval))

    async def async_exercise_valves_now(self) -> None:
        """Trigger an immediate valve exercise cycle by writing ``cfg_exercise_interval_hr``."""
        diagnostics, interval = self._require_exercise_interval()
        await diagnostics.write("hours_since_exercise", interval)

    async def async_set_next_exercise_hours_from_now(self, delta_hours: int) -> None:
        """Phase-align ``hours_since_exercise`` so next exercise runs in ``delta_hours``."""
        diagnostics, interval = self._require_exercise_interval()
        if not 1 <= delta_hours <= interval:
            raise ValueError(
                f"next exercise offset {delta_hours} h must be within 1..{interval} h"
            )
        await diagnostics.write("hours_since_exercise", interval - delta_hours)

    async def async_read_raw(self, names: Iterable[str] | None = None) -> Raw:
        """Read undecoded register and bit maps for diagnostics."""
        return await super().async_read_raw(_ALL_COMPONENTS if names is None else names)
