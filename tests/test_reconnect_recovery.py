"""Recovery through real HA lifecycle with synthetic radio and no panel writes."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState, SOURCE_BLUETOOTH
from homeassistant.core import CoreState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_fire_time_changed

from test_connection_ownership import (
    CONNECTION,
    HEIGHT,
    add_entry,
    motion_writes,
    radio,
    start,
    tick,
)
from test_native_controls import ADDRESS, DEVICE, MotionBleak

from custom_components.ha_linak.const import DOMAIN


@pytest.mark.parametrize("release", [False, True])
async def test_registered_desk_loads_while_its_connection_is_stalled(hass, release):
    """The entry and diagnostics are ready before the first radio result."""
    entry = await add_entry(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, ADDRESS)},
        name="Desk",
        model="DPG1C",
        sw_version="1.2.3",
    )
    fake = MotionBleak()
    connecting, cancelled = asyncio.Event(), asyncio.Event()

    async def stall(*_args, **_kwargs):
        try:
            connecting.set()
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    with radio(fake) as (_, connect):
        connect.side_effect = stall
        async with asyncio.timeout(2):
            await start(hass, entry)
            await connecting.wait()
        assert entry.state is ConfigEntryState.LOADED
        assert hass.states.get(CONNECTION).state == "off"
        assert hass.states.get(HEIGHT).state == "unavailable"
        assert hass.states.get("number.desk_target_height").state == "unavailable"
        registered = dr.async_get(hass).async_get(device.id)
        assert registered is not None
        assert registered.model == "DPG1C"
        assert registered.sw_version == "1.2.3"
        assert not entry.runtime_data.last_update_success
        connect.assert_awaited_once()
        if release:
            await entry.runtime_data.async_set_connection_wanted(False)
            assert cancelled.is_set()
            await tick(hass)
            connect.assert_awaited_once()
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert cancelled.is_set()
        assert dr.async_get(hass).async_get(device.id) is not None
        assert motion_writes(fake) == []


async def test_registered_desk_gets_fresh_height_after_offline_start(hass):
    entry = await add_entry(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, ADDRESS)}, name="Desk"
    )
    fake = MotionBleak()
    with radio(fake) as (lookup, connect):
        lookup.return_value = None
        await start(hass, entry)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert entry.state is ConfigEntryState.LOADED
        assert hass.states.get(CONNECTION).state == "off"
        assert "not reachable" in str(entry.runtime_data.last_exception)
        connect.assert_not_called()

        lookup.return_value = DEVICE
        entry.runtime_data.async_recover_from_advertisement(None, None)
        await hass.async_block_till_done(wait_background_tasks=True)
        connect.assert_awaited_once()
        assert hass.states.get(CONNECTION).state == "on"
        assert hass.states.get(HEIGHT).state == "82"
        assert motion_writes(fake) == []
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_live_link_survives_missing_discovery_metadata(hass):
    """A quiet connected peripheral must not need to advertise to stay connected."""
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake) as (lookup, connect):
        await start(hass, entry)
        lookup.reset_mock()
        lookup.return_value = None
        await entry.runtime_data.async_refresh()
        assert entry.runtime_data.last_update_success
        assert fake.is_connected
        assert hass.states.get(HEIGHT).state == "82"
        assert entry.runtime_data.data.height_cm == 82.38
        lookup.assert_not_called()
        assert connect.call_count == 1
        assert motion_writes(fake) == []
        await hass.config_entries.async_unload(entry.entry_id)


async def test_link_loss_requests_recovery_without_waiting_for_poll(hass):
    """An established entry restores reads after a drop without a clock advance."""
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        desk = entry.runtime_data.desk
        replacement = MotionBleak()
        connect.side_effect = replacement.reconnect
        fake.is_connected = False
        desk._disconnected(fake)
        desk._disconnected(fake)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert connect.call_count == 2
        assert desk.connected
        assert desk.client is replacement
        assert hass.states.get(CONNECTION).state == "on"
        assert motion_writes(fake) == []
        await hass.config_entries.async_unload(entry.entry_id)


async def test_advertisement_recovers_disconnected_desk_with_stale_height(hass):
    """A detected desk can recover immediately after a failed link recovery."""
    fake = MotionBleak()
    entry = await add_entry(hass)
    with (
        radio(fake) as (lookup, connect),
        patch(
            "custom_components.ha_linak.bluetooth.async_register_callback"
        ) as register,
    ):
        await start(hass, entry)
        callback = register.call_args.args[1]
        assert register.call_args.args[2] == {"address": ADDRESS, "connectable": True}
        callback(None, None)
        connect.assert_awaited_once()

        lookup.return_value = None
        fake.is_connected = False
        entry.runtime_data.desk._disconnected(fake)
        await hass.async_block_till_done(wait_background_tasks=True)
        height = hass.states.get(HEIGHT)
        assert height.state == "82"
        assert height.attributes["stale"] is True
        assert hass.states.get(CONNECTION).state == "off"
        assert hass.states.get("number.desk_target_height").state == "unavailable"

        lookup.return_value = DEVICE
        callback(None, None)
        callback(None, None)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert connect.await_count == 2
        assert hass.states.get(HEIGHT).attributes["stale"] is False
        assert hass.states.get(CONNECTION).state == "on"
        assert motion_writes(fake) == []

        await entry.runtime_data.async_set_connection_wanted(False)
        callback(None, None)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert connect.await_count == 2
        assert await hass.config_entries.async_unload(entry.entry_id)
        register.return_value.assert_called_once()


async def test_release_cancels_a_queued_recovery(hass):
    """An owner's release wins even before the reconnect coroutine begins."""
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        coordinator = entry.runtime_data
        fake.is_connected = False
        coordinator.desk._disconnected(fake)
        await coordinator.async_set_connection_wanted(False)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert connect.call_count == 1
        assert not coordinator.desk.connected
        assert motion_writes(fake) == []

        await coordinator.async_set_connection_wanted(True)
        connect.assert_awaited()
        assert connect.call_count == 2
        replacement = MotionBleak()
        connect.side_effect = replacement.reconnect
        fake.is_connected = False
        coordinator.desk._disconnected(fake)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert connect.call_count == 3
        assert coordinator.desk.client is replacement
        await hass.config_entries.async_unload(entry.entry_id)


async def test_unload_cancels_a_queued_recovery(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        coordinator = entry.runtime_data
        fake.is_connected = False
        coordinator.desk._disconnected(fake)
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert connect.call_count == 1
        assert not fake.is_connected


async def test_shutdown_suppresses_a_queued_recovery(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        fake.is_connected = False
        entry.runtime_data.desk._disconnected(fake)
        hass.set_state(CoreState.stopping)
        try:
            await hass.async_block_till_done(wait_background_tasks=True)
            assert connect.call_count == 1
            assert not fake.is_connected
        finally:
            hass.set_state(CoreState.running)
            await hass.config_entries.async_unload(entry.entry_id)


async def test_unload_drains_an_in_progress_reconnect(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    entered, cancelled = asyncio.Event(), asyncio.Event()

    async def blocked_connect(*args, **kwargs):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    with radio(fake) as (_, connect):
        await start(hass, entry)
        connect.side_effect = blocked_connect
        coordinator = entry.runtime_data
        fake.is_connected = False
        coordinator.desk._disconnected(fake)
        await asyncio.wait_for(entered.wait(), 1)
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert cancelled.is_set()
        assert coordinator._recovery_task is None
        assert connect.call_count == 2
        assert not fake.is_connected


async def test_unload_owns_reconnect_during_ha_debounce_cooldown(hass):
    """A second outage must not leave a delayed HA refresh outside our task."""
    fake = MotionBleak()
    entry = await add_entry(hass)
    entered, cancelled, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    replacement = MotionBleak()
    replacement.is_connected = False

    async def blocked_connect(*args, **kwargs):
        entered.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return replacement.reconnect()

    with radio(fake) as (_, connect):
        await start(hass, entry)
        coordinator = entry.runtime_data
        first_replacement = MotionBleak()
        connect.side_effect = first_replacement.reconnect
        fake.is_connected = False
        coordinator.desk._disconnected(fake)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert coordinator.desk.connected
        # Prime HA's real debounce cooldown, including when recovery bypasses it.
        await coordinator.async_request_refresh()
        connect.side_effect = blocked_connect
        first_replacement.is_connected = False
        coordinator.desk._disconnected(first_replacement)
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
        try:
            await asyncio.wait_for(entered.wait(), 1)
            await hass.config_entries.async_unload(entry.entry_id)
            assert cancelled.is_set()
            assert coordinator._recovery_task is None
            assert not replacement.is_connected
        finally:
            release.set()
            await hass.async_block_till_done(wait_background_tasks=True)
            await coordinator.desk.disconnect()


async def test_separate_outages_each_get_one_recovery(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        for attempt in range(2):
            old = entry.runtime_data.desk.client
            replacement = MotionBleak()
            connect.side_effect = replacement.reconnect
            old.is_connected = False
            entry.runtime_data.desk._disconnected(old)
            await hass.async_block_till_done(wait_background_tasks=True)
            assert entry.runtime_data.desk.client is replacement
            assert entry.runtime_data.desk.connected
            assert connect.call_count == attempt + 2
            assert motion_writes(replacement) == []
        await hass.config_entries.async_unload(entry.entry_id)


async def test_lost_link_reselects_after_stall_then_restores_full_budget(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    replacement = MotionBleak()
    cancelled = asyncio.Event()

    async def stalled(*_args, **_kwargs):
        assert coordinator.desk.adapter == "local"
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    async def slower_reconnect(*args, **kwargs):
        assert coordinator.desk.adapter == "auto"
        await asyncio.sleep(0.08)
        return replacement.reconnect(*args, **kwargs)

    with (
        radio(fake) as (_, connect),
        patch("custom_components.ha_linak.client.FIRST_RECONNECT_TIMEOUT", 0.04),
    ):
        await start(hass, entry)
        coordinator = entry.runtime_data
        path = SimpleNamespace(
            scanner=SimpleNamespace(source="local"),
            ble_device=SimpleNamespace(details={"props": {"Bonded": True}}),
        )
        connect.side_effect = stalled
        with patch(
            "homeassistant.components.bluetooth.async_scanner_devices_by_address",
            return_value=[path],
        ):
            fake.is_connected = False
            coordinator.desk._disconnected(fake)
            await hass.async_block_till_done(wait_background_tasks=True)
            assert cancelled.is_set()
            assert 0 < coordinator.recovery_diagnostics["next_retry_seconds"] <= 1
            assert hass.states.get(HEIGHT).attributes["stale"] is True
            connect.side_effect = slower_reconnect
            await tick(hass, 2)
            await hass.async_block_till_done(wait_background_tasks=True)
        assert connect.await_count == 3
        assert hass.states.get(CONNECTION).state == "on"
        assert hass.states.get(HEIGHT).attributes["stale"] is False
        assert coordinator.recovery_diagnostics["consecutive_failures"] == 0
        assert motion_writes(replacement) == []
        await hass.config_entries.async_unload(entry.entry_id)


async def test_failed_recovery_does_not_start_a_retry_loop(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        connect.side_effect = ConnectionError("synthetic unavailable desk")
        fake.is_connected = False
        entry.runtime_data.desk._disconnected(fake)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert connect.call_count == 2
        await tick(hass, 2)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert connect.call_count == 3
        assert 29 < entry.runtime_data.recovery_diagnostics["next_retry_seconds"] <= 30
        assert not entry.runtime_data.last_update_success
        assert hass.states.get(CONNECTION).state == "off"
        assert motion_writes(fake) == []
        await hass.config_entries.async_unload(entry.entry_id)


async def test_missing_device_recovers_on_explicit_refresh_without_replaying_controls(
    hass,
):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake) as (lookup, connect):
        await start(hass, entry)
        lookup.return_value = None
        fake.is_connected = False
        entry.runtime_data.desk._disconnected(fake)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert connect.call_count == 1
        assert hass.states.get(HEIGHT).state == "82"
        assert hass.states.get(HEIGHT).attributes["stale"] is True
        replacement = MotionBleak()
        connect.side_effect = replacement.reconnect
        lookup.return_value = DEVICE
        await entry.runtime_data.async_refresh()
        assert entry.runtime_data.desk.connected
        assert connect.call_count == 2
        assert motion_writes(replacement) == []
        await hass.config_entries.async_unload(entry.entry_id)


async def test_discovery_accelerates_failed_startup_through_ha(hass):
    """HA already retries a configured entry when Bluetooth discovers it again."""
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake) as (lookup, connect):
        lookup.return_value = None
        assert not await hass.config_entries.async_setup(entry.entry_id)
        assert entry.state is ConfigEntryState.SETUP_RETRY
        lookup.return_value = DEVICE
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_BLUETOOTH},
            data=SimpleNamespace(address=ADDRESS),
        )
        assert result["reason"] == "already_configured"
        await hass.async_block_till_done(wait_background_tasks=True)
        assert entry.state is ConfigEntryState.LOADED
        assert connect.call_count == 1
        assert motion_writes(fake) == []
        await hass.config_entries.async_unload(entry.entry_id)


async def test_recovery_waits_for_motion_cleanup_and_never_resumes_target(hass):
    fake = MotionBleak()
    fake.stall = True
    entry = await add_entry(hass)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        replacement = MotionBleak()
        connect.side_effect = replacement.reconnect
        coordinator = entry.runtime_data
        moving = asyncio.create_task(coordinator.async_move_to_cm(83))
        await fake.target_written.wait()
        fake.is_connected = False
        coordinator.desk._disconnected(fake)
        with pytest.raises(HomeAssistantError):
            await moving
        await hass.async_block_till_done(wait_background_tasks=True)
        assert coordinator.desk.connected
        assert coordinator.desk.client is replacement
        assert connect.call_count == 2
        assert motion_writes(replacement) == []
        await hass.config_entries.async_unload(entry.entry_id)


async def test_simultaneous_recovery_requests_share_one_attempt(hass):
    """Two triggers in one loop turn must not start competing BLE sessions."""
    entry = await add_entry(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, ADDRESS)}, name="Desk"
    )
    fake = MotionBleak()
    with radio(fake) as (lookup, connect):
        lookup.return_value = None
        await start(hass, entry)
        await hass.async_block_till_done(wait_background_tasks=True)
        coordinator = entry.runtime_data
        assert coordinator.recovery_diagnostics["attempts"] == 1

        lookup.return_value = DEVICE
        coordinator.async_start_background_connection(entry)
        coordinator.async_start_background_connection(entry)
        await hass.async_block_till_done(wait_background_tasks=True)
        await tick(hass, 31)
        await hass.async_block_till_done(wait_background_tasks=True)

        assert coordinator.recovery_diagnostics["attempts"] == 2
        assert coordinator.recovery_diagnostics["next_retry_seconds"] is None
        connect.assert_awaited_once()
        assert hass.states.get(CONNECTION).state == "on"
        assert motion_writes(fake) == []
        await hass.config_entries.async_unload(entry.entry_id)


async def test_failed_connection_recovers_on_timer_without_an_advertisement(hass):
    """An offline registered desk does not require another discovery callback."""
    entry = await add_entry(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, ADDRESS)}, name="Desk"
    )
    fake = MotionBleak()
    with radio(fake) as (lookup, connect):
        lookup.return_value = None
        await start(hass, entry)
        await hass.async_block_till_done(wait_background_tasks=True)
        coordinator = entry.runtime_data
        assert coordinator.recovery_diagnostics["attempts"] == 1
        assert coordinator.recovery_diagnostics["consecutive_failures"] == 1
        await tick(hass, 29)
        connect.assert_not_called()
        lookup.return_value = DEVICE
        await tick(hass, 31)
        await hass.async_block_till_done(wait_background_tasks=True)
        connect.assert_awaited_once()
        assert hass.states.get(CONNECTION).state == "on"
        assert coordinator.recovery_diagnostics == {
            "attempts": 2,
            "consecutive_failures": 0,
            "next_retry_seconds": None,
        }
        assert motion_writes(fake) == []
        await hass.config_entries.async_unload(entry.entry_id)


async def test_connection_retry_backoff_is_capped_and_does_not_poll_a_live_link(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake) as (_, connect):
        await start(hass, entry)
        connect.side_effect = ConnectionError("synthetic unavailable desk")
        fake.is_connected = False
        coordinator = entry.runtime_data
        coordinator.desk._disconnected(fake)
        await hass.async_block_till_done(wait_background_tasks=True)
        for index, delay in enumerate((1, 30, 60, 120, 300, 300), 1):
            info = coordinator.recovery_diagnostics
            assert info["consecutive_failures"] == index
            assert delay - 1 < info["next_retry_seconds"] <= delay
            before = connect.call_count
            await tick(hass, delay - 1)
            assert connect.call_count == before
            await tick(hass, delay + 1)
            await hass.async_block_till_done(wait_background_tasks=True)
            assert connect.call_count == before + 1
        replacement = MotionBleak()
        connect.side_effect = replacement.reconnect
        await tick(hass, 301)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert coordinator.recovery_diagnostics["consecutive_failures"] == 0
        before = connect.call_count
        replacement.writes.clear()
        await tick(hass, 900)
        assert connect.call_count == before
        assert replacement.writes == []
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("ending", ["release", "unload", "shutdown"])
async def test_pending_connection_retry_is_suppressed_by_owner_or_lifecycle(
    hass, ending
):
    entry = await add_entry(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, ADDRESS)}, name="Desk"
    )
    fake = MotionBleak()
    with radio(fake) as (lookup, connect):
        lookup.return_value = None
        await start(hass, entry)
        await hass.async_block_till_done(wait_background_tasks=True)
        coordinator = entry.runtime_data
        assert coordinator.recovery_diagnostics["next_retry_seconds"] is not None
        if ending == "release":
            await coordinator.async_set_connection_wanted(False)
        elif ending == "unload":
            await hass.config_entries.async_unload(entry.entry_id)
        else:
            hass.set_state(CoreState.stopping)
        before = lookup.call_count
        await tick(hass, 600)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert lookup.call_count == before
        connect.assert_not_called()
        assert coordinator.recovery_diagnostics["next_retry_seconds"] is None
        if ending != "unload":
            await hass.config_entries.async_unload(entry.entry_id)


async def test_failed_explicit_takeback_retries_without_replaying_a_control(hass):
    fake = MotionBleak()
    entry = await add_entry(hass)
    with radio(fake) as (lookup, connect):
        await start(hass, entry)
        coordinator = entry.runtime_data
        await coordinator.async_set_connection_wanted(False)
        lookup.return_value = None
        with pytest.raises(HomeAssistantError):
            await coordinator.async_set_connection_wanted(True)
        assert coordinator.recovery_diagnostics["consecutive_failures"] == 1
        replacement = MotionBleak()
        lookup.return_value = DEVICE
        connect.side_effect = replacement.reconnect
        await tick(hass, 31)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert coordinator.desk.connected
        assert coordinator.recovery_diagnostics["next_retry_seconds"] is None
        assert motion_writes(replacement) == []
        await hass.config_entries.async_unload(entry.entry_id)
