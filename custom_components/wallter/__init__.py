"""The Wallter integration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.modbus import async_get_unit
from homeassistant.const import Platform
from homeassistant.exceptions import (
    ConfigEntryError,
    ConfigEntryNotReady,
    HomeAssistantError,
)
from homeassistant.helpers import config_validation as cv, entity_registry as er
from modbus_connection import ModbusError

from .config_flow import connection_params
from .const import (
    DOMAIN,
    MODBUS_CONNECT_DELAY,
    MODBUS_MESSAGE_SPACING,
    MODBUS_TIMEOUT,
    UNIT_ID,
    channel_key,
    channel_platform,
    channel_type_for,
)
from .coordinator import (
    WallterConfigEntry,
    WallterLightFastCoordinator,
    WallterRuntimeData,
    WallterSlowCoordinator,
    WallterWaterFastCoordinator,
)
from .device import WallterDevice
from .protocol import WallterProfile, WallterProtocolError

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

LIGHT_PLATFORMS: tuple[Platform, ...] = (
    Platform.BINARY_SENSOR,
    Platform.EVENT,
    Platform.FAN,
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
)
WATER_PLATFORMS: tuple[Platform, ...] = (
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.DATETIME,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.VALVE,
)

CHANNEL_DOMAINS: tuple[Platform, ...] = (
    Platform.LIGHT,
    Platform.FAN,
    Platform.SWITCH,
)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


def _cleanup_mismatched_channel_entities(
    hass: HomeAssistant, entry: WallterConfigEntry, channel_count: int
) -> None:
    """Remove stale channel entities from domains no longer matching ``entry.options``."""
    ent_reg = er.async_get(hass)
    for ch in range(1, channel_count + 1):
        target = channel_platform(channel_type_for(entry.options, ch))
        unique_id = f"{entry.entry_id}_{channel_key(ch)}"
        for domain in CHANNEL_DOMAINS:
            if domain is target:
                continue
            if (
                entity_id := ent_reg.async_get_entity_id(domain, DOMAIN, unique_id)
            ) is not None:
                ent_reg.async_remove(entity_id)


async def async_setup_entry(hass: HomeAssistant, entry: WallterConfigEntry) -> None:
    """Set up Wallter from a config entry."""
    try:
        unit = async_get_unit(
            hass,
            entry,
            connection_params(entry.data),
            UNIT_ID,
        )
    except HomeAssistantError as err:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="connection_conflict",
        ) from err

    unit.require_timeout(MODBUS_TIMEOUT)
    unit.set_message_spacing(MODBUS_MESSAGE_SPACING)
    unit.require_connect_delay(MODBUS_CONNECT_DELAY)

    device = WallterDevice(unit)
    try:
        await device.async_ensure_setup()
    except WallterProtocolError as err:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="invalid_device",
        ) from err
    except ModbusError as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="modbus_error",
        ) from err

    slow = WallterSlowCoordinator(hass, entry, device)
    await slow.async_config_entry_first_refresh()

    light_fast: WallterLightFastCoordinator | None = None
    water_fast: WallterWaterFastCoordinator | None = None
    if device.identity.profile is WallterProfile.LIGHT:
        light_fast = WallterLightFastCoordinator(hass, entry, device)
        await light_fast.async_config_entry_first_refresh()
        _cleanup_mismatched_channel_entities(hass, entry, device.identity.channel_count)
        platforms = LIGHT_PLATFORMS
    else:
        water_fast = WallterWaterFastCoordinator(hass, entry, device)
        await water_fast.async_config_entry_first_refresh()
        platforms = WATER_PLATFORMS

    entry.runtime_data = WallterRuntimeData(
        device=device,
        slow=slow,
        platforms=platforms,
        light_fast=light_fast,
        water_fast=water_fast,
    )

    await hass.config_entries.async_forward_entry_setups(entry, platforms)


async def async_unload_entry(hass: HomeAssistant, entry: WallterConfigEntry) -> None:
    """Unload a Wallter config entry."""
    await hass.config_entries.async_unload_platforms_or_raise(
        entry, entry.runtime_data.platforms
    )
