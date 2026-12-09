"""Event platform for Wallter light_controller wall switch buttons."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.event import (
    ButtonEventType,
    EventDeviceClass,
    EventEntity,
    EventEntityDescription,
)
from homeassistant.core import callback

from .coordinator import WallterLightFastCoordinator
from .entity import WallterEntity, WallterEntityDescription
from .protocol import LightCapabilities

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import WallterConfigEntry

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class WallterButtonEventDescription(EventEntityDescription, WallterEntityDescription):
    """Describe a wall-switch button event entity for one channel."""

    channel: int


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WallterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Wallter wall-switch button event entities."""
    runtime_data = entry.runtime_data
    identity = runtime_data.device.identity
    coordinator = runtime_data.require_light_fast

    event_types: list[str] = []
    if LightCapabilities.HAS_SHORT_PRESS_COUNTERS in identity.capabilities:
        event_types.append(ButtonEventType.SINGLE_PRESS)
    if LightCapabilities.HAS_LONG_PRESS in identity.capabilities:
        event_types.extend(
            (ButtonEventType.LONG_PRESS_START, ButtonEventType.LONG_PRESS_END)
        )
    if not event_types:
        return

    component = (
        "light_fast"
        if LightCapabilities.HAS_LONG_PRESS in identity.capabilities
        else "light_button_counters"
    )
    async_add_entities(
        WallterButtonEventEntity(
            coordinator,
            WallterButtonEventDescription(
                key=f"button_{ch:02d}",
                translation_key="button",
                device_class=EventDeviceClass.BUTTON,
                event_types=event_types,
                component=component,
                translation_placeholders={"channel": str(ch)},
                channel=ch,
            ),
        )
        for ch in range(1, identity.channel_count + 1)
    )


class WallterButtonEventEntity(WallterEntity[WallterLightFastCoordinator], EventEntity):
    """Wall switch button event entity (short press & long press start/end)."""

    entity_description: WallterButtonEventDescription

    @callback
    def _handle_coordinator_update(self) -> None:
        """Emit button events detected in the latest fast-poll snapshot."""
        snapshot = self.coordinator.data
        if not self.available or snapshot is None:
            super()._handle_coordinator_update()
            return

        channel = self.entity_description.channel
        matched = [
            event_type
            for event_channel, event_type in snapshot.button_events
            if event_channel == channel
        ]
        if matched:
            for event_type in matched:
                self._trigger_event(event_type)
                self.async_write_ha_state()
        else:
            super()._handle_coordinator_update()
