"""Config and options flows for the Wallter integration."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.components.modbus import async_get_temporary_unit
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_MAC
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from modbus_connection import ModbusError, ModbusTcpParams
import voluptuous as vol

from .const import (
    CONF_CHANNEL_TYPES,
    CONF_PROFILE,
    DOMAIN,
    LOGGER,
    MODBUS_TIMEOUT,
    PORT,
    UNIT_ID,
    ChannelType,
    channel_key,
    channel_type_for,
)
from .device import WallterDevice
from .protocol import (
    DeviceIdentity,
    InvalidMagicError,
    UnsupportedProfileError,
    UnsupportedProtocolError,
    WallterProfile,
    WallterProtocolError,
)


def _extract_channel_types(
    user_input: Mapping[str, Any], channel_count: int
) -> dict[str, str]:
    """Extract normalized ``{chXX: type}`` mapping from submitted channel form input."""
    return {
        channel_key(ch): str(user_input[channel_key(ch)])
        for ch in range(1, channel_count + 1)
    }


def _channel_type_selector() -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[ct.value for ct in ChannelType],
            mode=SelectSelectorMode.DROPDOWN,
            translation_key="channel_type",
        )
    )


def _build_channel_types_schema(
    channel_count: int, options: Mapping[str, Any]
) -> vol.Schema:
    """Build a schema with one channel-type dropdown per active relay channel."""
    selector = _channel_type_selector()
    return vol.Schema(
        {
            vol.Required(
                channel_key(ch),
                default=channel_type_for(options, ch).value,
            ): selector
            for ch in range(1, channel_count + 1)
        }
    )


STEP_SCHEMA = vol.Schema({vol.Required(CONF_HOST): TextSelector()})


def _normalize_host(host: str) -> str:
    """Strip whitespace and fold host to lower case without altering IPv6 scope."""
    address, separator, scope = host.strip().partition("%")
    return address.lower() + separator + scope


def connection_params(data: Mapping[str, Any]) -> ModbusTcpParams:
    """Build ``modbus-connection`` TCP transport parameters from config entry data."""
    return ModbusTcpParams(
        host=_normalize_host(str(data[CONF_HOST])),
        port=PORT,
    )


def _validate_host(
    user_input: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, str]]:
    """Validate host input and return ``(normalized_data, errors)``."""
    errors: dict[str, str] = {}
    host = _normalize_host(str(user_input.get(CONF_HOST, "")))
    if not host:
        errors[CONF_HOST] = "invalid_host"
    return {CONF_HOST: host}, errors


def _suggested_values(
    user_input: Mapping[str, Any] | None,
    reconfigure_entry: ConfigEntry[Any] | None,
) -> dict[str, Any] | None:
    """Build suggested form values for initial setup or reconfigure."""
    if user_input is not None:
        return dict(user_input)
    if reconfigure_entry is not None:
        return {CONF_HOST: reconfigure_entry.data[CONF_HOST]}
    return None


class WallterConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the Wallter configuration and reconfiguration flows."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize pending setup state shared across multi-step flows."""
        self._pending_data: dict[str, Any] = {}
        self._pending_identity: DeviceIdentity | None = None

    @classmethod
    @callback
    def async_supports_options_flow(cls, config_entry: ConfigEntry[Any]) -> bool:
        """Expose per-channel entity type options only on ``light_controller`` entries."""
        return config_entry.data.get(CONF_PROFILE) == WallterProfile.LIGHT.slug

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry[Any]) -> WallterOptionsFlow:
        """Return the options flow handler for configuring relay channel types."""
        del config_entry
        return WallterOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure a Wallter controller over Modbus TCP."""
        return await self._async_step_connection(user_input)

    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> ConfigFlowResult:
        """Handle discovery of a Wallter controller via DHCP or ARP."""
        host = _normalize_host(discovery_info.ip)
        mac = dr.format_mac(discovery_info.macaddress)
        data: dict[str, Any] = {CONF_HOST: host}

        # Avoid opening a competing TCP probe on port 502 if already configured,
        # while backfilling CONF_MAC on manually-added entries for IP tracking.
        for entry in self._async_current_entries():
            if entry.data.get(CONF_HOST) != host:
                continue
            if not entry.data.get(CONF_MAC):
                self.hass.config_entries.async_update_entry(
                    entry, data={**entry.data, CONF_MAC: mac}
                )
                dev_reg = dr.async_get(self.hass)
                if (
                    device := dev_reg.async_get_device_by_identifier(
                        (DOMAIN, entry.entry_id), entry.entry_id
                    )
                ) is not None:
                    dev_reg.async_update_device(
                        device.id,
                        new_connections=device.connections
                        | {(dr.CONNECTION_NETWORK_MAC, mac)},
                    )
            return self.async_abort(reason="already_configured")

        errors: dict[str, str] = {}
        identity = await self._async_try_probe(data, errors)
        if identity is None:
            return self.async_abort(reason=errors.get("base", "unknown"))

        await self.async_set_unique_id(identity.unique_id)
        self._abort_if_unique_id_configured(updates={CONF_HOST: host, CONF_MAC: mac})

        self._pending_identity = identity
        self._pending_data = {
            **data,
            CONF_PROFILE: identity.profile.slug,
            CONF_MAC: mac,
        }
        self.context["title_placeholders"] = {
            "name": identity.default_name,
            "host": host,
        }
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm setting up a discovered Wallter controller."""
        identity = self._pending_identity
        if identity is None:
            return self.async_abort(reason="unknown")

        if user_input is not None:
            if identity.profile is WallterProfile.LIGHT:
                return await self.async_step_channels()
            return self.async_create_entry(
                title=identity.default_name,
                data=self._pending_data,
            )

        self._set_confirm_only()
        return self.async_show_form(
            step_id="discovery_confirm",
            description_placeholders={
                "name": identity.default_name,
                "host": str(self._pending_data[CONF_HOST]),
            },
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Reconfigure an existing Wallter controller."""
        return await self._async_step_connection(user_input)

    async def async_step_channels(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user choose native entity types for each light_controller channel."""
        identity = self._pending_identity
        if identity is None:
            return self.async_abort(reason="unknown")

        if user_input is not None:
            return self.async_create_entry(
                title=identity.default_name,
                data=self._pending_data,
                options={
                    CONF_CHANNEL_TYPES: _extract_channel_types(
                        user_input, identity.channel_count
                    )
                },
            )

        return self.async_show_form(
            step_id="channels",
            data_schema=_build_channel_types_schema(identity.channel_count, {}),
        )

    async def _async_step_connection(
        self, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        """Validate connection details by probing the Wallter identity header."""
        is_reconfigure = self.source == SOURCE_RECONFIGURE
        reconfigure_entry = self._get_reconfigure_entry() if is_reconfigure else None
        errors: dict[str, str] = {}
        description_placeholders: dict[str, str] = {}

        if user_input is not None:
            data, errors = _validate_host(user_input)
            if not errors:
                if (
                    reconfigure_entry is None
                    or reconfigure_entry.data.get(CONF_HOST) != data[CONF_HOST]
                ):
                    self._async_abort_entries_match(data)
                identity = await self._async_try_probe(
                    data, errors, description_placeholders
                )
                if identity is not None:
                    await self._async_check_unique_id(identity, reconfigure_entry)
                    entry_data = {**data, CONF_PROFILE: identity.profile.slug}
                    if reconfigure_entry is not None:
                        if mac := reconfigure_entry.data.get(CONF_MAC):
                            entry_data[CONF_MAC] = mac
                        return self.async_update_reload_and_abort(
                            reconfigure_entry,
                            data=entry_data,
                        )
                    if identity.profile is WallterProfile.LIGHT:
                        self._pending_identity = identity
                        self._pending_data = entry_data
                        return await self.async_step_channels()
                    return self.async_create_entry(
                        title=identity.default_name, data=entry_data
                    )

        return self.async_show_form(
            step_id="reconfigure" if is_reconfigure else "user",
            data_schema=self.add_suggested_values_to_schema(
                STEP_SCHEMA,
                _suggested_values(user_input, reconfigure_entry),
            ),
            errors=errors,
            description_placeholders=description_placeholders,
        )

    async def _async_try_probe(
        self,
        data: Mapping[str, Any],
        errors: dict[str, str],
        description_placeholders: dict[str, str] | None = None,
    ) -> DeviceIdentity | None:
        """Probe the controller and populate form errors on failure."""
        try:
            return await self._async_probe(data)
        except InvalidMagicError:
            errors["base"] = "not_wallter_device"
        except UnsupportedProtocolError as err:
            errors["base"] = "unsupported_protocol"
            if description_placeholders is not None:
                description_placeholders["version"] = f"{err.major}.{err.minor}"
        except UnsupportedProfileError as err:
            errors["base"] = "unsupported_profile"
            if description_placeholders is not None:
                description_placeholders["profile_id"] = str(err.profile_id)
        except WallterProtocolError:
            errors["base"] = "invalid_device"
        except ModbusError, HomeAssistantError:
            errors["base"] = "cannot_connect"
        except Exception:  # noqa: BLE001
            LOGGER.exception("Unexpected error probing Wallter controller")
            errors["base"] = "unknown"
        return None

    async def _async_check_unique_id(
        self,
        identity: DeviceIdentity,
        reconfigure_entry: ConfigEntry[Any] | None,
    ) -> None:
        """Enforce unique_id deduplication or reconfigure match."""
        await self.async_set_unique_id(identity.unique_id)
        if reconfigure_entry is not None:
            self._abort_if_unique_id_mismatch()
        else:
            self._abort_if_unique_id_configured()

    async def _async_probe(self, data: Mapping[str, Any]) -> DeviceIdentity:
        """Connect over a temporary shared unit and validate Wallter identity."""
        async with async_get_temporary_unit(
            self.hass,
            connection_params(data),
            UNIT_ID,
        ) as unit:
            unit.require_timeout(MODBUS_TIMEOUT)
            device = WallterDevice(unit)
            await device.async_ensure_setup()
            return device.identity


class WallterOptionsFlow(OptionsFlowWithReload):
    """Configure per-channel entity types (light / switch / outlet / fan)."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user choose the native HA entity domain for each relay channel."""
        runtime_data = getattr(self.config_entry, "runtime_data", None)
        if runtime_data is None:
            return self.async_abort(reason="not_loaded")

        identity = runtime_data.device.identity
        if identity.profile is not WallterProfile.LIGHT:
            return self.async_abort(reason="no_options")

        channel_count = identity.channel_count
        if user_input is not None:
            return self.async_create_entry(
                data={
                    **self.config_entry.options,
                    CONF_CHANNEL_TYPES: _extract_channel_types(
                        user_input, channel_count
                    ),
                }
            )

        return self.async_show_form(
            step_id="init",
            data_schema=_build_channel_types_schema(
                channel_count, self.config_entry.options
            ),
        )
