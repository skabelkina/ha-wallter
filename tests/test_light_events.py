"""Tests for Wallter Light Controller fast telemetry, button events, and raw inputs."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant.components.event import ATTR_EVENT_TYPE, ButtonEventType
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed
from modbus_connection import ModbusConnectionError, ModbusTimeoutError
from modbus_connection.mock import MockModbusUnit
from modbus_connection.model import UpdateReport
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.wallter.const import LIGHT_FAST_MIN_QUIET_SECONDS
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
        # Initial refresh on listener registration avoids a startup unknown state.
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


async def test_timeout_recycles_connection_and_recovers_transparently(
    hass: HomeAssistant,
    mock_modbus_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
) -> None:
    """A transient ModbusTimeoutError disconnects the wedged socket and retries once without unavailable flap."""
    seed_light_unit(mock_modbus_unit, short_press_counts={1: 3})
    mock_light_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_modbus_unit)

    with unit_patch:
        assert await hass.config_entries.async_setup(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()

        fast = mock_light_config_entry.runtime_data.require_light_fast
        device = mock_light_config_entry.runtime_data.device
        real_poll = device.async_update_light_fast
        calls = 0

        async def _flaky_poll(*, include_physical_inputs: bool = False) -> UpdateReport:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise ModbusTimeoutError("half-open socket")
            return await real_poll(include_physical_inputs=include_physical_inputs)

        # Increment button 1 counter to confirm baselines survive transparent recovery.
        hi, lo = u32_words(4)
        mock_modbus_unit.holding[150] = hi
        mock_modbus_unit.holding[151] = lo

        with (
            patch.object(device, "async_update_light_fast", side_effect=_flaky_poll),
            patch.object(
                mock_modbus_unit, "disconnect", wraps=mock_modbus_unit.disconnect
            ) as disconnect_spy,
        ):
            await fast.async_refresh()
            await hass.async_block_till_done()

        assert calls == 2
        disconnect_spy.assert_awaited_once()
        assert fast.last_update_success is True
        assert hass.states.get("light.wallter_light_1042_channel_1").state == STATE_OFF
        assert fast.data.button_events == ((1, ButtonEventType.SINGLE_PRESS),)

        assert await hass.config_entries.async_unload(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()


async def test_transient_connection_error_recovers_transparently(
    hass: HomeAssistant,
    mock_light_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
) -> None:
    """A single ModbusConnectionError (e.g. idle FIN) retries once and avoids marking entities unavailable."""
    mock_light_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_light_unit)

    with unit_patch:
        assert await hass.config_entries.async_setup(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()

        fast = mock_light_config_entry.runtime_data.require_light_fast
        device = mock_light_config_entry.runtime_data.device
        real_poll = device.async_update_light_fast
        calls = 0

        async def _flaky_poll(*, include_physical_inputs: bool = False) -> UpdateReport:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise ModbusConnectionError(
                    "Connection lost before response was received."
                )
            return await real_poll(include_physical_inputs=include_physical_inputs)

        with patch.object(device, "async_update_light_fast", side_effect=_flaky_poll):
            await fast.async_refresh()
            await hass.async_block_till_done()

        assert calls == 2
        assert fast.last_update_success is True
        assert hass.states.get("light.wallter_light_1042_channel_1").state == STATE_OFF

        assert await hass.config_entries.async_unload(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()


async def test_partial_timeout_recycles_connection_and_retries(
    hass: HomeAssistant,
    mock_light_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
) -> None:
    """A partial component timeout recycles the socket and retries once for a clean snapshot."""
    mock_light_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_light_unit)

    with unit_patch:
        assert await hass.config_entries.async_setup(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()

        fast = mock_light_config_entry.runtime_data.require_light_fast
        device = mock_light_config_entry.runtime_data.device
        real_poll = device.async_update_light_fast
        calls = 0

        async def _partial_timeout(
            *, include_physical_inputs: bool = False
        ) -> UpdateReport:
            nonlocal calls
            calls += 1
            if calls == 1:
                return UpdateReport(
                    updated={"light_fast"},
                    failed={
                        "light_button_counters": ModbusTimeoutError("counter timeout")
                    },
                )
            return await real_poll(include_physical_inputs=include_physical_inputs)

        with (
            patch.object(
                device, "async_update_light_fast", side_effect=_partial_timeout
            ),
            patch.object(
                mock_light_unit, "disconnect", wraps=mock_light_unit.disconnect
            ) as disconnect_spy,
        ):
            await fast.async_refresh()
            await hass.async_block_till_done()

        assert calls == 2
        disconnect_spy.assert_awaited_once()
        assert fast.last_update_success is True
        assert fast.data.failed == frozenset()

        assert await hass.config_entries.async_unload(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()


async def test_persistent_timeout_exponential_backoff_and_no_double_retry(
    hass: HomeAssistant,
    mock_light_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
) -> None:
    """Persistent timeouts mark unavailable, back off 1->2->4->8->10s, and skip retry once offline."""
    mock_light_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_light_unit)

    with unit_patch:
        assert await hass.config_entries.async_setup(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()

        fast = mock_light_config_entry.runtime_data.require_light_fast
        device = mock_light_config_entry.runtime_data.device
        calls = 0

        async def _always_timeout(
            *, include_physical_inputs: bool = False
        ) -> UpdateReport:
            nonlocal calls
            del include_physical_inputs
            calls += 1
            raise ModbusTimeoutError("wedged")

        with (
            patch.object(
                device, "async_update_light_fast", side_effect=_always_timeout
            ),
            patch.object(
                mock_light_unit, "disconnect", wraps=mock_light_unit.disconnect
            ) as disconnect_spy,
        ):
            expected_backoffs = [1.0, 2.0, 4.0, 8.0, 10.0, 10.0]
            expected_calls = [2, 3, 4, 5, 6, 7]
            for backoff, total_calls in zip(
                expected_backoffs, expected_calls, strict=True
            ):
                await fast.async_refresh()
                await hass.async_block_till_done()
                assert fast.last_update_success is False
                assert isinstance(fast.last_exception, UpdateFailed)
                assert fast.last_exception.retry_after == backoff
                assert calls == total_calls
                assert (
                    hass.states.get("light.wallter_light_1042_channel_1").state
                    == STATE_UNAVAILABLE
                )

            # Initial + 1 retry on first outage, then 1 per offline poll.
            assert disconnect_spy.await_count == 7

        # Recovery resets backoff back to 1.0 on a future failure.
        await fast.async_refresh()
        await hass.async_block_till_done()
        assert fast.last_update_success is True
        assert fast._consecutive_failures == 0

        assert await hass.config_entries.async_unload(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()


async def test_fast_scheduler_uses_relative_call_later_with_min_quiet_and_backoff(
    hass: HomeAssistant,
    mock_light_unit: MockModbusUnit,
    mock_light_config_entry: MockConfigEntry,
) -> None:
    """WallterLightFastCoordinator schedules via loop.call_later, honoring quiet floor and retry_after."""
    mock_light_config_entry.add_to_hass(hass)
    unit_patch, _ = patch_modbus_unit(mock_light_unit)

    with unit_patch:
        assert await hass.config_entries.async_setup(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()

        fast = mock_light_config_entry.runtime_data.require_light_fast
        scheduled_delays: list[float] = []
        real_call_later = hass.loop.call_later

        def _capture_call_later(delay: float, callback, *args):  # type: ignore[no-untyped-def]
            scheduled_delays.append(delay)
            return real_call_later(delay, callback, *args)

        with patch.object(hass.loop, "call_later", side_effect=_capture_call_later):
            # Normal 130 ms poll -> 70 ms quiet rest to keep smooth 200 ms period.
            fast._last_poll_duration = 0.13
            fast._schedule_refresh()
            assert scheduled_delays[-1] == pytest.approx(0.07)

            # Slow 180 ms poll -> clamped to 50 ms minimum quiet rest (never 0 ms burst).
            fast._last_poll_duration = 0.18
            fast._schedule_refresh()
            assert scheduled_delays[-1] == pytest.approx(LIGHT_FAST_MIN_QUIET_SECONDS)

            # Backoff uses full retry_after delay regardless of last poll duration.
            fast._retry_after = 4.0
            fast._schedule_refresh()
            assert scheduled_delays[-1] == pytest.approx(4.0)
            assert fast._retry_after is None

        assert await hass.config_entries.async_unload(mock_light_config_entry.entry_id)
        await hass.async_block_till_done()
