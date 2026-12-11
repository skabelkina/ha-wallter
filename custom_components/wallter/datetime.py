"""Date/time platform for Wallter ``water_controller`` next valve exercise."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.components.datetime import DateTimeEntity, DateTimeEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import callback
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
_PHASE_JITTER_TOLERANCE = timedelta(hours=1)


def _round_to_hour(value: datetime) -> datetime:
    """Round a UTC datetime to the nearest whole hour."""
    return (value + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)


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
    """Next valve anti-seize exercise timestamp backed by HR 202 and HR 86..87."""

    entity_description: WallterDateTimeDescription

    def __init__(
        self,
        coordinator: WallterSlowCoordinator,
        entity_description: WallterDateTimeDescription,
    ) -> None:
        """Initialize the next exercise datetime entity."""
        super().__init__(coordinator, entity_description)
        self._next_exercise: datetime | None = None
        self._last_interval: int | None = None
        self._last_elapsed: int | None = None
        self._sync_next_exercise()

    @property
    def native_value(self) -> datetime | None:
        """Return estimated next exercise time (rounded to the hour) in UTC."""
        return self._next_exercise

    @callback
    def _handle_coordinator_update(self) -> None:
        """Update cached next-exercise timestamp on slow coordinator polls."""
        self._sync_next_exercise()
        super()._handle_coordinator_update()

    def _reset_cache(self) -> None:
        """Clear cached schedule state when exercise is disabled."""
        self._next_exercise = None
        self._last_interval = None
        self._last_elapsed = None

    def _sync_next_exercise(self) -> None:
        """Recompute the cached timestamp while suppressing ±1 h wall/device phase jitter."""
        if not self.available:
            return
        ws = self.coordinator.device.water_settings
        wd = self.coordinator.device.water_diagnostics
        if ws is None or wd is None:
            self._reset_cache()
            return
        interval = ws.cfg_exercise_interval_hr
        elapsed = wd.hours_since_exercise
        if interval is None or interval < 1 or elapsed is None:
            self._reset_cache()
            return
        remaining_hours = max(0, interval - elapsed)
        now_hour = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
        candidate = now_hour + timedelta(hours=remaining_hours)
        if (
            self._next_exercise is None
            or interval != self._last_interval
            or (self._last_elapsed is not None and elapsed < self._last_elapsed)
            or abs(candidate - self._next_exercise) > _PHASE_JITTER_TOLERANCE
        ):
            self._next_exercise = candidate
        self._last_interval = interval
        self._last_elapsed = elapsed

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
            self.coordinator.device.async_set_next_exercise_hours_from_now(delta_hours),
            refresh=False,
        )
        self._next_exercise = _round_to_hour(target_utc)
        self._last_interval = interval
        self._last_elapsed = interval - delta_hours
        await self.coordinator.async_refresh()
