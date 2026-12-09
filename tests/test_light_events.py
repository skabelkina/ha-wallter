"""Tests for Wallter Light Controller fast telemetry, button events, and raw inputs."""

from __future__ import annotations

from homeassistant.components.event import ATTR_EVENT_TYPE, ButtonEventType
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers import entity_registry as er
from modbus_connection import ModbusConnectionError
from modbus_connection.mock import MockModbusUnit
from pytest_homeassistant.common import MockConfigEntry

from custom_components.wallter.protocol import LightCapabilities, LightHwVariant

from .conftest import patch_modbus_unit, seed_light_unit, u32_words


async def test_button_events_short_long_burst_and_seeding(
    hass: HomeAssistant,
    mock_modbus_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
) -> None:
    """Verify silent startup seeding, short presses, bursts, long-press edges, and reboot rollback."""
    # Start with non-zero counters and a held bit to ensure startup seeds silently.
    seed_light_unit(
        mock_modbus_unit,
        long_press_mask=1 << 0,  # btn01 held on startup
        short_press_counts={1: 10, 24: 5},
    )
    mock_light_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_modbus_unit)

    recorded_btn01: list[str] = []
    recorded_btn24: list[str] = []

    def _capture(event: Event) -> None:
        entity_id = event.data["entity_id"]
        old_state = event.data["old_state"]
        new_state = event.data["new_state"]
        if new_state is None or new_state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
            return
        if old_state is not None and old_state.state == STATE_UNAVAILABLE:
            return
        event_type = new_state.attributes.get(ATTR_EVENT_TYPE)
        if entity_id == "event.wallter_light_1042_button_1" and event_type:
            recorded_btn01.append(event_type)
        elif entity_id == "event.wallter_light_1042_button_24" and event_type:
            recorded_btn24.append(event_type)

    unsub = hass.bus.async_listen("state_changed", _capture)
    try:
        with unit_patch:
            assert await hass.config_entries.async_setup(
                mock_light_config_entry.entry_id
            )
            await hass.async_block_till_done()

            fast = mock_light_config_entry.runtime_data.light_fast
            assert fast is not None

            # Initial startup must not fire synthetic events.
            assert recorded_btn01 == []
            assert recorded_btn24 == []
            assert (
                hass.states.get("event.wallter_light_1042_button_1").state
                == STATE_UNKNOWN
            )

            # Release btn01 long press (1 -> 0) and press btn24 short press twice in one poll.
            mock_modbus_unit.holding[18] = 0
            hi, lo = u32_words(7)
            mock_modbus_unit.holding[150 + 2 * 23] = hi
            mock_modbus_unit.holding[150 + 2 * 23 + 1] = lo
            await fast.async_refresh()
            await hass.async_block_till_done()

            assert recorded_btn01 == [ButtonEventType.LONG_PRESS_END]
            assert recorded_btn24 == [
                ButtonEventType.SINGLE_PRESS,
                ButtonEventType.SINGLE_PRESS,
            ]

            # Start long press on btn24 (HR 19 bit 7 = 0x80) and single short press on btn01.
            mock_modbus_unit.holding[19] = 1 << 7
            hi, lo = u32_words(11)
            mock_modbus_unit.holding[150] = hi
            mock_modbus_unit.holding[151] = lo
            await fast.async_refresh()
            await hass.async_block_till_done()

            assert recorded_btn01 == [
                ButtonEventType.LONG_PRESS_END,
                ButtonEventType.SINGLE_PRESS,
            ]
            assert recorded_btn24 == [
                ButtonEventType.SINGLE_PRESS,
                ButtonEventType.SINGLE_PRESS,
                ButtonEventType.LONG_PRESS_START,
            ]

            # Controller reboot resets counters to 0 -> must seed silently.
            mock_modbus_unit.holding[150] = 0
            mock_modbus_unit.holding[151] = 0
            await fast.async_refresh()
            await hass.async_block_till_done()
            assert len(recorded_btn01) == 2

            # Next press after reboot increments 0 -> 1 -> emits single_press.
            mock_modbus_unit.holding[151] = 1
            await fast.async_refresh()
            await hass.async_block_till_done()
            assert recorded_btn01[-1] == ButtonEventType.SINGLE_PRESS

            # Disconnect resets baselines -> reconnect with higher counter seeds silently.
            prev_ts = hass.states.get("event.wallter_light_1042_button_1").state
            mock_modbus_unit.fail_requests(ModbusConnectionError("lost"))
            await fast.async_refresh()
            await hass.async_block_till_done()
            assert (
                hass.states.get("event.wallter_light_1042_button_1").state
                == STATE_UNAVAILABLE
            )

            mock_modbus_unit.fail_requests(None)
            mock_modbus_unit.holding[151] = 5
            mock_modbus_unit.holding[18] = 1 << 0
            await fast.async_refresh()
            await hass.async_block_till_done()
            assert fast.data.button_events == ()
            assert hass.states.get("event.wallter_light_1042_button_1").state == prev_ts
            assert len(recorded_btn01) == 3

            # Implausible counter jump (e.g. corrupted read) resyncs without event storm.
            hi, lo = u32_words(100_005)
            mock_modbus_unit.holding[150] = hi
            mock_modbus_unit.holding[151] = lo
            await fast.async_refresh()
            await hass.async_block_till_done()
            assert fast.data.button_events == ()
            assert len(recorded_btn01) == 3

            # Next normal press after resync emits single_press.
            hi, lo = u32_words(100_006)
            mock_modbus_unit.holding[150] = hi
            mock_modbus_unit.holding[151] = lo
            await fast.async_refresh()
            await hass.async_block_till_done()
            assert len(recorded_btn01) == 4
            assert recorded_btn01[-1] == ButtonEventType.SINGLE_PRESS

            assert await hass.config_entries.async_unload(
                mock_light_config_entry.entry_id
            )
            await hass.async_block_till_done()
    finally:
        unsub()


async def test_idle_polls_suppress_listener_updates(
    hass: HomeAssistant,
    mock_light_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
) -> None:
    """Confirm always_update=False avoids waking entities on identical idle polls."""
    mock_light_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_light_unit)
    with unit_patch:
        assert await hass.config_entries.async_setup(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()

        fast = mock_light_config_entry.runtime_data.light_fast
        assert fast is not None

        notifications = 0

        def _on_update() -> None:
            nonlocal notifications
            notifications += 1

        unsub = fast.async_add_listener(_on_update)
        try:
            await fast.async_refresh()
            await fast.async_refresh()
            assert notifications == 0

            # Flip an output bit -> triggers one notification; next idle poll triggers 0.
            mock_light_unit.holding[24] = 1 << 2
            await fast.async_refresh()
            assert notifications == 1
            await fast.async_refresh()
            assert notifications == 1
        finally:
            unsub()

        assert await hass.config_entries.async_unload(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()


async def test_raw_physical_inputs_disabled_by_default_and_polled_on_demand(
    hass: HomeAssistant,
    mock_modbus_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
) -> None:
    """FC02 physical inputs must be disabled by default and only polled once enabled."""
    seed_light_unit(mock_modbus_unit, physical_inputs={0: True, 2: False})
    mock_light_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_modbus_unit)

    with unit_patch:
        assert await hass.config_entries.async_setup(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()

        fast = mock_light_config_entry.runtime_data.light_fast
        assert fast is not None
        assert not fast.raw_input_polling_active
        assert fast.data.physical_inputs_mask is None

        ent_reg = er.async_get(hass)
        entity_id = "binary_sensor.wallter_light_1042_input_1"
        entry = ent_reg.async_get(entity_id)
        assert entry is not None
        assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION

        # Enable input_1 and reload -> FC02 polling activates automatically.
        ent_reg.async_update_entity(entity_id, disabled_by=None)
        await hass.config_entries.async_reload(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()

        fast = mock_light_config_entry.runtime_data.light_fast
        assert fast is not None
        assert fast.raw_input_polling_active
        await fast.async_refresh()
        await hass.async_block_till_done()

        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == STATE_ON

        mock_modbus_unit.discrete[0] = False
        await fast.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(entity_id).state == STATE_OFF

        assert await hass.config_entries.async_unload(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()
        assert not fast.raw_input_polling_active


async def test_light_20q_channel_count_and_capability_gating(
    hass: HomeAssistant,
    mock_modbus_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
) -> None:
    """20Q box provisions only 20 channels and skips disabled capabilities."""
    seed_light_unit(
        mock_modbus_unit,
        channel_count=20,
        hw_variant=LightHwVariant.STANDALONE_20Q,
        capabilities=int(LightCapabilities.HAS_LONG_PRESS),
    )
    mock_light_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_modbus_unit)
    with unit_patch:
        assert await hass.config_entries.async_setup(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()

        ent_reg = er.async_get(hass)
        event_entities = [
            e
            for e in er.async_entries_for_config_entry(
                ent_reg, mock_light_config_entry.entry_id
            )
            if e.domain == "event"
        ]
        binary_entities = [
            e
            for e in er.async_entries_for_config_entry(
                ent_reg, mock_light_config_entry.entry_id
            )
            if e.domain == "binary_sensor"
        ]
        assert len(event_entities) == 20
        assert len(binary_entities) == 0

        btn1 = hass.states.get("event.wallter_light_1042_button_1")
        assert btn1 is not None
        assert btn1.attributes["event_types"] == [
            ButtonEventType.LONG_PRESS_START,
            ButtonEventType.LONG_PRESS_END,
        ]

        assert await hass.config_entries.async_unload(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()
