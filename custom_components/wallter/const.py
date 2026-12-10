"""Constants for the Wallter integration."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from enum import StrEnum
import logging
from typing import Any

from homeassistant.const import Platform

DOMAIN = "wallter"
MANUFACTURER = "Wallter"
LOGGER = logging.getLogger(__package__)

CONF_CHANNEL_TYPES = "channel_types"
CONF_PROFILE = "profile"

PORT = 502
UNIT_ID = 1

LIGHT_FAST_SCAN_INTERVAL = timedelta(milliseconds=200)
LIGHT_FAST_MIN_QUIET_SECONDS = 0.05
WATER_FAST_SCAN_INTERVAL = timedelta(seconds=1)
SLOW_SCAN_INTERVAL = timedelta(seconds=30)

MODBUS_TIMEOUT = 3.0
MODBUS_MESSAGE_SPACING = 0.02
MODBUS_CONNECT_DELAY = 0.05

RECONNECT_BACKOFF_BASE = 1.0
RECONNECT_BACKOFF_MAX = 10.0


class ChannelType(StrEnum):
    """Selectable Home Assistant entity type for a ``light_controller`` relay channel."""

    LIGHT = "light"
    SWITCH = "switch"
    OUTLET = "outlet"
    FAN = "fan"


DEFAULT_CHANNEL_TYPE = ChannelType.LIGHT


def channel_key(channel: int) -> str:
    """Return canonical channel key ``ch01``..``ch24``."""
    return f"ch{channel:02d}"


def channel_type_for(options: Mapping[str, Any], channel: int) -> ChannelType:
    """Return configured ``ChannelType`` for ``channel``, defaulting to ``light``."""
    raw = options.get(CONF_CHANNEL_TYPES, {}).get(channel_key(channel))
    if raw is None:
        return DEFAULT_CHANNEL_TYPE
    try:
        return ChannelType(raw)
    except ValueError:
        return DEFAULT_CHANNEL_TYPE


def channel_platform(channel_type: ChannelType) -> Platform:
    """Map a ``ChannelType`` to its owning Home Assistant platform."""
    if channel_type is ChannelType.LIGHT:
        return Platform.LIGHT
    if channel_type is ChannelType.FAN:
        return Platform.FAN
    return Platform.SWITCH
