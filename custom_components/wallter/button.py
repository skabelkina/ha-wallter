"""Button platform for Wallter ``water_controller`` momentary actions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory

from .coordinator import WallterSlowCoordinator, WallterWaterFastCoordinator
from .entity import WallterEntity, WallterEntityDescription, require_exercise_interval
from .protocol import WaterCapabilities

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import WallterConfigEntry

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class WallterButtonDescription(ButtonEntityDescription, WallterEntityDescription):
    """Describe a Wallter momentary action button."""


LEAK_ALARM_ACK_BUTTON = WallterButtonDescription(
    key="leak_alarm_ack",
    translation_key="leak_alarm_ack",
    component="water_fast",
)

EXERCISE_VALVES_NOW_BUTTON = WallterButtonDescription(
    key="exercise_valves_now",
    translation_key="exercise_valves_now",
    entity_category=EntityCategory.DIAGNOSTIC,
    component=("diagnostics", "water_settings"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WallterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Wallter momentary action buttons."""
    runtime_data = entry.runtime_data
    identity = runtime_data.device.identity

    entities: list[ButtonEntity] = [
        WallterLeakAlarmAckButton(
            runtime_data.require_water_fast, LEAK_ALARM_ACK_BUTTON
        )
    ]
    if WaterCapabilities.HAS_VALVE_AUTO_EXERCISE in identity.capabilities:
        entities.append(
            WallterExerciseValvesButton(runtime_data.slow, EXERCISE_VALVES_NOW_BUTTON)
        )
    async_add_entities(entities)


class WallterLeakAlarmAckButton(
    WallterEntity[WallterWaterFastCoordinator], ButtonEntity
):
    """Acknowledge and reset a latched water leak alarm (controller enforces dry-only)."""

    entity_description: WallterButtonDescription

    async def async_press(self) -> None:
        """Send momentary leak alarm acknowledge command (FC16 HR 132 = 1)."""
        await self._async_write(self.coordinator.device.async_ack_leak_alarm())


class WallterExerciseValvesButton(WallterEntity[WallterSlowCoordinator], ButtonEntity):
    """Trigger an immediate motorized valve anti-seize exercise cycle."""

    entity_description: WallterButtonDescription

    async def async_press(self) -> None:
        """Trigger immediate valve exercise if auto-exercise interval is enabled."""
        require_exercise_interval(self.coordinator.device)
        await self._async_write(
            self.coordinator.device.async_exercise_valves_now(),
            also_refresh=self.coordinator.config_entry.runtime_data.water_fast,
        )
