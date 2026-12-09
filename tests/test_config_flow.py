"""Tests for the Wallter config and reconfigure flows."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_MAC
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from modbus_connection import ModbusConnectionError, ModbusTcpParams
from modbus_connection.mock import MockModbusUnit
from pytest_homeassistant.common import MockConfigEntry

from custom_components.wallter.config_flow import connection_params
from custom_components.wallter.const import (
    CONF_CHANNEL_TYPES,
    CONF_PROFILE,
    DOMAIN,
    PORT,
    ChannelType,
    channel_key,
)
from custom_components.wallter.protocol import WallterProfile

from .conftest import patch_modbus_unit, seed_light_unit, seed_water_unit


def test_connection_params_normalization() -> None:
    tcp = connection_params({CONF_HOST: " Wallter-Box.Local "})
    assert isinstance(tcp, ModbusTcpParams)
    assert tcp.host == "wallter-box.local"
    assert tcp.port == PORT

    ipv6 = connection_params({CONF_HOST: " FE80::1%eth0 "})
    assert ipv6.host == "fe80::1%eth0"
    assert ipv6.port == PORT


async def test_user_flow_auto_title_and_duplicate_serial_abort(
    hass: HomeAssistant,
    mock_light_unit: MockModbusUnit,
) -> None:
    _, temp_patch = patch_modbus_unit(mock_light_unit)
    with (
        temp_patch,
        patch("custom_components.wallter.async_setup_entry", return_value=None),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "user"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_HOST: " 192.168.1.50 "},
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "channels"

        channel_input = {
            channel_key(ch): ChannelType.LIGHT.value for ch in range(1, 25)
        }
        channel_input["ch05"] = ChannelType.FAN.value
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], channel_input
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["title"] == "Wallter Light #1042"
        assert result["data"] == {
            CONF_HOST: "192.168.1.50",
            CONF_PROFILE: WallterProfile.LIGHT.slug,
        }
        assert result["options"][CONF_CHANNEL_TYPES]["ch05"] == ChannelType.FAN.value
        assert result["result"].unique_id == "light_controller_1042"
        # supports_options must resolve True immediately (before async_setup_entry runs).
        assert result["result"].supports_options is True

        # Same physical serial at a different IP must still abort as already_configured.
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_HOST: "192.168.1.99"},
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "already_configured"


async def test_user_flow_water_and_duplicate_endpoint_abort(
    hass: HomeAssistant,
    mock_modbus_unit: MockModbusUnit,
) -> None:
    seed_water_unit(mock_modbus_unit, box_serial=2007)
    _, temp_patch = patch_modbus_unit(mock_modbus_unit)
    with (
        temp_patch,
        patch("custom_components.wallter.async_setup_entry", return_value=None),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_HOST: "192.168.1.60"},
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["title"] == "Wallter Water #2007"
        assert result["data"] == {
            CONF_HOST: "192.168.1.60",
            CONF_PROFILE: WallterProfile.WATER.slug,
        }
        assert result["result"].unique_id == "water_controller_2007"
        assert result["result"].supports_options is False

        # Same host aborts immediately as already_configured.
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_HOST: "192.168.1.60"},
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "already_configured"


async def test_user_flow_errors(
    hass: HomeAssistant,
    mock_modbus_unit: MockModbusUnit,
) -> None:
    _, temp_patch = patch_modbus_unit(mock_modbus_unit)
    with temp_patch:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        flow_id = result["flow_id"]

        # Blank host
        result = await hass.config_entries.flow.async_configure(
            flow_id,
            {CONF_HOST: "   "},
        )
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {CONF_HOST: "invalid_host"}

        # Non-Wallter magic
        seed_light_unit(mock_modbus_unit)
        mock_modbus_unit.holding[0] = 0x0000
        result = await hass.config_entries.flow.async_configure(
            flow_id,
            {CONF_HOST: "192.168.1.50"},
        )
        assert result["errors"] == {"base": "not_wallter_device"}

        # Unsupported protocol major
        seed_light_unit(mock_modbus_unit)
        mock_modbus_unit.holding[1] = 0x0200
        result = await hass.config_entries.flow.async_configure(
            flow_id,
            {CONF_HOST: "192.168.1.50"},
        )
        assert result["errors"] == {"base": "unsupported_protocol"}
        assert result["description_placeholders"] == {"version": "2.0"}

        # Unsupported profile
        seed_light_unit(mock_modbus_unit)
        mock_modbus_unit.holding[2] = 9
        result = await hass.config_entries.flow.async_configure(
            flow_id,
            {CONF_HOST: "192.168.1.50"},
        )
        assert result["errors"] == {"base": "unsupported_profile"}
        assert result["description_placeholders"] == {"profile_id": "9"}

        # Invalid box_serial (0)
        seed_light_unit(mock_modbus_unit, box_serial=0)
        result = await hass.config_entries.flow.async_configure(
            flow_id,
            {CONF_HOST: "192.168.1.50"},
        )
        assert result["errors"] == {"base": "invalid_device"}

        # Invalid channel count (generic WallterProtocolError)
        seed_light_unit(mock_modbus_unit, channel_count=0)
        result = await hass.config_entries.flow.async_configure(
            flow_id,
            {CONF_HOST: "192.168.1.50"},
        )
        assert result["errors"] == {"base": "invalid_device"}

        # Connection failure
        mock_modbus_unit.fail_requests(ModbusConnectionError("timed out"))
        result = await hass.config_entries.flow.async_configure(
            flow_id,
            {CONF_HOST: "192.168.1.50"},
        )
        assert result["errors"] == {"base": "cannot_connect"}

        # Unexpected exception
        with patch(
            "custom_components.wallter.config_flow.WallterConfigFlow._async_probe",
            side_effect=RuntimeError("boom"),
        ):
            result = await hass.config_entries.flow.async_configure(
                flow_id,
                {CONF_HOST: "192.168.1.50"},
            )
        assert result["errors"] == {"base": "unknown"}


async def test_reconfigure_flow_success_and_mismatch(
    hass: HomeAssistant,
    mock_light_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
) -> None:
    mock_light_config_entry.add_to_hass(hass)
    _, temp_patch = patch_modbus_unit(mock_light_unit)
    with (
        temp_patch,
        patch("custom_components.wallter.async_setup_entry", return_value=None),
    ):
        result = await mock_light_config_entry.start_reconfigure_flow(hass)
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "reconfigure"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_HOST: "192.168.1.77"},
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "reconfigure_successful"
        assert mock_light_config_entry.title == "Wallter Light #1042"
        assert mock_light_config_entry.data == {
            CONF_HOST: "192.168.1.77",
            CONF_PROFILE: WallterProfile.LIGHT.slug,
        }

        # Pointing reconfigure at a different Wallter controller aborts with mismatch.
        seed_water_unit(mock_light_unit, box_serial=9999)
        result = await mock_light_config_entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_HOST: "192.168.1.88"},
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "unique_id_mismatch"


async def test_dhcp_discovery_water_and_ip_update(
    hass: HomeAssistant,
    mock_water_unit: MockModbusUnit,
) -> None:
    _, temp_patch = patch_modbus_unit(mock_water_unit)
    with (
        temp_patch,
        patch("custom_components.wallter.async_setup_entry", return_value=None),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_DHCP},
            data=DhcpServiceInfo(
                ip="192.168.1.51",
                hostname="",
                macaddress="e0dca0000001",
            ),
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "discovery_confirm"
        assert result["description_placeholders"] == {
            "name": "Wallter Water #2007",
            "host": "192.168.1.51",
        }

        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["title"] == "Wallter Water #2007"
        assert result["data"] == {
            CONF_HOST: "192.168.1.51",
            CONF_PROFILE: WallterProfile.WATER.slug,
            CONF_MAC: "e0:dc:a0:00:00:01",
        }
        entry = result["result"]
        assert entry.unique_id == "water_controller_2007"

        # Same IP aborts before probing Modbus (protects single TCP slot).
        with patch(
            "custom_components.wallter.config_flow.WallterConfigFlow._async_probe"
        ) as mock_probe:
            result = await hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": config_entries.SOURCE_DHCP},
                data=DhcpServiceInfo(
                    ip="192.168.1.51",
                    hostname="",
                    macaddress="e0dca0000001",
                ),
            )
            assert result["type"] is FlowResultType.ABORT
            assert result["reason"] == "already_configured"
            mock_probe.assert_not_called()

        # New IP for the same Wallter serial updates the existing entry's host.
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_DHCP},
            data=DhcpServiceInfo(
                ip="192.168.1.91",
                hostname="",
                macaddress="e0dca0000001",
            ),
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "already_configured"
        assert entry.data[CONF_HOST] == "192.168.1.91"
        assert entry.data[CONF_MAC] == "e0:dc:a0:00:00:01"


async def test_dhcp_discovery_light_leads_to_channels_step(
    hass: HomeAssistant,
    mock_light_unit: MockModbusUnit,
) -> None:
    _, temp_patch = patch_modbus_unit(mock_light_unit)
    with (
        temp_patch,
        patch("custom_components.wallter.async_setup_entry", return_value=None),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_DHCP},
            data=DhcpServiceInfo(
                ip="192.168.1.50",
                hostname="",
                macaddress="e0dca0000002",
            ),
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "discovery_confirm"

        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "channels"

        channel_input = {
            channel_key(ch): ChannelType.LIGHT.value for ch in range(1, 25)
        }
        channel_input["ch02"] = ChannelType.OUTLET.value
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], channel_input
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["title"] == "Wallter Light #1042"
        assert result["data"] == {
            CONF_HOST: "192.168.1.50",
            CONF_PROFILE: WallterProfile.LIGHT.slug,
            CONF_MAC: "e0:dc:a0:00:00:02",
        }
        assert result["options"][CONF_CHANNEL_TYPES]["ch02"] == ChannelType.OUTLET.value
        assert result["result"].unique_id == "light_controller_1042"
        assert result["result"].supports_options is True


async def test_dhcp_discovery_aborts_on_non_wallter_or_probe_errors(
    hass: HomeAssistant,
    mock_modbus_unit: MockModbusUnit,
) -> None:
    _, temp_patch = patch_modbus_unit(mock_modbus_unit)
    discovery = DhcpServiceInfo(
        ip="192.168.1.70",
        hostname="",
        macaddress="e0dca0000003",
    )
    with temp_patch:
        # Non-Wallter Siemens LOGO! (e.g., 24Q slave or unrelated PLC)
        seed_light_unit(mock_modbus_unit)
        mock_modbus_unit.holding[0] = 0x0000
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=discovery
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "not_wallter_device"

        # Unsupported protocol
        seed_light_unit(mock_modbus_unit)
        mock_modbus_unit.holding[1] = 0x0200
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=discovery
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "unsupported_protocol"

        # Connection refused / Modbus TCP disabled
        mock_modbus_unit.fail_requests(ModbusConnectionError("refused"))
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=discovery
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "cannot_connect"


async def test_dhcp_backfills_mac_for_manual_entry_without_probing(
    hass: HomeAssistant,
    mock_water_unit: MockModbusUnit,
    mock_water_config_entry: MockConfigEntry,
) -> None:
    mock_water_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_water_unit)
    with unit_patch:
        assert await hass.config_entries.async_setup(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()

    with patch(
        "custom_components.wallter.config_flow.WallterConfigFlow._async_probe"
    ) as mock_probe:
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_DHCP},
            data=DhcpServiceInfo(
                ip="192.168.1.51",
                hostname="",
                macaddress="e0dca0000001",
            ),
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "already_configured"
        mock_probe.assert_not_called()

    assert mock_water_config_entry.data[CONF_MAC] == "e0:dc:a0:00:00:01"
    dev_reg = dr.async_get(hass)
    device = dev_reg.async_get_device_by_connection(
        (dr.CONNECTION_NETWORK_MAC, "e0:dc:a0:00:00:01"),
        mock_water_config_entry.entry_id,
    )
    assert device is not None


async def test_reconfigure_preserves_mac_and_title(
    hass: HomeAssistant,
    mock_light_unit: MockModbusUnit,
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Hallway Box",
        unique_id="light_controller_1042",
        data={
            CONF_HOST: "192.168.1.50",
            CONF_PROFILE: WallterProfile.LIGHT.slug,
            CONF_MAC: "e0:dc:a0:00:00:01",
        },
    )
    entry.add_to_hass(hass)
    _, temp_patch = patch_modbus_unit(mock_light_unit)
    with (
        temp_patch,
        patch("custom_components.wallter.async_setup_entry", return_value=None),
    ):
        result = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_HOST: "192.168.1.80"},
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "reconfigure_successful"
        assert entry.title == "Hallway Box"
        assert entry.data[CONF_HOST] == "192.168.1.80"
        assert entry.data[CONF_MAC] == "e0:dc:a0:00:00:01"


async def test_reconfigure_allows_same_host_and_blocks_other_entry_host(
    hass: HomeAssistant,
    mock_light_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
    mock_water_config_entry: MockConfigEntry,
) -> None:
    mock_light_config_entry.add_to_hass(hass)
    mock_water_config_entry.add_to_hass(hass)
    _, temp_patch = patch_modbus_unit(mock_light_unit)
    with (
        temp_patch,
        patch("custom_components.wallter.async_setup_entry", return_value=None),
    ):
        # Submitting the entry's current host succeeds instead of aborting as duplicate.
        result = await mock_light_config_entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_HOST: mock_light_config_entry.data[CONF_HOST]},
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "reconfigure_successful"

        # Submitting another configured entry's host still aborts as already_configured.
        result = await mock_light_config_entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_HOST: mock_water_config_entry.data[CONF_HOST]},
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "already_configured"
