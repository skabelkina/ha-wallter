"""Tests for controllable Wallter entities (light, fan, switch, valve, button, select, datetime, number)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.components.datetime import (
    ATTR_DATETIME,
    DOMAIN as DATETIME_DOMAIN,
    SERVICE_SET_VALUE as DATETIME_SET_VALUE,
)
from homeassistant.components.fan import DOMAIN as FAN_DOMAIN
from homeassistant.components.light import DOMAIN as LIGHT_DOMAIN
from homeassistant.components.number import (
    ATTR_VALUE,
    DOMAIN as NUMBER_DOMAIN,
    SERVICE_SET_VALUE as NUMBER_SET_VALUE,
)
from homeassistant.components.select import (
    ATTR_OPTION,
    DOMAIN as SELECT_DOMAIN,
    SERVICE_SELECT_OPTION,
)
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN, SwitchDeviceClass
from homeassistant.components.valve import (
    DOMAIN as VALVE_DOMAIN,
    SERVICE_CLOSE_VALVE,
    SERVICE_OPEN_VALVE,
    ValveState,
)
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import Event, HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from modbus_connection import ModbusConnectionError, ModbusTimeoutError
from modbus_connection.mock import MockModbusUnit
from modbus_connection.model import UpdateReport
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.wallter.config_flow import WallterConfigFlow
from custom_components.wallter.const import ChannelType, channel_key
from custom_components.wallter.protocol import WaterSystemStatus

from .conftest import patch_modbus_unit, seed_light_unit, seed_water_unit, u32_words


async def test_light_default_channels_and_long_press_number(
    hass: HomeAssistant,
    mock_modbus_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
) -> None:
    """Verify light_controller defaults to native light entities (HR 24..25 / FC16 HR 100..147)."""
    seed_light_unit(
        mock_modbus_unit,
        output_mask=(1 << 0) | (1 << 23),  # CH1 and CH24 ON
        long_press_duration_ms=500,
    )
    mock_light_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_modbus_unit)

    with unit_patch:
        assert await hass.config_entries.async_setup(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()

        assert WallterConfigFlow.async_supports_options_flow(mock_light_config_entry)
        assert hass.states.get("light.wallter_light_1042_channel_1").state == STATE_ON
        assert hass.states.get("light.wallter_light_1042_channel_2").state == STATE_OFF
        assert hass.states.get("light.wallter_light_1042_channel_24").state == STATE_ON
        assert hass.states.get("switch.wallter_light_1042_channel_1") is None
        assert (
            hass.states.get("number.wallter_light_1042_long_press_duration").state
            == "0.5"
        )

        # Turn ON channel 2 -> writes FC16 int32(1) to HR 102..103
        await hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: "light.wallter_light_1042_channel_2"},
            blocking=True,
        )
        assert mock_modbus_unit.holding[102] == 0
        assert mock_modbus_unit.holding[103] == 1

        # Turn OFF channel 24 -> writes FC16 int32(0) to HR 146..147
        await hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: "light.wallter_light_1042_channel_24"},
            blocking=True,
        )
        assert mock_modbus_unit.holding[146] == 0
        assert mock_modbus_unit.holding[147] == 0

        # Update cfg_long_press_duration (1.2 s -> FC06 HR 200 = 1200 ms)
        await hass.services.async_call(
            NUMBER_DOMAIN,
            NUMBER_SET_VALUE,
            {
                ATTR_ENTITY_ID: "number.wallter_light_1042_long_press_duration",
                ATTR_VALUE: 1.2,
            },
            blocking=True,
        )
        assert mock_modbus_unit.holding[200] == 1200
        assert (
            hass.states.get("number.wallter_light_1042_long_press_duration").state
            == "1.2"
        )

        # Modbus write failure translates into HomeAssistantError
        mock_modbus_unit.fail_requests(ModbusConnectionError("write boom"))
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(
                LIGHT_DOMAIN,
                SERVICE_TURN_ON,
                {ATTR_ENTITY_ID: "light.wallter_light_1042_channel_1"},
                blocking=True,
            )
        mock_modbus_unit.fail_requests(None)

        # Modbus write timeout recycles the wedged socket before raising HomeAssistantError
        mock_modbus_unit.fail_requests(ModbusTimeoutError("write timeout"))
        with (
            patch.object(
                mock_modbus_unit, "disconnect", wraps=mock_modbus_unit.disconnect
            ) as disconnect_spy,
            pytest.raises(HomeAssistantError),
        ):
            await hass.services.async_call(
                LIGHT_DOMAIN,
                SERVICE_TURN_ON,
                {ATTR_ENTITY_ID: "light.wallter_light_1042_channel_1"},
                blocking=True,
            )
        disconnect_spy.assert_awaited_once()
        mock_modbus_unit.fail_requests(None)

        assert await hass.config_entries.async_unload(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()


async def test_light_options_flow_switches_channel_types_without_duplicates(
    hass: HomeAssistant,
    mock_modbus_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
) -> None:
    """Changing channel types via OptionsFlow creates native entities and removes old ones."""
    seed_light_unit(mock_modbus_unit, output_mask=(1 << 1) | (1 << 2))
    mock_light_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_modbus_unit)

    with unit_patch:
        assert await hass.config_entries.async_setup(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()

        assert hass.states.get("light.wallter_light_1042_channel_2") is not None
        assert hass.states.get("light.wallter_light_1042_channel_3") is not None
        assert hass.states.get("light.wallter_light_1042_channel_4") is not None

        # Open options flow and reclassify CH2->fan, CH3->outlet, CH4->switch
        result = await hass.config_entries.options.async_init(
            mock_light_config_entry.entry_id
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "init"

        form_data = {channel_key(ch): ChannelType.LIGHT.value for ch in range(1, 25)}
        form_data["ch02"] = ChannelType.FAN.value
        form_data["ch03"] = ChannelType.OUTLET.value
        form_data["ch04"] = ChannelType.SWITCH.value

        result = await hass.config_entries.options.async_configure(
            result["flow_id"], form_data
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

        ent_reg = er.async_get(hass)
        # Old light entities for ch02..ch04 were cleaned up — zero duplicates!
        assert ent_reg.async_get("light.wallter_light_1042_channel_2") is None
        assert ent_reg.async_get("light.wallter_light_1042_channel_3") is None
        assert ent_reg.async_get("light.wallter_light_1042_channel_4") is None

        # New native entities exist with live states and correct device classes
        fan = hass.states.get("fan.wallter_light_1042_channel_2")
        outlet = hass.states.get("switch.wallter_light_1042_channel_3")
        switch = hass.states.get("switch.wallter_light_1042_channel_4")
        assert fan is not None
        assert fan.state == STATE_ON
        assert outlet is not None
        assert outlet.state == STATE_ON
        assert outlet.attributes[ATTR_DEVICE_CLASS] == SwitchDeviceClass.OUTLET
        assert switch is not None
        assert switch.state == STATE_OFF
        assert switch.attributes[ATTR_DEVICE_CLASS] == SwitchDeviceClass.SWITCH

        # Native fan & switch writes hit the same FC16 HR 100..147 actuator registers
        await hass.services.async_call(
            FAN_DOMAIN,
            SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: "fan.wallter_light_1042_channel_2"},
            blocking=True,
        )
        assert (mock_modbus_unit.holding[102], mock_modbus_unit.holding[103]) == (0, 0)

        await hass.services.async_call(
            FAN_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: "fan.wallter_light_1042_channel_2"},
            blocking=True,
        )
        assert (mock_modbus_unit.holding[102], mock_modbus_unit.holding[103]) == (0, 1)

        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: "switch.wallter_light_1042_channel_4"},
            blocking=True,
        )
        assert (mock_modbus_unit.holding[106], mock_modbus_unit.holding[107]) == (0, 1)

        assert await hass.config_entries.async_unload(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()


async def test_water_valves_override_and_buttons(
    hass: HomeAssistant,
    mock_modbus_unit: MockModbusUnit,
    mock_water_config_entry: MockConfigEntry,
) -> None:
    """Verify water valves (inverted 1=Closed), override switch, and ack/exercise buttons."""
    seed_water_unit(
        mock_modbus_unit,
        active_valves_mask=0b0101,  # valves 1 and 3 installed
        valve_states=0b0001,  # valve 1 closed, valve 3 open
        system_status=int(WaterSystemStatus.OVERRIDE_MODE),
        exercise_interval_hr=336,
        hours_since_exercise=20,
    )
    mock_water_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_modbus_unit)

    with unit_patch:
        assert await hass.config_entries.async_setup(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()

        assert not WallterConfigFlow.async_supports_options_flow(
            mock_water_config_entry
        )

        ent_reg = er.async_get(hass)
        valve_ids = {
            e.entity_id
            for e in er.async_entries_for_config_entry(
                ent_reg, mock_water_config_entry.entry_id
            )
            if e.domain == VALVE_DOMAIN
        }
        assert valve_ids == {
            "valve.wallter_water_2007_valve_1",
            "valve.wallter_water_2007_valve_3",
        }
        assert (
            hass.states.get("valve.wallter_water_2007_valve_1").state
            == ValveState.CLOSED
        )
        assert (
            hass.states.get("valve.wallter_water_2007_valve_3").state == ValveState.OPEN
        )
        assert (
            hass.states.get("switch.wallter_water_2007_disable_protection").state
            == STATE_ON
        )

        # Open valve 1 -> FC16 [0, 0] to HR 100..101
        await hass.services.async_call(
            VALVE_DOMAIN,
            SERVICE_OPEN_VALVE,
            {ATTR_ENTITY_ID: "valve.wallter_water_2007_valve_1"},
            blocking=True,
        )
        assert (mock_modbus_unit.holding[100], mock_modbus_unit.holding[101]) == (0, 0)

        # Close valve 3 -> FC16 [0, 1] to HR 104..105
        await hass.services.async_call(
            VALVE_DOMAIN,
            SERVICE_CLOSE_VALVE,
            {ATTR_ENTITY_ID: "valve.wallter_water_2007_valve_3"},
            blocking=True,
        )
        assert (mock_modbus_unit.holding[104], mock_modbus_unit.holding[105]) == (0, 1)

        # Turn off override mode -> FC16 [0, 0] to HR 134..135
        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: "switch.wallter_water_2007_disable_protection"},
            blocking=True,
        )
        assert (mock_modbus_unit.holding[134], mock_modbus_unit.holding[135]) == (0, 0)

        # Turn on override mode -> FC16 [0, 1] to HR 134..135
        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: "switch.wallter_water_2007_disable_protection"},
            blocking=True,
        )
        assert (mock_modbus_unit.holding[134], mock_modbus_unit.holding[135]) == (0, 1)

        # Leak alarm ack button -> FC16 [0, 1] to HR 132..133
        await hass.services.async_call(
            BUTTON_DOMAIN,
            SERVICE_PRESS,
            {ATTR_ENTITY_ID: "button.wallter_water_2007_reset_alarm"},
            blocking=True,
        )
        assert (mock_modbus_unit.holding[132], mock_modbus_unit.holding[133]) == (0, 1)

        # Exercise valves now -> writes cfg_exercise_interval_hr (336) to HR 86..87
        await hass.services.async_call(
            BUTTON_DOMAIN,
            SERVICE_PRESS,
            {ATTR_ENTITY_ID: "button.wallter_water_2007_exercise_valves"},
            blocking=True,
        )
        assert (mock_modbus_unit.holding[86], mock_modbus_unit.holding[87]) == (0, 336)

        # Disable exercise interval (0) -> pressing exercise_valves raises ServiceValidationError
        mock_modbus_unit.holding[202] = 0
        await mock_water_config_entry.runtime_data.slow.async_refresh()
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                BUTTON_DOMAIN,
                SERVICE_PRESS,
                {ATTR_ENTITY_ID: "button.wallter_water_2007_exercise_valves"},
                blocking=True,
            )

        assert await hass.config_entries.async_unload(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()


@pytest.mark.freeze_time("2026-12-08T15:35:00+00:00", tick=True)
async def test_water_exercise_select_and_datetime(
    hass: HomeAssistant,
    mock_modbus_unit: MockModbusUnit,
    mock_water_config_entry: MockConfigEntry,
) -> None:
    """Verify off/weekly/biweekly select and stateless next_valve_exercise datetime."""
    seed_water_unit(
        mock_modbus_unit,
        exercise_interval_hr=336,
        hours_since_exercise=36,  # 300 hours remaining
    )
    mock_water_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_modbus_unit)

    with unit_patch:
        assert await hass.config_entries.async_setup(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()

        assert (
            hass.states.get("select.wallter_water_2007_valve_exercise").state
            == "biweekly"
        )
        # 2026-12-08T15:00:00Z + 300h = 2026-12-21T03:00:00Z
        expected_next = datetime(2026, 12, 8, 15, 0, tzinfo=UTC) + timedelta(hours=300)
        assert hass.states.get(
            "datetime.wallter_water_2007_next_exercise"
        ).state == expected_next.isoformat(timespec="seconds")

        # Change cadence to weekly (168 h)
        await hass.services.async_call(
            SELECT_DOMAIN,
            SERVICE_SELECT_OPTION,
            {
                ATTR_ENTITY_ID: "select.wallter_water_2007_valve_exercise",
                ATTR_OPTION: "weekly",
            },
            blocking=True,
        )
        assert mock_modbus_unit.holding[202] == 168
        assert (
            hass.states.get("select.wallter_water_2007_valve_exercise").state
            == "weekly"
        )

        # Schedule next exercise 10 hours from now (2026-12-09T01:35:00Z -> delta=10h -> hours_since=158)
        target = datetime(2026, 12, 9, 1, 35, tzinfo=UTC)
        await hass.services.async_call(
            DATETIME_DOMAIN,
            DATETIME_SET_VALUE,
            {
                ATTR_ENTITY_ID: "datetime.wallter_water_2007_next_exercise",
                ATTR_DATETIME: target,
            },
            blocking=True,
        )
        assert (mock_modbus_unit.holding[86], mock_modbus_unit.holding[87]) == (0, 158)

        # Out-of-range past or > interval timestamps raise ServiceValidationError
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DATETIME_DOMAIN,
                DATETIME_SET_VALUE,
                {
                    ATTR_ENTITY_ID: "datetime.wallter_water_2007_next_exercise",
                    ATTR_DATETIME: datetime(2026, 12, 8, 15, 0, tzinfo=UTC),
                },
                blocking=True,
            )
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DATETIME_DOMAIN,
                DATETIME_SET_VALUE,
                {
                    ATTR_ENTITY_ID: "datetime.wallter_water_2007_next_exercise",
                    ATTR_DATETIME: datetime(2026, 12, 20, 0, 0, tzinfo=UTC),
                },
                blocking=True,
            )

        # Turn exercise off -> datetime becomes unknown and rejects writes
        await hass.services.async_call(
            SELECT_DOMAIN,
            SERVICE_SELECT_OPTION,
            {
                ATTR_ENTITY_ID: "select.wallter_water_2007_valve_exercise",
                ATTR_OPTION: "off",
            },
            blocking=True,
        )
        assert mock_modbus_unit.holding[202] == 0
        assert (
            hass.states.get("datetime.wallter_water_2007_next_exercise").state
            == STATE_UNKNOWN
        )
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DATETIME_DOMAIN,
                DATETIME_SET_VALUE,
                {
                    ATTR_ENTITY_ID: "datetime.wallter_water_2007_next_exercise",
                    ATTR_DATETIME: target,
                },
                blocking=True,
            )

        # Non-standard external HR 202 value renders as unknown
        mock_modbus_unit.holding[202] = 72
        await mock_water_config_entry.runtime_data.slow.async_refresh()
        await hass.async_block_till_done()
        assert (
            hass.states.get("select.wallter_water_2007_valve_exercise").state
            == STATE_UNKNOWN
        )

        assert await hass.config_entries.async_unload(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()


async def test_water_config_numbers_and_threshold_gap_validation(
    hass: HomeAssistant,
    mock_modbus_unit: MockModbusUnit,
    mock_water_config_entry: MockConfigEntry,
) -> None:
    """Verify water config numbers write via FC06 and reject discontinuous threshold gap."""
    seed_water_unit(mock_modbus_unit, active_sensors_mask=0b0001)  # sensor 1 only
    mock_water_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_modbus_unit)

    with unit_patch:
        assert await hass.config_entries.async_setup(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()

        assert hass.states.get("number.wallter_water_2007_leak_delay").state == "5.0"
        assert (
            hass.states.get(
                "number.wallter_water_2007_protection_disable_duration"
            ).state
            == "1.0"
        )
        # Per-sensor thresholds are disabled by default; verify registry then enable.
        ent_reg = er.async_get(hass)
        for eid in (
            "number.wallter_water_2007_sensor_1_leak_threshold",
            "number.wallter_water_2007_sensor_1_disconnect_threshold",
        ):
            reg_entry = ent_reg.async_get(eid)
            assert reg_entry is not None
            assert reg_entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
            ent_reg.async_update_entity(eid, disabled_by=None)

        # Sensor 2 not installed -> no threshold numbers registered at all
        assert (
            ent_reg.async_get("number.wallter_water_2007_sensor_2_leak_threshold")
            is None
        )

        await hass.config_entries.async_reload(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()

        assert (
            hass.states.get("number.wallter_water_2007_sensor_1_leak_threshold").state
            == "9.05"
        )
        assert (
            hass.states.get(
                "number.wallter_water_2007_sensor_1_disconnect_threshold"
            ).state
            == "7.0"
        )

        # Write leak delay (2.5 s -> 2500 ms) & protection disable duration (0.5 h -> 1800 s)
        await hass.services.async_call(
            NUMBER_DOMAIN,
            NUMBER_SET_VALUE,
            {
                ATTR_ENTITY_ID: "number.wallter_water_2007_leak_delay",
                ATTR_VALUE: 2.5,
            },
            blocking=True,
        )
        assert mock_modbus_unit.holding[200] == 2500

        await hass.services.async_call(
            NUMBER_DOMAIN,
            NUMBER_SET_VALUE,
            {
                ATTR_ENTITY_ID: "number.wallter_water_2007_protection_disable_duration",
                ATTR_VALUE: 0.5,
            },
            blocking=True,
        )
        assert mock_modbus_unit.holding[201] == 1800

        # Valid 0.0 V (disable) and active band writes
        await hass.services.async_call(
            NUMBER_DOMAIN,
            NUMBER_SET_VALUE,
            {
                ATTR_ENTITY_ID: "number.wallter_water_2007_sensor_1_leak_threshold",
                ATTR_VALUE: 0.0,
            },
            blocking=True,
        )
        assert mock_modbus_unit.holding[208] == 0

        await hass.services.async_call(
            NUMBER_DOMAIN,
            NUMBER_SET_VALUE,
            {
                ATTR_ENTITY_ID: "number.wallter_water_2007_sensor_1_leak_threshold",
                ATTR_VALUE: 9.25,
            },
            blocking=True,
        )
        assert mock_modbus_unit.holding[208] == 925

        # Gap value (2.50 V) raises ServiceValidationError without modifying register
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                NUMBER_DOMAIN,
                NUMBER_SET_VALUE,
                {
                    ATTR_ENTITY_ID: "number.wallter_water_2007_sensor_1_leak_threshold",
                    ATTR_VALUE: 2.5,
                },
                blocking=True,
            )
        assert mock_modbus_unit.holding[208] == 925

        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                NUMBER_DOMAIN,
                NUMBER_SET_VALUE,
                {
                    ATTR_ENTITY_ID: "number.wallter_water_2007_sensor_1_disconnect_threshold",
                    ATTR_VALUE: 0.5,
                },
                blocking=True,
            )
        assert mock_modbus_unit.holding[216] == 700

        assert await hass.config_entries.async_unload(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()


async def test_water_multi_component_availability(
    hass: HomeAssistant,
    mock_water_unit: MockModbusUnit,
    mock_water_config_entry: MockConfigEntry,
) -> None:
    """Entities backed by diagnostics + water_settings go unavailable if water_settings fails."""
    mock_water_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_water_unit)

    with unit_patch:
        assert await hass.config_entries.async_setup(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()

        slow = mock_water_config_entry.runtime_data.slow
        slow.async_set_updated_data(
            UpdateReport(
                updated={"diagnostics"},
                failed={"water_settings": ModbusTimeoutError("timeout")},
            )
        )
        await hass.async_block_till_done()

        assert (
            hass.states.get("datetime.wallter_water_2007_next_exercise").state
            == STATE_UNAVAILABLE
        )
        assert (
            hass.states.get("button.wallter_water_2007_exercise_valves").state
            == STATE_UNAVAILABLE
        )
        # Diagnostics-only sensors remain available.
        assert (
            hass.states.get("sensor.wallter_water_2007_exercise_count").state
            != STATE_UNAVAILABLE
        )

        assert await hass.config_entries.async_unload(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()


async def test_water_next_exercise_no_hourly_phase_oscillation(
    hass: HomeAssistant,
    mock_modbus_unit: MockModbusUnit,
    mock_water_config_entry: MockConfigEntry,
) -> None:
    """Out-of-phase wall clock (:00) and controller ticks (:26) must not oscillate state."""
    current_time = datetime(2026, 12, 10, 0, 0, 14, tzinfo=UTC)
    seed_water_unit(
        mock_modbus_unit,
        exercise_interval_hr=336,
        hours_since_exercise=30,  # 306 h remaining -> 2026-12-22T18:00:00+00:00
    )
    mock_water_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_modbus_unit)
    entity_id = "datetime.wallter_water_2007_next_exercise"

    def _set_elapsed(hours: int) -> None:
        hi, lo = u32_words(hours)
        mock_modbus_unit.holding[86] = hi
        mock_modbus_unit.holding[87] = lo

    with (
        unit_patch,
        patch(
            "custom_components.wallter.datetime.dt_util.utcnow",
            side_effect=lambda: current_time,
        ),
    ):
        assert await hass.config_entries.async_setup(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()

        slow = mock_water_config_entry.runtime_data.slow
        initial_state = "2026-12-22T18:00:00+00:00"
        assert hass.states.get(entity_id).state == initial_state

        changes: list[str] = []

        def _on_state_changed(event: Event) -> None:
            if event.data["entity_id"] == entity_id:
                new_state = event.data["new_state"]
                if new_state is not None:
                    changes.append(new_state.state)

        unsub = hass.bus.async_listen("state_changed", _on_state_changed)
        try:
            # Simulate 4 hours of alternating controller ticks (:26) and wall-clock hours (:00).
            elapsed = 30
            for hour in range(4):
                current_time = datetime(2026, 12, 10, hour, 26, 14, tzinfo=UTC)
                elapsed += 1
                _set_elapsed(elapsed)
                await slow.async_refresh()
                await hass.async_block_till_done()

                current_time = datetime(2026, 12, 10, hour + 1, 0, 14, tzinfo=UTC)
                await slow.async_refresh()
                await hass.async_block_till_done()

            assert changes == []
            assert hass.states.get(entity_id).state == initial_state

            # Transient partial failure makes entity unavailable; recovery preserves cached hour.
            slow.async_set_updated_data(
                UpdateReport(
                    updated={"diagnostics"},
                    failed={"water_settings": ModbusTimeoutError("timeout")},
                )
            )
            await hass.async_block_till_done()
            assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

            current_time = datetime(2026, 12, 10, 4, 26, 14, tzinfo=UTC)
            elapsed += 1
            _set_elapsed(elapsed)
            await slow.async_refresh()
            await hass.async_block_till_done()
            assert hass.states.get(entity_id).state == initial_state

            # Autonomous exercise completes (elapsed resets to 0) -> updates immediately.
            current_time = datetime(2026, 12, 10, 4, 30, 0, tzinfo=UTC)
            _set_elapsed(0)
            await slow.async_refresh()
            await hass.async_block_till_done()
            assert hass.states.get(entity_id).state == "2026-12-24T04:00:00+00:00"

            # External Modbus jump > 1 h -> updates immediately.
            _set_elapsed(5)
            await slow.async_refresh()
            await hass.async_block_till_done()
            assert hass.states.get(entity_id).state == "2026-12-23T23:00:00+00:00"

            # External Modbus backward decrement by 1 h -> updates immediately.
            _set_elapsed(4)
            await slow.async_refresh()
            await hass.async_block_till_done()
            assert hass.states.get(entity_id).state == "2026-12-24T00:00:00+00:00"
        finally:
            unsub()

        assert await hass.config_entries.async_unload(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()


async def test_water_next_exercise_set_value_respects_hour_and_write_failure(
    hass: HomeAssistant,
    mock_modbus_unit: MockModbusUnit,
    mock_water_config_entry: MockConfigEntry,
) -> None:
    """Explicit ±1 h edits past :30 hold the chosen hour; failed writes keep cached state."""
    current_time = datetime(2026, 12, 8, 15, 35, 0, tzinfo=UTC)
    seed_water_unit(
        mock_modbus_unit,
        exercise_interval_hr=168,
        hours_since_exercise=158,  # 10 h remaining -> 2026-12-09T01:00:00+00:00
    )
    mock_water_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_modbus_unit)
    entity_id = "datetime.wallter_water_2007_next_exercise"

    with (
        unit_patch,
        patch(
            "custom_components.wallter.datetime.dt_util.utcnow",
            side_effect=lambda: current_time,
        ),
    ):
        assert await hass.config_entries.async_setup(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()

        slow = mock_water_config_entry.runtime_data.slow
        assert hass.states.get(entity_id).state == "2026-12-09T01:00:00+00:00"

        # +1 h edit during second half of hour must display 02:00 (not snap back to 01:00).
        await hass.services.async_call(
            DATETIME_DOMAIN,
            DATETIME_SET_VALUE,
            {
                ATTR_ENTITY_ID: entity_id,
                ATTR_DATETIME: datetime(2026, 12, 9, 2, 0, tzinfo=UTC),
            },
            blocking=True,
        )
        assert hass.states.get(entity_id).state == "2026-12-09T02:00:00+00:00"

        # Remains pinned at 02:00 across the next wall-clock hour and controller tick.
        current_time = datetime(2026, 12, 8, 16, 0, 14, tzinfo=UTC)
        await slow.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(entity_id).state == "2026-12-09T02:00:00+00:00"

        current_time = datetime(2026, 12, 8, 16, 35, 14, tzinfo=UTC)
        hi, lo = u32_words(159)
        mock_modbus_unit.holding[86] = hi
        mock_modbus_unit.holding[87] = lo
        await slow.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(entity_id).state == "2026-12-09T02:00:00+00:00"

        # -1 h edit updates immediately to 01:00.
        await hass.services.async_call(
            DATETIME_DOMAIN,
            DATETIME_SET_VALUE,
            {
                ATTR_ENTITY_ID: entity_id,
                ATTR_DATETIME: datetime(2026, 12, 9, 1, 0, tzinfo=UTC),
            },
            blocking=True,
        )
        assert hass.states.get(entity_id).state == "2026-12-09T01:00:00+00:00"

        # Failed write leaves cached value untouched.
        mock_modbus_unit.fail_requests(ModbusConnectionError("write failed"))
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(
                DATETIME_DOMAIN,
                DATETIME_SET_VALUE,
                {
                    ATTR_ENTITY_ID: entity_id,
                    ATTR_DATETIME: datetime(2026, 12, 9, 5, 0, tzinfo=UTC),
                },
                blocking=True,
            )
        mock_modbus_unit.fail_requests(None)
        assert hass.states.get(entity_id).state == "2026-12-09T01:00:00+00:00"

        assert await hass.config_entries.async_unload(mock_water_config_entry.entry_id)
        await hass.async_block_till_done()
