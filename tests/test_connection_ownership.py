"""Deliberate connection ownership: intent, polling, races and recovery, simulated."""

import asyncio
import struct
from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from bleak.exc import BleakError
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.ha_linak.client import DeskClient
from custom_components.ha_linak.connection_intent import (
    CONF_KEEP_CONNECTED,
    wants_connection,
)
from custom_components.ha_linak.const import DOMAIN
from custom_components.ha_linak.diagnostics import async_get_config_entry_diagnostics
from custom_components.ha_linak.motion import (
    CONTROL_UUID,
    REFERENCE_STOP,
    STOP,
    TARGET_UUID,
)
from custom_components.ha_linak.protocol import DPG_UUID, PositionSample
from custom_components.ha_linak.setup_session import offer_session
from custom_components.ha_linak.switch import LinakKeepConnectedSwitch
from homeassistant.const import CONF_ADDRESS
from test_native_controls import ADDRESS, DEVICE, OPTIONS, MotionBleak

SWITCH = "switch.desk_keep_connected"


@pytest.fixture(autouse=True)
def enabled_switch():
    """The switch is disabled by default; these tests act as an owner who enabled it."""
    with patch.object(
        LinakKeepConnectedSwitch, "_attr_entity_registry_enabled_default", True
    ):
        yield


CONNECTION = "binary_sensor.desk_connection"
HEIGHT = "sensor.desk_height"
OPERATION = "sensor.desk_operation"
FAST = "custom_components.ha_linak.motion.COMMAND_INTERVAL"
HOLD = 60


@contextmanager
def radio(fake):
    """The only radio the test allows, with counters for what was attempted."""
    with (
        patch(
            "custom_components.ha_linak.coordinator.bluetooth.async_ble_device_from_address",
            return_value=DEVICE,
        ) as lookup,
        patch(
            "custom_components.ha_linak.client.establish_connection",
            side_effect=fake.reconnect,
        ) as connect,
    ):
        yield lookup, connect


async def add_entry(hass, **data):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Desk",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, **data},
        options=OPTIONS,
    )
    entry.add_to_hass(hass)
    return entry


async def start(hass, entry):
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def switch(hass, service):
    await hass.services.async_call(
        "switch", service, {"entity_id": SWITCH}, blocking=True
    )


async def tick(hass, seconds=61):
    """Advance HA time and drain pending tasks."""
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    for _ in range(6):
        await asyncio.sleep(0.02)
    await hass.async_block_till_done()


def dpg_writes(fake):
    return [data for uuid, data in fake.writes if uuid == DPG_UUID]


def motion_writes(fake):
    return [
        (uuid, data)
        for uuid, data in fake.writes
        if uuid in (CONTROL_UUID, TARGET_UUID)
    ]


async def test_an_existing_entry_stays_connected_and_gets_the_switch(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    assert CONF_KEEP_CONNECTED not in entry.data
    with radio(fake):
        await start(hass, entry)
        assert hass.states.get(SWITCH).state == "on"
        assert hass.states.get(CONNECTION).state == "on"
        item = er.async_get(hass).async_get(SWITCH)
        assert item.unique_id == f"{ADDRESS}_keep_connected"
        await hass.config_entries.async_unload(entry.entry_id)


async def test_a_deliberate_disconnect_is_persisted_and_changes_nothing_on_the_desk(
    hass,
):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake):
        await start(hass, entry)
        before = len(motion_writes(fake))
        await switch(hass, "turn_off")
        coordinator = entry.runtime_data
        assert entry.data[CONF_KEEP_CONNECTED] is False
        assert not wants_connection(entry)
        assert hass.states.get(SWITCH).state == "off"
        assert hass.states.get(CONNECTION).state == "off"
        assert not fake.is_connected
        assert not coordinator.desk.connected
        # Nothing moved and no Stop was invented: there was nothing to stop.
        assert len(motion_writes(fake)) == before
        assert hass.states.get(OPERATION).state == "idle"
        await hass.config_entries.async_unload(entry.entry_id)


async def test_cached_measurements_are_not_live_while_released(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake):
        await start(hass, entry)
        assert hass.states.get(HEIGHT).state != "unavailable"
        await switch(hass, "turn_off")
        assert hass.states.get(HEIGHT).state == "unavailable"
        assert hass.states.get("sensor.desk_stored_height_1").state == "unavailable"
        assert hass.states.get("button.desk_stop").state == "unavailable"
        # The owner's control and the actual link stay visible.
        assert hass.states.get(SWITCH).state == "off"
        assert hass.states.get(CONNECTION).state == "off"
        await hass.config_entries.async_unload(entry.entry_id)


async def test_refreshes_never_reconnect_a_released_desk(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake) as (lookup, connect):
        await start(hass, entry)
        await switch(hass, "turn_off")
        lookups, connects = lookup.call_count, connect.call_count
        coordinator = entry.runtime_data
        polls = patch.object(
            coordinator,
            "_async_update_data",
            wraps=coordinator._async_update_data,
        )
        with polls as update:
            for _ in range(3):
                await coordinator.async_refresh()
            await tick(hass, 61)
            await tick(hass, 200)
            assert update.call_count == 3
        assert lookup.call_count == lookups
        assert connect.call_count == connects
        assert not coordinator.desk.connected
        assert hass.states.get(SWITCH).state == "off"
        await hass.config_entries.async_unload(entry.entry_id)


async def test_an_explicit_reconnect_reads_fresh_data_and_replays_nothing(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        await switch(hass, "turn_off")
        written = len(fake.writes)
        connects = connect.call_count
        await switch(hass, "turn_on")
        assert connect.call_count == connects + 1
        assert hass.states.get(SWITCH).state == "on"
        assert hass.states.get(CONNECTION).state == "on"
        assert hass.states.get(HEIGHT).state != "unavailable"
        assert entry.data[CONF_KEEP_CONNECTED] is True
        later = fake.writes[written:]
        assert len(dpg_writes(fake)) > 0
        assert [w for w in later if w[0] in (CONTROL_UUID, TARGET_UUID)] == []
        assert any(uuid == DPG_UUID for uuid, _ in later)
        await hass.config_entries.async_unload(entry.entry_id)


async def test_a_released_start_restores_exactly_the_registered_slots(hass):
    fake = MotionBleak()
    entry = await add_entry(hass, **{CONF_KEEP_CONNECTED: False})
    registry = er.async_get(hass)
    for slot in (1, 4):
        registry.async_get_or_create(
            "sensor",
            DOMAIN,
            f"{ADDRESS}_memory_{slot}",
            config_entry=entry,
            suggested_object_id=f"desk_stored_height_{slot}",
        )
        registry.async_get_or_create(
            "button",
            DOMAIN,
            f"{ADDRESS}_go_to_memory_{slot}",
            config_entry=entry,
            suggested_object_id=f"desk_go_to_stored_position_{slot}",
        )
    with radio(fake):
        await start(hass, entry)
        for slot in (1, 4):
            for entity_id in (
                f"sensor.desk_stored_height_{slot}",
                f"button.desk_go_to_stored_position_{slot}",
            ):
                state = hass.states.get(entity_id)
                assert state.state == "unavailable"
                assert "restored" not in state.attributes
        # The registered numbers are restored, not the first N slots.
        assert hass.states.get("sensor.desk_stored_height_2") is None
        assert (
            registry.async_get_entity_id("button", DOMAIN, f"{ADDRESS}_go_to_memory_3")
            is None
        )
        await switch(hass, "turn_on")
        for slot in (1, 2, 3, 4):
            assert hass.states.get(f"sensor.desk_stored_height_{slot}").state != (
                "unavailable"
            )
        assert len(hass.states.async_all("button")) == 6
        await hass.config_entries.async_unload(entry.entry_id)


async def test_a_persisted_release_survives_a_restart_without_touching_the_radio(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake) as (lookup, connect):
        await start(hass, entry)
        await switch(hass, "turn_off")
        assert await hass.config_entries.async_unload(entry.entry_id)
        lookups, connects = lookup.call_count, connect.call_count
        await start(hass, entry)
        assert lookup.call_count == lookups
        assert connect.call_count == connects
        assert hass.states.get(SWITCH).state == "off"
        assert hass.states.get(CONNECTION).state == "off"
        # The entities the desk exposed before are real again, not restored stubs.
        assert len(hass.states.async_all("button")) == 6
        for entity_id in (
            "button.desk_position_4",
            "sensor.desk_stored_height_4",
        ):
            state = hass.states.get(entity_id)
            assert state.state == "unavailable"
            assert "restored" not in state.attributes
        assert hass.states.get(HEIGHT).state == "unavailable"
        assert hass.states.get(OPERATION).state == "idle"
        coordinator = entry.runtime_data
        await coordinator.async_refresh()
        await tick(hass, 61)
        assert connect.call_count == connects
        await switch(hass, "turn_on")
        assert connect.call_count == connects + 1
        assert hass.states.get(HEIGHT).state != "unavailable"
        assert hass.states.get("sensor.desk_stored_height_4").state != "unavailable"
        await hass.config_entries.async_unload(entry.entry_id)


async def test_a_first_start_in_the_released_state_adds_stored_positions_later(hass):
    fake = MotionBleak()
    entry = await add_entry(hass, **{CONF_KEEP_CONNECTED: False})
    with radio(fake) as (lookup, connect):
        await start(hass, entry)
        assert lookup.call_count == 0
        assert connect.call_count == 0
        assert hass.states.get(SWITCH).state == "off"
        assert len(hass.states.async_all("button")) == 2
        assert hass.states.get("sensor.desk_stored_height_1") is None
        await switch(hass, "turn_on")
        assert len(hass.states.async_all("button")) == 6
        assert hass.states.get("sensor.desk_stored_height_1").state != "unavailable"
        assert len(hass.states.async_all("sensor")) == 14
        await hass.config_entries.async_unload(entry.entry_id)


async def test_releasing_again_before_any_desk_exists_changes_nothing(hass):
    fake = MotionBleak()
    entry = await add_entry(hass, **{CONF_KEEP_CONNECTED: False})
    with radio(fake) as (lookup, connect):
        await start(hass, entry)
        coordinator = entry.runtime_data
        assert coordinator.desk is None
        await switch(hass, "turn_off")
        await switch(hass, "turn_off")
        assert coordinator.desk is None
        assert lookup.call_count == 0
        assert connect.call_count == 0
        assert hass.states.get(SWITCH).state == "off"
        await hass.config_entries.async_unload(entry.entry_id)


async def test_a_wizard_session_is_released_when_the_owner_asked_for_none(hass):
    fake = MotionBleak()
    entry = await add_entry(hass, **{CONF_KEEP_CONNECTED: False})
    desk = DeskClient(DEVICE, lambda: None)
    with radio(fake):
        await desk.refresh()
        assert desk.connected
        offer_session(hass, desk)
        await start(hass, entry)
        assert entry.runtime_data.desk is desk
        assert desk.released
        assert not desk.connected
        assert not fake.is_connected
        await hass.config_entries.async_unload(entry.entry_id)


async def test_a_release_during_travel_stops_before_it_drops_the_link(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake):
        await start(hass, entry)
        coordinator = entry.runtime_data
        fake.stall = True
        with patch(FAST, HOLD):
            move = asyncio.create_task(coordinator.async_move_to_cm(83))
            await asyncio.wait_for(fake.target_written.wait(), 1)
            await switch(hass, "turn_off")
            await move
        assert fake.writes[-2:] == [(CONTROL_UUID, STOP), (TARGET_UUID, REFERENCE_STOP)]
        assert not fake.is_connected
        assert hass.states.get(OPERATION).state == "interrupted"
        assert hass.states.get(SWITCH).state == "off"
        assert not coordinator.desk.control_busy
        await hass.config_entries.async_unload(entry.entry_id)


async def test_a_failed_stop_during_release_is_reported_and_the_link_is_dropped(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake):
        await start(hass, entry)
        coordinator = entry.runtime_data
        fake.stall = True
        with patch(FAST, HOLD):
            move = asyncio.create_task(coordinator.async_move_to_cm(83))
            await asyncio.wait_for(fake.target_written.wait(), 1)
            fake.fail_stop = True
            with pytest.raises(HomeAssistantError) as error:
                await switch(hass, "turn_off")
            assert error.value.translation_key == "stop_failed"
            with pytest.raises(HomeAssistantError):
                await move
        assert entry.data[CONF_KEEP_CONNECTED] is False
        assert hass.states.get(SWITCH).state == "off"
        assert hass.states.get(CONNECTION).state == "off"
        assert not fake.is_connected
        state = hass.states.get(OPERATION)
        assert (state.state, state.attributes["reason"]) == ("failed", "stop_failed")
        await hass.config_entries.async_unload(entry.entry_id)


async def test_a_released_client_refuses_to_connect_until_resumed():
    fake = MotionBleak()
    desk = DeskClient(DEVICE, lambda: None)
    with radio(fake) as (_, connect):
        await desk.release()
        assert desk.released
        with pytest.raises(ConnectionError):
            await desk.refresh()
        assert connect.call_count == 0
        desk.resume()
        await desk.refresh()
        assert connect.call_count == 1
        assert desk.connected
        await desk.disconnect()


async def test_a_release_while_the_connector_runs_is_not_undone_by_its_session():
    fake = MotionBleak()
    desk = DeskClient(DEVICE, lambda: None)
    gate, started = asyncio.Event(), asyncio.Event()

    async def slow_connect(*_args, **_kwargs):
        started.set()
        await gate.wait()
        return fake.reconnect()

    with radio(fake) as (_, connect):
        connect.side_effect = slow_connect
        refresh = asyncio.create_task(desk.refresh())
        await asyncio.wait_for(started.wait(), 1)
        await desk.release()
        gate.set()
        with pytest.raises(ConnectionError):
            await refresh
        assert not desk.connected
        assert not fake.is_connected
        assert fake.writes == []
        assert not fake.callbacks
        # A released desk is never paired or bonded by a session that lost the race.
        assert not fake.paired


async def test_a_failing_link_drop_still_hides_the_cached_readings(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake):
        await start(hass, entry)
        coordinator = entry.runtime_data

        async def broken_drop():
            raise TimeoutError

        with patch.object(coordinator.desk, "_disconnect_link", broken_drop):
            with pytest.raises(TimeoutError):
                await switch(hass, "turn_off")
        assert hass.states.get(SWITCH).state == "off"
        assert hass.states.get(HEIGHT).state == "unavailable"
        assert entry.data[CONF_KEEP_CONNECTED] is False
        await hass.config_entries.async_unload(entry.entry_id)


async def test_the_first_connection_after_a_released_start_reads_everything(hass):
    fake = MotionBleak()
    entry = await add_entry(hass, **{CONF_KEEP_CONNECTED: False})
    original = DeskClient.refresh
    seen = []

    async def spy(self, **kwargs):
        seen.append(kwargs["allow_partial_settings"])
        return await original(self, **kwargs)

    with radio(fake), patch.object(DeskClient, "refresh", spy):
        await start(hass, entry)
        await switch(hass, "turn_on")
        await entry.runtime_data.async_refresh()
        # Optional settings must not block even the first connection.
        assert seen == [True, True]
        await hass.config_entries.async_unload(entry.entry_id)


async def test_a_turn_off_during_a_turn_on_refresh_wins_and_discards_it(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    gate, started = asyncio.Event(), asyncio.Event()

    async def slow_connect(*_args, **_kwargs):
        started.set()
        await gate.wait()
        return fake.reconnect()

    with radio(fake) as (_, connect):
        await start(hass, entry)
        coordinator = entry.runtime_data
        await switch(hass, "turn_off")
        connect.side_effect = slow_connect
        turn_on = asyncio.create_task(coordinator.async_set_connection_wanted(True))
        await asyncio.wait_for(started.wait(), 1)
        turn_off = asyncio.create_task(coordinator.async_set_connection_wanted(False))
        await asyncio.sleep(0)
        # The newest intent is saved at once, while the older call still runs.
        assert entry.data[CONF_KEEP_CONNECTED] is False
        gate.set()
        await turn_on
        await turn_off
        await hass.async_block_till_done()
        assert not coordinator.desk.connected
        assert not fake.is_connected
        assert hass.states.get(SWITCH).state == "off"
        assert hass.states.get(HEIGHT).state == "unavailable"
        await hass.config_entries.async_unload(entry.entry_id)


async def test_a_refresh_racing_a_release_cannot_revive_the_session(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    gate, started = asyncio.Event(), asyncio.Event()

    async def slow_connect(*_args, **_kwargs):
        started.set()
        await gate.wait()
        return fake.reconnect()

    with radio(fake) as (_, connect):
        await start(hass, entry)
        coordinator = entry.runtime_data
        await coordinator.desk._disconnect_link()
        connect.side_effect = slow_connect
        refresh = asyncio.create_task(coordinator.async_refresh())
        await asyncio.wait_for(started.wait(), 1)
        await switch(hass, "turn_off")
        gate.set()
        await refresh
        await hass.async_block_till_done()
        assert not coordinator.desk.connected
        assert not fake.is_connected
        assert not coordinator.last_update_success
        assert hass.states.get(SWITCH).state == "off"
        assert hass.states.get(CONNECTION).state == "off"
        assert hass.states.get(HEIGHT).state == "unavailable"
        await hass.config_entries.async_unload(entry.entry_id)


async def test_a_release_between_a_finished_read_and_its_publication_wins(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake):
        await start(hass, entry)
        coordinator = entry.runtime_data
        original = coordinator.desk.refresh

        async def release_after_read(**kwargs):
            state = await original(**kwargs)
            # The persisted intent flips after the read, before it is published.
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_KEEP_CONNECTED: False}
            )
            return state

        coordinator.desk.refresh = release_after_read
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert not coordinator.desk.connected
        assert coordinator.desk.released
        assert not coordinator.last_update_success
        await hass.config_entries.async_unload(entry.entry_id)


async def test_a_failing_release_after_a_raced_refresh_is_still_reported_as_released(
    hass,
):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake):
        await start(hass, entry)
        coordinator = entry.runtime_data
        original = coordinator.desk.refresh

        async def flip_then_fail(**kwargs):
            state = await original(**kwargs)
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_KEEP_CONNECTED: False}
            )
            return state

        async def broken_release():
            raise TimeoutError

        coordinator.desk.refresh = flip_then_fail
        coordinator.desk.release = broken_release
        await coordinator.async_refresh()
        assert not coordinator.last_update_success
        assert "connection_released" in str(coordinator.last_exception.translation_key)
        await hass.config_entries.async_unload(entry.entry_id)


async def test_repeated_and_overlapping_callers_end_in_one_consistent_state(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        coordinator = entry.runtime_data
        await asyncio.gather(
            coordinator.async_set_connection_wanted(False),
            coordinator.async_set_connection_wanted(False),
            coordinator.async_set_connection_wanted(False),
        )
        assert not coordinator.desk.connected
        assert not wants_connection(entry)
        connects = connect.call_count
        await asyncio.gather(
            coordinator.async_set_connection_wanted(True),
            coordinator.async_set_connection_wanted(True),
        )
        assert coordinator.desk.connected
        assert wants_connection(entry)
        assert connect.call_count == connects + 1
        connects = connect.call_count
        gate = asyncio.Event()
        original = coordinator.desk.release
        calls = []

        async def held_release():
            calls.append(True)
            if len(calls) == 1:
                await gate.wait()
            await original()

        coordinator.desk.release = held_release
        first = asyncio.create_task(coordinator.async_set_connection_wanted(False))
        await asyncio.sleep(0)
        later = [
            asyncio.create_task(coordinator.async_set_connection_wanted(True)),
            asyncio.create_task(coordinator.async_set_connection_wanted(False)),
        ]
        await asyncio.sleep(0)
        gate.set()
        await asyncio.gather(first, *later)
        # The turn-on was superseded by the later turn-off, so it never connected.
        assert connect.call_count == connects
        assert not coordinator.desk.connected
        assert not wants_connection(entry)
        assert hass.states.get(SWITCH).state == "off"
        assert hass.states.get(CONNECTION).state == "off"
        await hass.config_entries.async_unload(entry.entry_id)


async def test_a_failed_reconnect_keeps_the_intent_and_an_explicit_refresh_recovers(
    hass,
):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        await switch(hass, "turn_off")
        connect.side_effect = BleakError("private backend details")
        with pytest.raises(HomeAssistantError) as error:
            await switch(hass, "turn_on")
        assert error.value.translation_key == "connection_failed"
        assert "private" not in str(error.value)
        assert entry.data[CONF_KEEP_CONNECTED] is True
        assert hass.states.get(SWITCH).state == "on"
        assert hass.states.get(CONNECTION).state == "off"
        assert hass.states.get(HEIGHT).state == "82"
        assert hass.states.get(HEIGHT).attributes["stale"] is True
        connect.side_effect = fake.reconnect
        await entry.runtime_data.async_refresh()
        assert hass.states.get(CONNECTION).state == "on"
        assert hass.states.get(HEIGHT).state != "unavailable"
        assert motion_writes(fake) == []
        await hass.config_entries.async_unload(entry.entry_id)


async def test_turning_on_an_unreachable_desk_is_reported_without_a_radio_lookup_loop(
    hass,
):
    fake = MotionBleak()
    entry = await add_entry(hass, **{CONF_KEEP_CONNECTED: False})
    with radio(fake) as (lookup, connect):
        await start(hass, entry)
        lookup.return_value = None
        with pytest.raises(HomeAssistantError) as error:
            await switch(hass, "turn_on")
        assert error.value.translation_key == "connection_failed"
        assert connect.call_count == 0
        assert hass.states.get(SWITCH).state == "on"
        await hass.config_entries.async_unload(entry.entry_id)


async def test_unload_while_released_leaves_nothing_pending(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        await switch(hass, "turn_off")
        connects = connect.call_count
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        await tick(hass, 300)
        assert connect.call_count == connects


async def test_diagnostics_report_the_intent_apart_from_the_link(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake):
        await start(hass, entry)
        result = await async_get_config_entry_diagnostics(hass, entry)
        assert result["connection_wanted"] is True
        assert result["connected"] is True
        await switch(hass, "turn_off")
        result = await async_get_config_entry_diagnostics(hass, entry)
        assert result["connection_wanted"] is False
        assert result["connected"] is False
        await hass.config_entries.async_unload(entry.entry_id)


async def test_idle_keeps_readings_and_wakes_only_on_request(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        c = entry.runtime_data
        height = hass.states.get(HEIGHT).state
        before = len(motion_writes(fake))
        await c.async_set_idle(True)
        await tick(hass, 301)
        assert c.idle_released
        assert hass.states.get(HEIGHT).state == height
        assert hass.states.get(HEIGHT).attributes["stale"]
        assert hass.states.get(CONNECTION).state == "off"
        c.async_recover_from_advertisement(None, None)
        await tick(hass, 601)
        assert connect.call_count == 1
        assert len(motion_writes(fake)) == before
        with patch.object(c.desk, "move_to_cm") as move:
            await c.async_move_to_cm(83)
            move.assert_awaited_once()
        assert connect.call_count == 2
        assert not hass.states.get(HEIGHT).attributes["stale"]
        await tick(hass, 301)
        assert c.idle_released
        await c.async_set_idle(False)
        assert c.desk.connected
        await hass.config_entries.async_unload(entry.entry_id)


async def test_idle_stop_prevents_late_motion(hass):
    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake):
        await start(hass, entry)
        c = entry.runtime_data
        await tick(hass, 301)
        assert c.idle_released
        refresh = c.async_refresh

        async def interrupted():
            await c.async_stop()
            await refresh()

        with (
            patch.object(c, "async_refresh", interrupted),
            patch.object(c.desk, "move_to_memory") as move,
        ):
            with pytest.raises(HomeAssistantError):
                await c.async_move_to_memory(0)
            move.assert_not_called()
        await hass.config_entries.async_unload(entry.entry_id)


async def test_idle_switch_busy_manual_release_and_memory(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake):
        await start(hass, entry)
        c = entry.runtime_data
        registry = er.async_get(hass)
        idle = registry.async_get_entity_id(
            "switch", DOMAIN, f"{ADDRESS}_idle_disconnect"
        )
        assert hass.states.get(idle).attributes["icon"] == "mdi:sleep"
        assert hass.states.get(idle).state == "off"
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": idle}, blocking=True
        )
        async with c.desk._lock:
            timer = c._idle_cancel
            c._changed()
            assert c._idle_cancel is not timer
            await tick(hass, 301)
        assert c.desk.connected
        await tick(hass, 301)
        assert c.idle_released
        for key, domain in (("go_to_memory_1", "button"), ("target_height", "number")):
            item = registry.async_get_entity_id(domain, DOMAIN, f"{ADDRESS}_{key}")
            assert hass.states.get(item).state != "unavailable"
        with patch.object(c.desk, "move_to_memory") as move:
            await c.async_move_to_memory(0)
            move.assert_awaited_once()
        await tick(hass, 301)
        await switch(hass, "turn_off")
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": idle}, blocking=True
        )
        assert not c.desk.connected
        with pytest.raises(HomeAssistantError):
            await c.async_move_to_cm(83)
        await hass.config_entries.async_unload(entry.entry_id)


async def test_idle_failed_wake_no_replay(hass):
    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake) as (lookup, _):
        await start(hass, entry)
        c = entry.runtime_data
        await tick(hass, 301)
        before = len(motion_writes(fake))
        lookup.return_value = None
        with pytest.raises(HomeAssistantError):
            await c.async_move_to_cm(83)
        lookup.return_value = DEVICE
        assert c.idle_released
        await tick(hass, 301)
        assert not c.desk.connected
        await c.async_read_now()
        assert c.desk.connected
        assert len(motion_writes(fake)) == before
        await hass.config_entries.async_unload(entry.entry_id)


async def test_idle_ownership_races_and_stale_callbacks(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake):
        await start(hass, entry)
        c = entry.runtime_data
        await c._async_idle(dt_util.utcnow())
        assert c.desk.connected
        await c.async_set_idle(True)
        async with c._ownership:
            delayed = asyncio.create_task(c._async_idle(dt_util.utcnow()))
            await asyncio.sleep(0)
            c._reset_idle()
        await delayed
        assert c.desk.connected
        c._changed()
        release = c.desk.release

        async def late_failure():
            await release()
            raise TimeoutError

        with patch.object(c.desk, "release", late_failure):
            await tick(hass, 301)
        assert c.idle_released
        c._changed()
        await c.async_refresh()
        assert not c.desk.connected
        async with c._ownership:
            wake = asyncio.create_task(c.async_move_to_cm(83))
            await asyncio.sleep(0)
            assert c.waking
            with pytest.raises(HomeAssistantError):
                await c.async_move_to_memory(0)
            await c.async_stop()
        with pytest.raises(HomeAssistantError):
            await wake
        assert not c.desk.connected
        assert not c.waking
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("reason", ["timeout", "offset", "memory"])
async def test_idle_rejects_late_or_changed_reference(hass, reason):
    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake):
        await start(hass, entry)
        c = entry.runtime_data
        await tick(hass, 301)
        refresh = c.async_refresh

        async def changed():
            if reason == "timeout":
                raise TimeoutError
            await refresh()
            if reason == "offset":
                c.data.offset_raw += 1
            else:
                c.data.memories = []

        with (
            patch.object(c, "async_refresh", changed),
            patch.object(c.desk, "move_to_memory") as move,
        ):
            with pytest.raises(HomeAssistantError):
                await c.async_move_to_memory(0)
            move.assert_not_called()
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    "outcome", ["stationary", "moving", "newer", "timeout", "busy"]
)
async def test_idle_rechecks_residual_speed(hass, outcome):
    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake):
        await start(hass, entry)
        c = entry.runtime_data
        desk = c.desk
        desk.state.position = PositionSample(fake.position, 1)
        before = len(motion_writes(fake))

        async def sample(_uuid):
            if outcome == "timeout":
                raise TimeoutError
            if outcome == "newer":
                desk.state.position = PositionSample(fake.position + 1, 2)
            return struct.pack("<HH", fake.position, int(outcome == "moving"))

        with patch.object(fake, "read_gatt_char", side_effect=sample) as read:
            if outcome == "busy":
                async with desk._lock:
                    await tick(hass, 301)
                read.assert_not_called()
            else:
                await tick(hass, 301)
                read.assert_awaited_once()
        assert c.idle_released == (outcome == "stationary")
        if outcome == "timeout":
            assert not desk.connected
            assert c._retry_cancel is not None
        elif outcome == "newer":
            assert desk.state.position.speed_raw == 2
        else:
            assert desk.connected == (outcome != "stationary")
        assert len(motion_writes(fake)) == before
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    "request_kind", ["read", "target", "memory", "missing", "invalid"]
)
async def test_quiet_restart_restores_without_radio(hass, request_kind):
    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake) as (lookup, connect):
        await start(hass, entry)
        old = hass.states.get(HEIGHT)
        assert old.attributes["last_measured_at"]
        before = len(motion_writes(fake))
        await hass.config_entries.async_unload(entry.entry_id)
        if request_kind in ("missing", "invalid"):
            data = dict(entry.data)
            snap = data.pop("idle_snapshot_v1")
            if request_kind == "invalid":
                data["idle_snapshot_v1"] = {**snap, "position": -1}
            hass.config_entries.async_update_entry(entry, data=data)
        fake.position += 500
        lookup.reset_mock()
        connect.reset_mock()
        await start(hass, entry)
        c = entry.runtime_data
        c.async_recover_from_advertisement(None, None)
        await tick(hass, 601)
        assert c.idle_released
        lookup.assert_not_called()
        connect.assert_not_called()
        restored = hass.states.get(HEIGHT)
        if request_kind in ("missing", "invalid"):
            assert restored.state == "unavailable"
        else:
            assert restored.state == old.state
            assert restored.attributes["stale"]
            assert (
                restored.attributes["last_measured_at"]
                == old.attributes["last_measured_at"]
            )
            assert hass.states.get("sensor.desk_stored_height_1").state != "unavailable"
        if request_kind in ("target", "memory"):
            with (
                patch.object(DeskClient, "move_to_cm") as target,
                patch.object(DeskClient, "move_to_memory") as memory,
            ):
                if request_kind == "target":
                    await c.async_move_to_cm(83)
                    target.assert_awaited_once()
                else:
                    await c.async_move_to_memory(0)
                    memory.assert_awaited_once()
        else:
            await hass.services.async_call(
                "button",
                "press",
                {"entity_id": "button.desk_refresh_readings"},
                blocking=True,
            )
        assert connect.call_count == 1
        assert len(motion_writes(fake)) == before
        new = hass.states.get(HEIGHT)
        assert not new.attributes["stale"]
        assert float(new.state) == float(old.state) + 5
        if request_kind == "read":
            assert new.attributes["offline_height_delta_cm"] == 5
        await hass.config_entries.async_unload(entry.entry_id)


async def test_quiet_manual_release_and_failed_refresh(hass):
    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake) as (lookup, _):
        await start(hass, entry)
        c = entry.runtime_data
        await c.async_read_now()
        await tick(hass, 301)
        lookup.return_value = None
        with pytest.raises(HomeAssistantError):
            await c.async_read_now()
        assert c.idle_released
        await switch(hass, "turn_off")
        with pytest.raises(HomeAssistantError):
            await c.async_read_now()
        await hass.config_entries.async_unload(entry.entry_id)


async def test_snapshot_rejects_bad_groups_and_ignores_motion(hass):
    from custom_components.ha_linak.snapshot import KEY, restore

    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake):
        await start(hass, entry)
        c = entry.runtime_data
        saved = entry.data[KEY]
        c.desk.state.position = PositionSample(fake.position + 200, 3)
        c._remember_idle()
        assert entry.data[KEY] == saved
        for changes in (
            {"address": "other"},
            {"position": 0xFFFF},
            {"reminders": [1]},
            {"memories": [0] * 5},
        ):
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, KEY: {**saved, **changes}}
            )
            assert restore(entry)[2] is None
        hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, KEY: {**saved, "memories": None, "reminders": None}},
        )
        state, groups, stamp = restore(entry)
        assert not groups
        assert stamp
        assert state.height_cm
        with patch.object(c, "async_refresh"):
            c.last_update_success = False
            with pytest.raises(HomeAssistantError):
                await c.async_read_now()
        await hass.config_entries.async_unload(entry.entry_id)


async def test_failed_wake_retries_if_owner_selected_continuous_mode(hass):
    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake):
        await start(hass, entry)
        c = entry.runtime_data
        await tick(hass, 301)
        before = len(motion_writes(fake))

        async def change_mode():
            assert c.waking
            await c.async_set_idle(False)
            raise TimeoutError

        with patch.object(c, "async_refresh", change_mode):
            with pytest.raises(HomeAssistantError):
                await c.async_move_to_cm(83)
        assert c._retry_cancel is not None
        await tick(hass, 31)
        assert c.desk.connected
        assert len(motion_writes(fake)) == before
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    "outcome", ["target", "memory", "read", "lost_again", "stop", "changed", "auth"]
)
async def test_idle_wake_retry_is_read_only_and_bounded(hass, outcome):
    from custom_components.ha_linak.client import DeskAuthenticationError, DeskLinkLost

    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake):
        await start(hass, entry)
        c = entry.runtime_data
        await tick(hass, 301)
        original = c.desk.refresh
        attempts = 0

        async def unstable(**kwargs):
            nonlocal attempts
            attempts += 1
            if outcome == "stop":
                await c.async_stop()
            if outcome == "auth":
                raise DeskAuthenticationError
            if attempts == 1 or outcome == "lost_again":
                raise DeskLinkLost
            state = await original(**kwargs)
            if outcome == "changed":
                state.offset_raw += 1
            return state

        with (
            patch.object(c.desk, "refresh", unstable),
            patch.object(c.desk, "move_to_cm") as target,
            patch.object(c.desk, "move_to_memory") as memory,
        ):
            if outcome == "read":
                await c.async_read_now()
            elif outcome == "target":
                await c.async_move_to_cm(83)
            elif outcome == "memory":
                await c.async_move_to_memory(0)
            else:
                with pytest.raises(HomeAssistantError):
                    await c.async_move_to_memory(0)
            assert target.await_count == int(outcome == "target")
            assert memory.await_count == int(outcome == "memory")
            assert attempts == (1 if outcome in ("auth", "stop") else 2)
            assert not c.waking
        await hass.config_entries.async_unload(entry.entry_id)


async def test_idle_wake_replaces_dropped_transport_before_one_preset(hass):
    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        c = entry.runtime_data
        await tick(hass, 301)
        original = fake.start_notify
        dropped = False

        async def subscribe(uuid, callback):
            nonlocal dropped
            if not dropped:
                dropped = True
                fake.is_connected = False
                connect.call_args.kwargs["disconnected_callback"](fake)
                await asyncio.sleep(0)
            await original(uuid, callback)

        with (
            patch.object(fake, "start_notify", subscribe),
            patch.object(c.desk, "move_to_memory") as move,
        ):
            await c.async_move_to_memory(0)
            move.assert_awaited_once()
            assert connect.call_count == 3
            assert c.desk.connected
            assert not motion_writes(fake)
        await hass.config_entries.async_unload(entry.entry_id)


async def test_idle_time_is_local_persistent_and_measured(hass):
    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        c = entry.runtime_data
        number = er.async_get(hass).async_get_entity_id(
            "number", DOMAIN, f"{ADDRESS}_idle_minutes"
        )
        assert float(hass.states.get(number).state) == 5

        async def change(minutes):
            await hass.services.async_call(
                "number",
                "set_value",
                {"entity_id": number, "value": minutes},
                blocking=True,
            )

        await change(15)
        timer = c._idle_cancel
        await change(15)
        assert c._idle_cancel is timer
        await tick(hass, 301)
        assert c.desk.connected
        await tick(hass, 901)
        assert c.idle_released
        await change(1)
        assert c.idle_released
        assert connect.call_count == 1
        await hass.config_entries.async_reload(entry.entry_id)
        c = entry.runtime_data
        assert c.idle_minutes == 1
        assert c.idle_released
        assert connect.call_count == 1
        await c.async_read_now()
        attrs = hass.states.get(CONNECTION).attributes
        assert attrs["waking"] is False
        assert attrs["last_wake_result"] == "ready"
        assert 0 <= attrs["last_connect_seconds"] <= attrs["last_wake_seconds"]
        await tick(hass, 61)
        assert c.idle_released
        for invalid in [0, 1.5, 121, float("nan")]:
            with pytest.raises(HomeAssistantError):
                c.set_idle_minutes(invalid)
        assert c.idle_minutes == 1
        assert not motion_writes(fake)
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("outcome", ["error", "running", "cancelled"])
async def test_active_scan_only_on_explicit_idle_wake(hass, outcome):
    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    done = asyncio.Event()

    async def sweep(hass, duration):
        assert duration == 8
        if outcome == "error":
            raise RuntimeError
        if outcome == "cancelled":
            await entry.runtime_data.async_stop()
        else:
            await done.wait()

    with (
        radio(fake) as (_, connect),
        patch(
            "homeassistant.components.bluetooth.async_request_active_scan",
            side_effect=sweep,
        ) as scan,
    ):
        await start(hass, entry)
        c = entry.runtime_data
        await tick(hass, 301)
        scan.assert_not_called()
        try:
            if outcome == "cancelled":
                with pytest.raises(HomeAssistantError):
                    await c.async_read_now()
                assert c.idle_released
                assert connect.call_count == 1
            else:
                async with asyncio.timeout(2):
                    await c.async_read_now()
                assert c.desk.connected
                await c.async_read_now()
            scan.assert_awaited_once()
            assert not motion_writes(fake)
        finally:
            done.set()
            await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("fails_again", [False, True])
async def test_idle_transport_timeout_retries_before_one_preset(hass, fails_again):
    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        c = entry.runtime_data
        await tick(hass, 301)

        path = SimpleNamespace(
            scanner=SimpleNamespace(source="local"),
            ble_device=SimpleNamespace(details={"props": {"Bonded": True}}),
        )

        async def unstable(*args, **kwargs):
            assert c.desk.allow_adapter_fallback
            assert c.desk.adapter == ("local" if connect.call_count == 2 else "auto")
            if connect.call_count == 2 or fails_again:
                raise TimeoutError
            return fake.reconnect(*args, **kwargs)

        connect.side_effect = unstable
        with (
            patch(
                "homeassistant.components.bluetooth.async_scanner_devices_by_address",
                return_value=[path],
            ),
            patch.object(c.desk, "move_to_memory") as move,
        ):
            if fails_again:
                with pytest.raises(HomeAssistantError):
                    await c.async_move_to_memory(0)
                move.assert_not_awaited()
            else:
                await c.async_move_to_memory(0)
                move.assert_awaited_once()
            assert connect.call_count == 3
            assert not motion_writes(fake)
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("residual", [False, True])
async def test_completed_move_rechecks_only_residual_speed(hass, residual):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake), patch(FAST, 0):
        await start(hass, entry)
        coordinator = entry.runtime_data
        samples = []

        async def sample(_uuid):
            moving = residual and not samples and fake.target_written.is_set()
            if fake.target_written.is_set():
                samples.append(fake.position)
            return struct.pack("<HH", fake.position, 784 if moving else 0)

        with patch.object(fake, "read_gatt_char", side_effect=sample):
            await coordinator.async_move_to_cm(83)
        assert samples == [fake.position] * (2 if residual else 1)
        assert coordinator.desk.state.position == PositionSample(fake.position, 0)
        assert coordinator.desk.last_control_result == "completed"
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("route", ["esphome", "local", "missing", "position_read"])
async def test_fixed_proxy_uses_direct_wake_before_one_retry(hass, route):
    """Retry a stalled proxy open without scanning unrelated adapters."""
    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake):
        await start(hass, entry)
        c = entry.runtime_data
        await tick(hass, 301)
        c.adapter = "fixed"

        class ProxyScanner:
            __module__ = "bleak_esphome.backend.scanner"
            source = "other" if route == "missing" else "fixed"

        scanner = (
            SimpleNamespace(source="fixed")
            if route in {"local", "position_read"}
            else ProxyScanner()
        )
        budgets = []
        original = c.desk.refresh

        async def stalled(**kwargs):
            budgets.append(c.desk.wake_connect_timeout)
            assert c.desk.adapter == "fixed"
            if len(budgets) == 1:
                c.desk._set_stage(
                    "position_read" if route == "position_read" else "connection"
                )
                raise TimeoutError
            return await original(**kwargs)

        with (
            patch(
                "homeassistant.components.bluetooth.async_scanner_devices_by_address",
                return_value=[SimpleNamespace(scanner=scanner)],
            ),
            patch(
                "homeassistant.components.bluetooth.async_request_active_scan"
            ) as scan,
            patch.object(c.desk, "refresh", stalled),
        ):
            await c.async_read_now()
            assert budgets == [6.5 if route == "esphome" else 9, None]
            assert scan.await_count == int(route != "esphome")
            assert "last_wake_retry_after_seconds" in c.last_wake
            await tick(hass, 301)
            await c.async_read_now()
            assert "last_wake_retry_after_seconds" not in c.last_wake
            assert not motion_writes(fake)
        await hass.config_entries.async_unload(entry.entry_id)


async def test_stalled_initial_read_discards_session_before_retry(hass):
    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        c = entry.runtime_data
        await tick(hass, 301)
        original = fake.read_gatt_char
        stalled = False

        async def read(uuid):
            nonlocal stalled
            if c.desk.stage == "position_read" and not stalled:
                stalled = True
                await asyncio.Event().wait()
            return await original(uuid)

        with (
            patch("custom_components.ha_linak.client.FIRST_WAKE_REFRESH_TIMEOUT", 0.3),
            patch.object(fake, "read_gatt_char", read),
            patch.object(c.desk, "move_to_memory") as move,
        ):
            await c.async_move_to_memory(0)
            assert stalled
            assert connect.call_count == 3
            move.assert_awaited_once()
            assert not motion_writes(fake)
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("inactive", [False, True])
async def test_wake_identity_timeout_precedes_any_activation_or_travel(hass, inactive):
    from custom_components.ha_linak.protocol import ReadCommand

    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        c = entry.runtime_data
        await tick(hass, 301)
        original = c.desk._query
        attempts = 0
        fake.activation = int(not inactive)

        async def query(command, *args, **kwargs):
            nonlocal attempts
            if command == ReadCommand.USER_ID:
                attempts += 1
                if attempts == 1:
                    assert not motion_writes(fake)
                    raise TimeoutError
            return await original(command, *args, **kwargs)

        with patch.object(c.desk, "_query", query):
            await c.async_move_to_memory(0)
            assert attempts == (4 if inactive else 2)
            assert connect.call_count == 3
            assert fake.activation == 1
            assert c.desk._active_for is None
            await c.async_move_to_cm(83)
            assert attempts == (5 if inactive else 3)
        await hass.config_entries.async_unload(entry.entry_id)


async def test_restart_without_advertisement_clears_motion_owner(hass):
    """A missing desk must not leave a pending move for a later read."""
    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake) as (lookup, connect):
        await start(hass, entry)
        await hass.config_entries.async_unload(entry.entry_id)
        await start(hass, entry)
        coordinator = entry.runtime_data
        connect.reset_mock()
        lookup.return_value = None
        with pytest.raises(HomeAssistantError):
            await coordinator.async_move_to_memory(0)
        connect.assert_not_called()
        assert coordinator.desk is None
        assert coordinator._motion_owner is None
        lookup.return_value = DEVICE
        await coordinator.async_read_now()
        assert coordinator.desk.connected
        assert not motion_writes(fake)
        await hass.config_entries.async_unload(entry.entry_id)


async def test_failed_identity_cannot_publish_or_store_wake_notifications(hass):
    from custom_components.ha_linak.protocol import HEIGHT_UUID, ReadCommand

    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake):
        await start(hass, entry)
        c = entry.runtime_data
        await tick(hass, 301)
        previous = c.data.position
        saved = dict(entry.data["idle_snapshot_v1"])
        original = c.desk._query
        attempts = 0

        async def query(command, *args, **kwargs):
            nonlocal attempts
            if command == ReadCommand.USER_ID:
                attempts += 1
                fake.callbacks[HEIGHT_UUID](
                    None, bytearray(struct.pack("<HH", 1900, 0))
                )
                assert c.data.position == previous
                assert entry.data["idle_snapshot_v1"] == saved
                raise TimeoutError
            return await original(command, *args, **kwargs)

        fake.position += 500
        with patch.object(c.desk, "_query", query):
            with pytest.raises(HomeAssistantError):
                await c.async_move_to_memory(0)
        assert attempts == 2
        assert c.data.position == previous
        assert entry.data["idle_snapshot_v1"] == saved
        assert not motion_writes(fake)
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("outcome", ["budget", "timeout", "twice", "rejected", "other"])
async def test_idle_wake_retries_only_timed_out_proxy_pairing(hass, outcome):
    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        c = entry.runtime_data
        await tick(hass, 301)
        if outcome == "other":
            fake.backend_id = "other"
        attempts = 0

        async def pair():
            nonlocal attempts
            attempts += 1
            assert not motion_writes(fake)
            if outcome == "rejected":
                raise BleakError("authentication rejected")
            if attempts == 1 and outcome == "budget":
                await asyncio.Event().wait()
            if attempts == 1 or outcome == "twice":
                raise TimeoutError

        with (
            patch("custom_components.ha_linak.client.FIRST_WAKE_REFRESH_TIMEOUT", 0.3),
            patch.object(fake, "pair", pair),
            patch.object(c.desk, "move_to_cm") as move,
        ):
            if outcome in ("budget", "timeout"):
                await c.async_move_to_cm(83)
                move.assert_awaited_once()
            else:
                with pytest.raises(HomeAssistantError):
                    await c.async_move_to_cm(83)
                move.assert_not_called()
            assert attempts == (1 if outcome in ("rejected", "other") else 2)
            assert connect.call_count == attempts + 1
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("failure", [BleakError("busy"), TimeoutError(), None])
async def test_proxy_timeout_requires_confirmed_disconnect_before_retry(hass, failure):
    fake = MotionBleak()
    entry = await add_entry(hass, idle_disconnect=True)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        c = entry.runtime_data
        await tick(hass, 301)
        with (
            patch.object(fake, "pair", side_effect=TimeoutError),
            patch.object(fake, "disconnect", side_effect=failure, return_value=None),
            patch.object(c.desk, "move_to_cm") as move,
            pytest.raises(HomeAssistantError),
        ):
            await c.async_move_to_cm(83)
        move.assert_not_called()
        assert connect.call_count == 2  # setup and one wake
        assert not motion_writes(fake)
        await hass.config_entries.async_unload(entry.entry_id)
