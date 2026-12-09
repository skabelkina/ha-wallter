"""Valve platform for Wallter ``water_controller`` motorized shutoff valves."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.valve import (
    ValveDeviceClass,
    ValveEntity,
    ValveEntityDescription,
    ValveEntityFeature,
)

from .coordinator import WallterWaterFastCoordinator
from .entity import WallterEntity, WallterEntityDescription
from .protocol import WaterCapabilities, bit_is_set

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import WallterConfigEntry

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class WallterValveDescription(ValveEntityDescription, WallterEntityDescription):
    """Describe one motorized water shutoff valve."""

    valve: int


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WallterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Wallter motorized shutoff valves."""
    runtime_data = entry.runtime_data
    identity = runtime_data.device.identity

    if WaterCapabilities.HAS_MOTORIZED_VALVES not in identity.capabilities:
        return

    coordinator = runtime_data.require_water_fast
    async_add_entities(
        WallterWaterValve(
            coordinator,
            WallterValveDescription(
                key=f"valve_{valve}",
                translation_key="valve",
                device_class=ValveDeviceClass.WATER,
                component="water_fast",
                translation_placeholders={"valve": str(valve)},
                valve=valve,
            ),
        )
        for valve in identity.active_valves
    )


class WallterWaterValve(WallterEntity[WallterWaterFastCoordinator], ValveEntity):
    """Motorized water shutoff valve (HR 24 readback, FC16 HR 100..107 write; 1=Closed)."""

    entity_description: WallterValveDescription
    _attr_reports_position = False
    _attr_supported_features = ValveEntityFeature.OPEN | ValveEntityFeature.CLOSE

    @property
    def is_closed(self) -> bool | None:
        """Return whether this valve is currently closed (bit=1 means Closed)."""
        snapshot = self.coordinator.data
        return (
            bit_is_set(snapshot.valve_states, self.entity_description.valve)
            if snapshot is not None
            else None
        )

    async def async_open_valve(self) -> None:
        """Open the motorized shutoff valve (writes 0)."""
        await self._async_write(
            self.coordinator.device.async_set_valve_closed(
                self.entity_description.valve, False
            )
        )

    async def async_close_valve(self) -> None:
        """Close the motorized shutoff valve (writes 1)."""
        await self._async_write(
            self.coordinator.device.async_set_valve_closed(
                self.entity_description.valve, True
            )
        )
