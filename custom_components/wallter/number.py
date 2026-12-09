"""Number platform for Wallter controller configuration registers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import EntityCategory, UnitOfElectricPotential, UnitOfTime
from homeassistant.exceptions import ServiceValidationError

from .const import DOMAIN
from .coordinator import WallterSlowCoordinator
from .entity import WallterEntity, WallterEntityDescription
from .protocol import (
    DISCONNECT_THRESHOLD_MAX_V,
    DISCONNECT_THRESHOLD_MIN_V,
    LEAK_DEBOUNCE_MAX_MS,
    LEAK_DEBOUNCE_MIN_MS,
    LEAK_THRESHOLD_MAX_V,
    LEAK_THRESHOLD_MIN_V,
    LONG_PRESS_MAX_MS,
    LONG_PRESS_MIN_MS,
    OVERRIDE_DURATION_MAX_SEC,
    WallterProfile,
    WaterCapabilities,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import WallterConfigEntry

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class WallterNumberDescription(NumberEntityDescription, WallterEntityDescription):
    """Describe a writable numeric setting register on a Wallter component."""

    component: str
    active_min_value: float | None = None
    wire_scale: float = 1.0


LIGHT_LONG_PRESS_DURATION = WallterNumberDescription(
    key="cfg_long_press_duration",
    translation_key="cfg_long_press_duration",
    device_class=NumberDeviceClass.DURATION,
    entity_category=EntityCategory.CONFIG,
    mode=NumberMode.BOX,
    native_unit_of_measurement=UnitOfTime.SECONDS,
    native_min_value=LONG_PRESS_MIN_MS / 1000,
    native_max_value=LONG_PRESS_MAX_MS / 1000,
    native_step=0.1,
    wire_scale=1000.0,
    component="light_settings",
)

WATER_LEAK_DEBOUNCE = WallterNumberDescription(
    key="cfg_leak_debounce",
    translation_key="cfg_leak_debounce",
    device_class=NumberDeviceClass.DURATION,
    entity_category=EntityCategory.CONFIG,
    mode=NumberMode.BOX,
    native_unit_of_measurement=UnitOfTime.SECONDS,
    native_min_value=LEAK_DEBOUNCE_MIN_MS / 1000,
    native_max_value=LEAK_DEBOUNCE_MAX_MS / 1000,
    native_step=0.1,
    wire_scale=1000.0,
    component="water_settings",
)

WATER_OVERRIDE_DURATION = WallterNumberDescription(
    key="cfg_override_duration_sec",
    translation_key="cfg_override_duration_sec",
    device_class=NumberDeviceClass.DURATION,
    entity_category=EntityCategory.CONFIG,
    mode=NumberMode.BOX,
    native_unit_of_measurement=UnitOfTime.HOURS,
    native_min_value=0.25,
    native_max_value=OVERRIDE_DURATION_MAX_SEC / 3600,
    native_step=0.25,
    wire_scale=3600.0,
    component="water_settings",
)

_THRESHOLD_SPECS: tuple[tuple[str, str, float, float], ...] = (
    (
        "leak_threshold",
        "sensor_leak_threshold",
        LEAK_THRESHOLD_MIN_V,
        LEAK_THRESHOLD_MAX_V,
    ),
    (
        "disconnect_threshold",
        "sensor_disconnect_threshold",
        DISCONNECT_THRESHOLD_MIN_V,
        DISCONNECT_THRESHOLD_MAX_V,
    ),
)


def _sensor_threshold_descriptions(
    active_sensors: tuple[int, ...],
) -> list[WallterNumberDescription]:
    """Build per-sensor leak and disconnect threshold descriptions."""
    return [
        WallterNumberDescription(
            key=f"cfg_sensor_{sensor}_{suffix}",
            translation_key=translation_key,
            device_class=NumberDeviceClass.VOLTAGE,
            entity_category=EntityCategory.CONFIG,
            entity_registry_enabled_default=False,
            mode=NumberMode.BOX,
            native_unit_of_measurement=UnitOfElectricPotential.VOLT,
            native_min_value=0.0,
            native_max_value=max_v,
            native_step=0.01,
            active_min_value=min_v,
            component="water_settings",
            translation_placeholders={"sensor": str(sensor)},
        )
        for sensor in active_sensors
        for suffix, translation_key, min_v, max_v in _THRESHOLD_SPECS
    ]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WallterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up writable Wallter configuration numbers."""
    runtime_data = entry.runtime_data
    identity = runtime_data.device.identity

    if identity.profile is WallterProfile.LIGHT:
        async_add_entities(
            [WallterNumber(runtime_data.slow, LIGHT_LONG_PRESS_DURATION)]
        )
        return

    if identity.profile is WallterProfile.WATER and isinstance(
        identity.capabilities, WaterCapabilities
    ):
        descriptions: list[WallterNumberDescription] = [WATER_LEAK_DEBOUNCE]
        if WaterCapabilities.HAS_OVERRIDE_MODE in identity.capabilities:
            descriptions.append(WATER_OVERRIDE_DURATION)
        if WaterCapabilities.HAS_ANALOG_LEAK_SENSORS in identity.capabilities:
            descriptions.extend(_sensor_threshold_descriptions(identity.active_sensors))
        async_add_entities(
            WallterNumber(runtime_data.slow, description)
            for description in descriptions
        )


class WallterNumber(WallterEntity[WallterSlowCoordinator], NumberEntity):
    """Writable Wallter numeric configuration register."""

    entity_description: WallterNumberDescription

    @property
    def native_value(self) -> float | None:
        """Return the current configuration register value in display units."""
        desc = self.entity_description
        component = getattr(self.coordinator.device, desc.component)
        value = getattr(component, desc.key) if component is not None else None
        if value is None:
            return None
        return round(float(value) / desc.wire_scale, 2)

    async def async_set_native_value(self, value: float) -> None:
        """Validate and write a new setting value to the controller."""
        desc = self.entity_description
        if desc.active_min_value is not None:
            rounded = round(float(value), 2)
            max_v = desc.native_max_value or 0.0
            if rounded != 0.0 and not (desc.active_min_value <= rounded <= max_v):
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="invalid_voltage_threshold",
                    translation_placeholders={
                        "min_v": f"{desc.active_min_value:.2f}",
                        "max_v": f"{max_v:.2f}",
                    },
                )
            wire_value: float | int = rounded
        else:
            wire_value = round(float(value) * desc.wire_scale)

        component = getattr(self.coordinator.device, desc.component)
        await self._async_write(component.write(desc.key, wire_value))
