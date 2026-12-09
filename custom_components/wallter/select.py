"""Select platform for Wallter ``water_controller`` exercise cadence."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.exceptions import ServiceValidationError

from .const import DOMAIN
from .coordinator import WallterSlowCoordinator
from .entity import WallterEntity, WallterEntityDescription
from .protocol import ExerciseInterval, WaterCapabilities

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import WallterConfigEntry

PARALLEL_UPDATES = 1

_OPTION_TO_INTERVAL: dict[str, ExerciseInterval] = {
    item.name.lower(): item for item in ExerciseInterval
}
_INTERVAL_TO_OPTION: dict[int, str] = {
    int(interval): option for option, interval in _OPTION_TO_INTERVAL.items()
}


@dataclass(frozen=True, kw_only=True)
class WallterSelectDescription(SelectEntityDescription, WallterEntityDescription):
    """Describe a Wallter configuration select entity."""


EXERCISE_INTERVAL_SELECT = WallterSelectDescription(
    key="exercise_interval",
    translation_key="exercise_interval",
    entity_category=EntityCategory.CONFIG,
    options=list(_OPTION_TO_INTERVAL),
    component="water_settings",
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WallterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Wallter select entities."""
    runtime_data = entry.runtime_data
    identity = runtime_data.device.identity

    if WaterCapabilities.HAS_VALVE_AUTO_EXERCISE in identity.capabilities:
        async_add_entities(
            [WallterExerciseIntervalSelect(runtime_data.slow, EXERCISE_INTERVAL_SELECT)]
        )


class WallterExerciseIntervalSelect(
    WallterEntity[WallterSlowCoordinator], SelectEntity
):
    """Autonomous valve anti-seize exercise cadence (off / weekly / biweekly)."""

    entity_description: WallterSelectDescription

    @property
    def current_option(self) -> str | None:
        """Return the active cadence option (``None`` if a non-standard hour count is set)."""
        ws = self.coordinator.device.water_settings
        if ws is None or ws.cfg_exercise_interval_hr is None:
            return None
        return _INTERVAL_TO_OPTION.get(ws.cfg_exercise_interval_hr)

    async def async_select_option(self, option: str) -> None:
        """Write the selected cadence (0 / 168 / 336 h) to HR 202."""
        if (interval := _OPTION_TO_INTERVAL.get(option)) is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_exercise_interval",
                translation_placeholders={"option": option},
            )
        await self._async_write(
            self.coordinator.device.async_set_exercise_interval(interval)
        )
