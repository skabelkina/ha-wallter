"""Light platform for Wallter ``light_controller`` relay channels."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.light import (
    ColorMode,
    LightEntity,
    LightEntityDescription,
)

from .const import ChannelType, channel_key, channel_type_for
from .entity import WallterChannelEntity, WallterEntityDescription

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import WallterConfigEntry

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class WallterLightDescription(LightEntityDescription, WallterEntityDescription):
    """Describe one relay channel exposed as a native light entity."""


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WallterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Wallter light channels configured as ``light``."""
    runtime_data = entry.runtime_data
    identity = runtime_data.device.identity
    coordinator = runtime_data.require_light_fast

    async_add_entities(
        WallterChannelLight(
            coordinator,
            WallterLightDescription(
                key=channel_key(ch),
                translation_key="channel",
                component="light_fast",
            ),
            ch,
        )
        for ch in range(1, identity.channel_count + 1)
        if channel_type_for(entry.options, ch) is ChannelType.LIGHT
    )


class WallterChannelLight(WallterChannelEntity, LightEntity):
    """On/off light entity backed by a ``light_controller`` relay channel."""

    _attr_color_mode = ColorMode.ONOFF
    _attr_supported_color_modes = frozenset({ColorMode.ONOFF})
