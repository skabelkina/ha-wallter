"""Binary sensor platform for Wallter controllers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory

from .coordinator import WallterLightFastCoordinator, WallterWaterFastCoordinator
from .entity import WallterEntity, WallterEntityDescription
from .protocol import LightCapabilities, WallterProfile, WaterSystemStatus, bit_is_set

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import WallterConfigEntry

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class WallterRawInputDescription(
    BinarySensorEntityDescription, WallterEntityDescription
):
    """Describe an optional diagnostic FC02 raw wall-switch input binary sensor."""

    channel: int


@dataclass(frozen=True, kw_only=True)
class WallterWaterBinarySensorDescription(
    BinarySensorEntityDescription, WallterEntityDescription
):
    """Describe a ``water_controller`` fast-polled binary sensor."""

    flag: WaterSystemStatus


WATER_BINARY_SENSOR_DESCRIPTIONS: tuple[WallterWaterBinarySensorDescription, ...] = (
    WallterWaterBinarySensorDescription(
        key="alarm_active",
        translation_key="alarm_active",
        device_class=BinarySensorDeviceClass.MOISTURE,
        component="water_fast",
        flag=WaterSystemStatus.ALARM_ACTIVE,
    ),
    WallterWaterBinarySensorDescription(
        key="fault_active",
        translation_key="fault_active",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        component="water_fast",
        flag=WaterSystemStatus.FAULT_ACTIVE,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WallterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Wallter binary sensors."""
    runtime_data = entry.runtime_data
    identity = runtime_data.device.identity

    if (
        identity.profile is WallterProfile.LIGHT
        and runtime_data.light_fast is not None
        and LightCapabilities.HAS_RAW_INPUT_BUTTONS in identity.capabilities
    ):
        async_add_entities(
            WallterRawInputBinarySensor(
                runtime_data.light_fast,
                WallterRawInputDescription(
                    key=f"input_{ch:02d}",
                    translation_key="input",
                    entity_category=EntityCategory.DIAGNOSTIC,
                    entity_registry_enabled_default=False,
                    component="light_physical_inputs",
                    translation_placeholders={"channel": str(ch)},
                    channel=ch,
                ),
            )
            for ch in range(1, identity.channel_count + 1)
        )
        return

    if identity.profile is WallterProfile.WATER and runtime_data.water_fast is not None:
        async_add_entities(
            WallterWaterBinarySensor(runtime_data.water_fast, description)
            for description in WATER_BINARY_SENSOR_DESCRIPTIONS
        )


class WallterRawInputBinarySensor(
    WallterEntity[WallterLightFastCoordinator], BinarySensorEntity
):
    """Optional diagnostic raw physical wall-input contact state (FC02)."""

    entity_description: WallterRawInputDescription

    async def async_added_to_hass(self) -> None:
        """Enable on-demand FC02 polling when this entity is active."""
        await super().async_added_to_hass()
        was_active = self.coordinator.raw_input_polling_active
        self.coordinator.register_raw_input_listener()
        if (
            not was_active
            and self.coordinator.data is not None
            and self.coordinator.data.physical_inputs_mask is None
        ):
            await self.coordinator.async_request_refresh()

    async def async_will_remove_from_hass(self) -> None:
        """Release on-demand FC02 polling hold when this entity is removed."""
        self.coordinator.unregister_raw_input_listener()
        await super().async_will_remove_from_hass()

    @property
    def is_on(self) -> bool | None:
        """Return raw contact state from the latest fast-poll snapshot."""
        snapshot = self.coordinator.data
        return (
            bit_is_set(snapshot.physical_inputs_mask, self.entity_description.channel)
            if snapshot is not None
            else None
        )


class WallterWaterBinarySensor(
    WallterEntity[WallterWaterFastCoordinator], BinarySensorEntity
):
    """Water controller leak alarm or sensor fault binary sensor."""

    entity_description: WallterWaterBinarySensorDescription

    @property
    def is_on(self) -> bool | None:
        """Return live binary state from the water fast snapshot."""
        snapshot = self.coordinator.data
        if snapshot is None or snapshot.system_status is None:
            return None
        return self.entity_description.flag in snapshot.system_status
