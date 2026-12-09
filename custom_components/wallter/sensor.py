"""Sensor platform for Wallter controllers."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfElectricPotential, UnitOfTime

from .coordinator import (
    WallterCoordinator,
    WallterSlowCoordinator,
    WallterWaterFastCoordinator,
    WaterFastSnapshot,
)
from .entity import WallterEntity, WallterEntityDescription
from .protocol import WallterProfile, WaterCapabilities, WaterSystemStatus, bit_is_set

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import WallterConfigEntry

PARALLEL_UPDATES = 0

WATER_STATUS_OPTIONS: tuple[str, ...] = (
    "armed",
    "leak_alarm",
    "override",
    "exercising",
)
LEAK_SENSOR_STATE_OPTIONS: tuple[str, ...] = (
    "dry",
    "wet",
    "latched",
    "disconnected",
)


@dataclass(frozen=True, kw_only=True)
class WallterSensorEntityDescription[CoordinatorT: WallterCoordinator[Any]](
    SensorEntityDescription, WallterEntityDescription
):
    """Describe a sensor backed by a Wallter coordinator."""

    value_fn: Callable[[CoordinatorT], float | int | str | None]


COMMON_SENSOR_DESCRIPTIONS: tuple[
    WallterSensorEntityDescription[WallterSlowCoordinator], ...
] = (
    WallterSensorEntityDescription(
        key="uptime_minutes",
        translation_key="uptime_minutes",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=1,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        component="diagnostics",
        value_fn=lambda c: c.device.diagnostics.uptime_minutes,
    ),
    WallterSensorEntityDescription(
        key="boot_count",
        translation_key="boot_count",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        component="diagnostics",
        value_fn=lambda c: c.device.diagnostics.boot_count,
    ),
)

WATER_OVERRIDE_REMAINING_DESCRIPTION: WallterSensorEntityDescription[
    WallterSlowCoordinator
] = WallterSensorEntityDescription(
    key="override_remaining_sec",
    translation_key="override_remaining_sec",
    device_class=SensorDeviceClass.DURATION,
    native_unit_of_measurement=UnitOfTime.SECONDS,
    suggested_unit_of_measurement=UnitOfTime.MINUTES,
    suggested_display_precision=0,
    state_class=SensorStateClass.MEASUREMENT,
    entity_category=EntityCategory.DIAGNOSTIC,
    component="diagnostics",
    value_fn=lambda c: (
        c.device.water_diagnostics.override_remaining_sec
        if c.device.water_diagnostics is not None
        else None
    ),
)

WATER_EXERCISE_DIAGNOSTIC_DESCRIPTIONS: tuple[
    WallterSensorEntityDescription[WallterSlowCoordinator], ...
] = (
    WallterSensorEntityDescription(
        key="valve_exercise_count",
        translation_key="valve_exercise_count",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        component="diagnostics",
        value_fn=lambda c: (
            c.device.water_diagnostics.valve_exercise_count
            if c.device.water_diagnostics is not None
            else None
        ),
    ),
    WallterSensorEntityDescription(
        key="hours_since_exercise",
        translation_key="hours_since_exercise",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=0,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        component="diagnostics",
        value_fn=lambda c: (
            c.device.water_diagnostics.hours_since_exercise
            if c.device.water_diagnostics is not None
            else None
        ),
    ),
)


def _water_status_value(
    snapshot: WaterFastSnapshot | None,
    *,
    has_override: bool,
    has_exercise: bool,
) -> str | None:
    """Decode operational mode from ``WaterSystemStatus`` (HR 16)."""
    if snapshot is None or snapshot.system_status is None:
        return None
    status = snapshot.system_status
    if WaterSystemStatus.ALARM_ACTIVE in status:
        return "leak_alarm"
    if has_override and WaterSystemStatus.OVERRIDE_MODE in status:
        return "override"
    if has_exercise and WaterSystemStatus.VALVE_EXERCISING in status:
        return "exercising"
    return "armed"


def _leak_sensor_state_value(
    snapshot: WaterFastSnapshot | None, sensor: int, *, has_latch: bool
) -> str | None:
    """Decode probe state in priority order: wet > latched > disconnected > dry."""
    if (
        snapshot is None
        or snapshot.wet_live_mask is None
        or snapshot.wire_break_mask is None
    ):
        return None
    if bit_is_set(snapshot.wet_live_mask, sensor):
        return "wet"
    if has_latch and bit_is_set(snapshot.wet_latched_mask, sensor):
        return "latched"
    if bit_is_set(snapshot.wire_break_mask, sensor):
        return "disconnected"
    return "dry"


def _water_status_description(
    capabilities: WaterCapabilities,
) -> WallterSensorEntityDescription[WallterWaterFastCoordinator]:
    """Build the capability-gated operational status enum sensor description."""
    has_override = WaterCapabilities.HAS_OVERRIDE_MODE in capabilities
    has_exercise = WaterCapabilities.HAS_VALVE_AUTO_EXERCISE in capabilities
    excluded: set[str] = set()
    if not has_override:
        excluded.add("override")
    if not has_exercise:
        excluded.add("exercising")
    return WallterSensorEntityDescription(
        key="status",
        translation_key="water_status",
        device_class=SensorDeviceClass.ENUM,
        options=[opt for opt in WATER_STATUS_OPTIONS if opt not in excluded],
        component="water_fast",
        value_fn=lambda c, ho=has_override, he=has_exercise: _water_status_value(
            c.data, has_override=ho, has_exercise=he
        ),
    )


def _leak_probe_descriptions(
    sensor: int, *, has_latch: bool
) -> tuple[WallterSensorEntityDescription[WallterWaterFastCoordinator], ...]:
    """Build state enum and diagnostic voltage descriptions for one leak probe."""
    placeholders = {"sensor": str(sensor)}
    state_options = [
        opt for opt in LEAK_SENSOR_STATE_OPTIONS if has_latch or opt != "latched"
    ]
    return (
        WallterSensorEntityDescription(
            key=f"sensor_{sensor}_state",
            translation_key="leak_sensor_state",
            device_class=SensorDeviceClass.ENUM,
            options=state_options,
            component="water_fast",
            translation_placeholders=placeholders,
            value_fn=lambda c, s=sensor, hl=has_latch: _leak_sensor_state_value(
                c.data, s, has_latch=hl
            ),
        ),
        WallterSensorEntityDescription(
            key=f"sensor_{sensor}_voltage",
            translation_key="leak_sensor_voltage",
            device_class=SensorDeviceClass.VOLTAGE,
            native_unit_of_measurement=UnitOfElectricPotential.VOLT,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=2,
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
            component="water_fast",
            translation_placeholders=placeholders,
            value_fn=lambda c, s=sensor: (
                c.data.voltages[s - 1]
                if c.data is not None and s <= len(c.data.voltages)
                else None
            ),
        ),
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WallterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Wallter sensors."""
    runtime_data = entry.runtime_data
    identity = runtime_data.device.identity

    entities: list[SensorEntity] = [
        WallterSensor(runtime_data.slow, description)
        for description in COMMON_SENSOR_DESCRIPTIONS
    ]

    if identity.profile is WallterProfile.WATER and isinstance(
        identity.capabilities, WaterCapabilities
    ):
        if runtime_data.water_fast is not None:
            entities.append(
                WallterSensor(
                    runtime_data.water_fast,
                    _water_status_description(identity.capabilities),
                )
            )
        if WaterCapabilities.HAS_OVERRIDE_MODE in identity.capabilities:
            entities.append(
                WallterSensor(runtime_data.slow, WATER_OVERRIDE_REMAINING_DESCRIPTION)
            )
        if WaterCapabilities.HAS_VALVE_AUTO_EXERCISE in identity.capabilities:
            entities.extend(
                WallterSensor(runtime_data.slow, description)
                for description in WATER_EXERCISE_DIAGNOSTIC_DESCRIPTIONS
            )
        if (
            runtime_data.water_fast is not None
            and WaterCapabilities.HAS_ANALOG_LEAK_SENSORS in identity.capabilities
        ):
            has_latch = WaterCapabilities.HAS_PER_SENSOR_LATCH in identity.capabilities
            for sensor in identity.active_sensors:
                entities.extend(
                    WallterSensor(runtime_data.water_fast, description)
                    for description in _leak_probe_descriptions(
                        sensor, has_latch=has_latch
                    )
                )

    async_add_entities(entities)


class WallterSensor[CoordinatorT: WallterCoordinator[Any]](
    WallterEntity[CoordinatorT], SensorEntity
):
    """Representation of a Wallter sensor entity."""

    entity_description: WallterSensorEntityDescription[CoordinatorT]

    @property
    def native_value(self) -> float | int | str | None:
        """Return the current sensor reading."""
        return self.entity_description.value_fn(self.coordinator)
