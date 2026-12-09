"""Switch platform for Wallter relay channels and water override mode."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.components.switch import (
    SwitchDeviceClass,
    SwitchEntity,
    SwitchEntityDescription,
)

from .const import ChannelType, channel_key, channel_type_for
from .coordinator import WallterWaterFastCoordinator
from .entity import WallterChannelEntity, WallterEntity, WallterEntityDescription
from .protocol import WallterProfile, WaterCapabilities, WaterSystemStatus

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import WallterConfigEntry

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class WallterSwitchDescription(SwitchEntityDescription, WallterEntityDescription):
    """Describe a Wallter switch entity."""


OVERRIDE_MODE_SWITCH = WallterSwitchDescription(
    key="override_mode",
    translation_key="override_mode",
    component="water_fast",
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WallterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Wallter switches."""
    runtime_data = entry.runtime_data
    identity = runtime_data.device.identity

    if identity.profile is WallterProfile.LIGHT and runtime_data.light_fast is not None:
        entities: list[SwitchEntity] = []
        for ch in range(1, identity.channel_count + 1):
            ch_type = channel_type_for(entry.options, ch)
            if ch_type not in (ChannelType.SWITCH, ChannelType.OUTLET):
                continue
            entities.append(
                WallterChannelSwitch(
                    runtime_data.light_fast,
                    WallterSwitchDescription(
                        key=channel_key(ch),
                        translation_key="channel",
                        device_class=(
                            SwitchDeviceClass.OUTLET
                            if ch_type is ChannelType.OUTLET
                            else SwitchDeviceClass.SWITCH
                        ),
                        component="light_fast",
                    ),
                    ch,
                )
            )
        async_add_entities(entities)
        return

    if (
        identity.profile is WallterProfile.WATER
        and runtime_data.water_fast is not None
        and WaterCapabilities.HAS_OVERRIDE_MODE in identity.capabilities
    ):
        async_add_entities(
            [WallterOverrideModeSwitch(runtime_data.water_fast, OVERRIDE_MODE_SWITCH)]
        )


class WallterChannelSwitch(WallterChannelEntity, SwitchEntity):
    """On/off relay channel switch or outlet on ``light_controller``."""

    entity_description: WallterSwitchDescription


class WallterOverrideModeSwitch(
    WallterEntity[WallterWaterFastCoordinator], SwitchEntity
):
    """Timed Cleaning / Emergency Wet-Override Mode switch on ``water_controller``."""

    entity_description: WallterSwitchDescription

    @property
    def is_on(self) -> bool | None:
        """Return whether timed wet-override mode is currently active."""
        snapshot = self.coordinator.data
        if snapshot is None or snapshot.system_status is None:
            return None
        return WaterSystemStatus.OVERRIDE_MODE in snapshot.system_status

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Activate timed wet-override mode."""
        await self._async_set_override(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Deactivate wet-override mode and immediately re-arm leak protection."""
        await self._async_set_override(False)

    async def _async_set_override(self, enabled: bool) -> None:
        await self._async_write(
            self.coordinator.device.async_set_override_mode(enabled),
            also_refresh=self.coordinator.config_entry.runtime_data.slow,
        )
