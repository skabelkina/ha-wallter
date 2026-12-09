"""Data update coordinators and runtime data for Wallter controllers."""

from __future__ import annotations

from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import timedelta
from functools import cached_property
from typing import TYPE_CHECKING

from homeassistant.components.event import ButtonEventType
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_MAC, Platform
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from modbus_connection import ModbusError
from modbus_connection.model import UpdateReport

from .const import (
    DOMAIN,
    LIGHT_FAST_SCAN_INTERVAL,
    LOGGER,
    MANUFACTURER,
    SLOW_SCAN_INTERVAL,
    WATER_FAST_SCAN_INTERVAL,
)
from .device import WallterDevice
from .protocol import LightCapabilities, WaterSystemStatus

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_MAX_SHORT_PRESS_BURST = 20


@dataclass(frozen=True, kw_only=True)
class LightFastSnapshot:
    """Immutable snapshot of ``light_controller`` fast-polled state and events."""

    output_mask: int | None
    long_press_mask: int | None
    short_press_counts: tuple[int, ...] | None
    physical_inputs_mask: int | None
    button_events: tuple[tuple[int, ButtonEventType], ...]
    failed: frozenset[str]


@dataclass(frozen=True, kw_only=True)
class WaterFastSnapshot:
    """Immutable snapshot of ``water_controller`` fast-polled status, masks, and voltages."""

    system_status: WaterSystemStatus | None
    valve_states: int | None
    wet_live_mask: int | None
    wet_latched_mask: int | None
    wire_break_mask: int | None
    voltages: tuple[float | None, ...]
    failed: frozenset[str]


@dataclass
class WallterRuntimeData:
    """Runtime objects owned by a loaded Wallter config entry."""

    device: WallterDevice
    slow: WallterSlowCoordinator
    platforms: tuple[Platform, ...]
    light_fast: WallterLightFastCoordinator | None = None
    water_fast: WallterWaterFastCoordinator | None = None

    @property
    def require_light_fast(self) -> WallterLightFastCoordinator:
        """Return the light fast coordinator on ``light_controller`` entries."""
        if self.light_fast is None:
            raise RuntimeError("light_fast coordinator is not initialized")
        return self.light_fast

    @property
    def require_water_fast(self) -> WallterWaterFastCoordinator:
        """Return the water fast coordinator on ``water_controller`` entries."""
        if self.water_fast is None:
            raise RuntimeError("water_fast coordinator is not initialized")
        return self.water_fast


type WallterConfigEntry = ConfigEntry[WallterRuntimeData]


class WallterCoordinator[DataT](DataUpdateCoordinator[DataT]):
    """Base coordinator sharing device reference and Device Registry metadata."""

    config_entry: WallterConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: WallterConfigEntry,
        device: WallterDevice,
        *,
        group: str,
        update_interval: timedelta,
        always_update: bool = True,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=f"{entry.title} ({group})",
            update_interval=update_interval,
            always_update=always_update,
        )
        self.device = device
        self._failed: frozenset[str] = frozenset()

    @cached_property
    def device_info(self) -> dr.DeviceInfo:
        """Return device registry metadata keyed by the immutable config entry ID."""
        identity = self.device.identity
        connections: set[tuple[str, str]] = (
            {(dr.CONNECTION_NETWORK_MAC, dr.format_mac(mac))}
            if (mac := self.config_entry.data.get(CONF_MAC))
            else set()
        )
        return dr.DeviceInfo(
            identifiers={(DOMAIN, self.config_entry.entry_id)},
            connections=connections,
            manufacturer=MANUFACTURER,
            model=identity.model_name,
            name=self.config_entry.title,
            sw_version=identity.firmware_version,
            hw_version=identity.hw_version,
            serial_number=identity.serial_number,
        )

    def _log_component_transitions(self, report: UpdateReport) -> None:
        """Log component availability transitions once per state change."""
        for name in sorted(report.failed.keys() - self._failed):
            LOGGER.warning(
                "%s: component %s failed to refresh: %s",
                self.name,
                name,
                report.failed[name],
            )
        for name in sorted(self._failed & report.updated):
            LOGGER.info("%s: component %s is available again", self.name, name)
        self._failed = frozenset(report.failed)

    def _raise_if_empty(self, report: UpdateReport) -> None:
        """Raise ``UpdateFailed`` if no component answered the poll."""
        if report.updated:
            return
        errors = list(report.failed.values())
        if not errors:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="no_component_answered",
            )
        raise UpdateFailed(
            translation_domain=DOMAIN,
            translation_key="no_component_answered",
        ) from ExceptionGroup("all Wallter components failed", errors)

    async def _async_poll(self, poll_coro: Awaitable[UpdateReport]) -> UpdateReport:
        """Run a device poll, translating Modbus errors and logging transitions."""
        try:
            report = await poll_coro
        except ModbusError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="modbus_error",
            ) from err

        self._raise_if_empty(report)
        self._log_component_transitions(report)
        return report


class WallterSlowCoordinator(WallterCoordinator[UpdateReport]):
    """Coordinate slow polling (diagnostics and settings) on a Wallter controller."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: WallterConfigEntry,
        device: WallterDevice,
    ) -> None:
        """Initialize the slow-polling coordinator."""
        super().__init__(
            hass,
            entry,
            device,
            group="slow",
            update_interval=SLOW_SCAN_INTERVAL,
        )

    async def _async_update_data(self) -> UpdateReport:
        """Fetch diagnostics and settings registers."""
        return await self._async_poll(self.device.async_update_slow())


class WallterLightFastCoordinator(WallterCoordinator[LightFastSnapshot]):
    """Coordinate 200 ms polling and button event detection on ``light_controller``."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: WallterConfigEntry,
        device: WallterDevice,
    ) -> None:
        """Initialize the light fast-polling coordinator."""
        super().__init__(
            hass,
            entry,
            device,
            group="fast",
            update_interval=LIGHT_FAST_SCAN_INTERVAL,
            always_update=False,
        )
        self._prev_long_press_mask: int | None = None
        self._prev_short_press_counts: tuple[int, ...] | None = None
        self._raw_input_listeners = 0

    @property
    def raw_input_polling_active(self) -> bool:
        """Return whether optional FC02 physical input polling is currently active."""
        return self._raw_input_listeners > 0

    def register_raw_input_listener(self) -> None:
        """Enable optional FC02 polling while at least one input entity is active."""
        self._raw_input_listeners += 1

    def unregister_raw_input_listener(self) -> None:
        """Disable optional FC02 polling once no input entities remain active."""
        self._raw_input_listeners = max(0, self._raw_input_listeners - 1)

    def _reset_button_baselines(self) -> None:
        """Clear baselines so the first poll after reconnect seeds silently."""
        self._prev_long_press_mask = None
        self._prev_short_press_counts = None

    def _detect_long_press_events(
        self, long_press_mask: int | None
    ) -> list[tuple[int, ButtonEventType]]:
        """Detect long-press start/end edges from the active hold bitmask."""
        identity = self.device.identity
        if (
            LightCapabilities.HAS_LONG_PRESS not in identity.capabilities
            or long_press_mask is None
        ):
            return []
        events: list[tuple[int, ButtonEventType]] = []
        if self._prev_long_press_mask is not None:
            changed = long_press_mask ^ self._prev_long_press_mask
            for ch in range(1, identity.channel_count + 1):
                bit = 1 << (ch - 1)
                if changed & bit:
                    events.append(
                        (
                            ch,
                            ButtonEventType.LONG_PRESS_START
                            if (long_press_mask & bit)
                            else ButtonEventType.LONG_PRESS_END,
                        )
                    )
        self._prev_long_press_mask = long_press_mask
        return events

    def _detect_short_press_events(
        self, short_press_counts: tuple[int, ...] | None
    ) -> list[tuple[int, ButtonEventType]]:
        """Detect short-press events from monotonic counter deltas, ignoring implausible jumps."""
        identity = self.device.identity
        if (
            LightCapabilities.HAS_SHORT_PRESS_COUNTERS not in identity.capabilities
            or short_press_counts is None
        ):
            return []
        events: list[tuple[int, ButtonEventType]] = []
        if self._prev_short_press_counts is not None and len(
            self._prev_short_press_counts
        ) == len(short_press_counts):
            for ch, (prev, curr) in enumerate(
                zip(
                    self._prev_short_press_counts,
                    short_press_counts,
                    strict=True,
                ),
                start=1,
            ):
                delta = curr - prev
                if 0 < delta <= _MAX_SHORT_PRESS_BURST:
                    events.extend(
                        (ch, ButtonEventType.SINGLE_PRESS) for _ in range(delta)
                    )
                elif delta > _MAX_SHORT_PRESS_BURST:
                    LOGGER.warning(
                        "%s: ignoring implausible short-press counter jump on button %d (%d -> %d)",
                        self.name,
                        ch,
                        prev,
                        curr,
                    )
        self._prev_short_press_counts = short_press_counts
        return events

    def _detect_button_events(
        self,
        long_press_mask: int | None,
        short_press_counts: tuple[int, ...] | None,
    ) -> tuple[tuple[int, ButtonEventType], ...]:
        """Compute button events from long-press edges and short-press counter deltas."""
        return (
            *self._detect_long_press_events(long_press_mask),
            *self._detect_short_press_events(short_press_counts),
        )

    async def _async_update_data(self) -> LightFastSnapshot:
        """Fetch live relay states, long-press bitmasks, and short-press counters."""
        include_inputs = self._raw_input_listeners > 0
        try:
            report = await self._async_poll(
                self.device.async_update_light_fast(
                    include_physical_inputs=include_inputs
                )
            )
        except UpdateFailed:
            self._reset_button_baselines()
            raise

        light_fast_ok = "light_fast" not in report.failed
        counters_ok = "light_button_counters" not in report.failed
        if not light_fast_ok:
            self._prev_long_press_mask = None
        if not counters_ok:
            self._prev_short_press_counts = None

        output_mask = self.device.light_output_mask() if light_fast_ok else None
        long_press_mask = self.device.light_long_press_mask() if light_fast_ok else None
        short_press_counts = (
            self.device.light_short_press_counts() if counters_ok else None
        )
        physical_inputs_mask = (
            self.device.light_physical_inputs_mask()
            if include_inputs and "light_physical_inputs" not in report.failed
            else None
        )

        button_events = self._detect_button_events(long_press_mask, short_press_counts)

        return LightFastSnapshot(
            output_mask=output_mask,
            long_press_mask=long_press_mask,
            short_press_counts=short_press_counts,
            physical_inputs_mask=physical_inputs_mask,
            button_events=button_events,
            failed=frozenset(report.failed),
        )


class WallterWaterFastCoordinator(WallterCoordinator[WaterFastSnapshot]):
    """Coordinate 1 s fast telemetry polling on ``water_controller``."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: WallterConfigEntry,
        device: WallterDevice,
    ) -> None:
        """Initialize the water fast-polling coordinator."""
        super().__init__(
            hass,
            entry,
            device,
            group="fast",
            update_interval=WATER_FAST_SCAN_INTERVAL,
            always_update=False,
        )

    async def _async_update_data(self) -> WaterFastSnapshot:
        """Fetch live system status, valve/sensor bitmasks, and probe voltages."""
        report = await self._async_poll(self.device.async_update_water_fast())
        if (wf := self.device.water_fast) is None:
            raise RuntimeError("WaterFastTelemetry is not initialized")
        return WaterFastSnapshot(
            system_status=wf.system_status,
            valve_states=wf.valve_states,
            wet_live_mask=wf.leak_sensor_wet_live,
            wet_latched_mask=wf.leak_sensor_wet_latched,
            wire_break_mask=wf.leak_sensor_wire_break,
            voltages=self.device.water_sensor_voltages(),
            failed=frozenset(report.failed),
        )
