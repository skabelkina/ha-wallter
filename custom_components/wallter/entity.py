"""Base entity classes for Wallter controllers."""

from __future__ import annotations

from collections.abc import Awaitable
import contextlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from modbus_connection import ModbusConnectionError, ModbusError, ModbusTimeoutError

from .const import DOMAIN
from .coordinator import WallterCoordinator, WallterLightFastCoordinator
from .protocol import bit_is_set

if TYPE_CHECKING:
    from .device import WallterDevice


def require_exercise_interval(device: WallterDevice) -> int:
    """Return active valve exercise interval in hours or raise ``ServiceValidationError``."""
    ws = device.water_settings
    interval = ws.cfg_exercise_interval_hr if ws is not None else None
    if interval is None or interval < 1:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="exercise_disabled",
        )
    return interval


@dataclass(frozen=True, kw_only=True)
class WallterEntityDescription(EntityDescription):
    """Describe an entity backed by one or more Wallter Modbus components."""

    component: str | tuple[str, ...]
    translation_placeholders: dict[str, str] | None = None


class WallterEntity[CoordinatorT: WallterCoordinator[Any]](
    CoordinatorEntity[CoordinatorT]
):
    """Shared base entity for all Wallter platforms."""

    _attr_has_entity_name = True
    entity_description: WallterEntityDescription

    def __init__(
        self,
        coordinator: CoordinatorT,
        entity_description: WallterEntityDescription,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.entity_description = entity_description
        self._attr_unique_id = (
            f"{coordinator.config_entry.entry_id}_{entity_description.key}"
        )
        self._attr_device_info = coordinator.device_info
        if entity_description.translation_placeholders is not None:
            self._attr_translation_placeholders = (
                entity_description.translation_placeholders
            )

    @property
    def available(self) -> bool:
        """Return whether all backing Modbus components refreshed successfully."""
        if not super().available or self.coordinator.data is None:
            return False
        failed = self.coordinator.data.failed
        component = self.entity_description.component
        if isinstance(component, str):
            return component not in failed
        return all(name not in failed for name in component)

    async def _async_write(
        self,
        action: Awaitable[None],
        *,
        refresh: bool = True,
        also_refresh: WallterCoordinator[Any] | None = None,
    ) -> None:
        """Run a Modbus write, translating errors and refreshing coordinator state."""
        try:
            await action
        except ModbusTimeoutError as err:
            with contextlib.suppress(ModbusConnectionError):
                await self.coordinator.device.modbus_unit.disconnect()
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="write_failed",
            ) from err
        except (ModbusError, ValueError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="write_failed",
            ) from err
        if refresh:
            await self.coordinator.async_refresh()
        if also_refresh is not None:
            await also_refresh.async_refresh()


class WallterChannelEntity(WallterEntity[WallterLightFastCoordinator]):
    """Shared base for ``light_controller`` relay channels (light / switch / fan)."""

    def __init__(
        self,
        coordinator: WallterLightFastCoordinator,
        entity_description: WallterEntityDescription,
        channel: int,
    ) -> None:
        """Initialize a relay channel entity."""
        super().__init__(coordinator, entity_description)
        self._channel = channel
        self._attr_translation_placeholders = {"channel": str(channel)}

    @property
    def is_on(self) -> bool | None:
        """Return live relay output state from fast telemetry."""
        snapshot = self.coordinator.data
        return bit_is_set(snapshot.output_mask, self._channel) if snapshot else None

    async def async_turn_on(self, *args: Any, **kwargs: Any) -> None:
        """Turn on this relay channel via FC16."""
        await self._async_write(
            self.coordinator.device.async_set_channel(self._channel, True)
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off this relay channel via FC16."""
        await self._async_write(
            self.coordinator.device.async_set_channel(self._channel, False)
        )
