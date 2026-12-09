"""Date/time platform for Wallter ``water_controller`` next valve exercise."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.components.datetime import DateTimeEntity, DateTimeEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import WallterSlowCoordinator
from .entity import WallterEntity, WallterEntityDescription, require_exercise_interval
from .protocol import WaterCapabilities

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import WallterConfigEntry

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class WallterDateTimeDescription(DateTimeEntityDescription, WallterEntityDescription):
    """Describe a Wallter date/time configuration entity."""


NEXT_VALVE_EXERCISE_DATETIME = WallterDateTimeDescription(
    key="next_valve_exercise",
    translation_key="next_valve_exercise",
    entity_category=EntityCategory.CONFIG,
    component=("diagnostics", "water_settings"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WallterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Wallter date/time entities."""
    runtime_data = entry.runtime_data
    identity = runtime_data.device.identity

    if WaterCapabilities.HAS_VALVE_AUTO_EXERCISE in identity.capabilities:
        async_add_entities(
            [
                WallterNextExerciseDateTime(
                    runtime_data.slow, NEXT_VALVE_EXERCISE_DATETIME
                )
            ]
        )


class WallterNextExerciseDateTime(
    WallterEntity[WallterSlowCoordinator], DateTimeEntity
):
    """Stateless next valve anti-seize exercise timestamp backed by HR 202 and HR 86..87."""

    entity_description: WallterDateTimeDescription

    @property
    def native_value(self) -> datetime | None:
        """Return estimated next exercise time (rounded to the hour) in UTC."""
        ws = self.coordinator.device.water_settings
        wd = self.coordinator.device.water_diagnostics
        if ws is None or wd is None:
            return None
        interval = ws.cfg_exercise_interval_hr
        elapsed = wd.hours_since_exercise
        if interval is None or interval < 1 or elapsed is None:
            return None
        remaining_hours = max(0, interval - elapsed)
        now_hour = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
        return now_hour + timedelta(hours=remaining_hours)

    async def async_set_value(self, value: datetime) -> None:
        """Adjust ``hours_since_exercise`` (HR 86..87) so next exercise runs near ``value``."""
        interval = require_exercise_interval(self.coordinator.device)

        target_utc = dt_util.as_utc(value)
        delta_hours = round((target_utc - dt_util.utcnow()).total_seconds() / 3600)
        if not 1 <= delta_hours <= interval:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="exercise_time_out_of_range",
                translation_placeholders={"max_hours": str(interval)},
            )

        await self._async_write(
            self.coordinator.device.async_set_next_exercise_hours_from_now(delta_hours)
        )
