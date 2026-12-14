"""Real Home Assistant setup, entities and unload with a fake BLE transport."""

import pytest
from types import SimpleNamespace
from unittest.mock import patch
from bleak.backends.device import BLEDevice
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_ADDRESS
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_linak.client import (
    DeskAuthenticationError,
    DeskPairingAgentError,
    DeskPairingTimeout,
    DeskPairingUnsupported,
    DeskLinkLost,
)
from custom_components.ha_linak.const import DOMAIN
from custom_components.ha_linak.protocol import SERVICE_UUID
from test_client import FakeBleak

ADDRESS = "AA:BB:CC:DD:EE:FF"
DEVICE = BLEDevice(ADDRESS, "Desk", {})


@pytest.fixture(autouse=True)
def available_bluetooth_device():
    with patch(
        "custom_components.ha_linak.config_flow.bluetooth.async_ble_device_from_address",
        return_value=DEVICE,
    ):
        yield


@pytest.mark.parametrize("yaml_setup", [False, True])
async def test_component_setup_is_config_entry_only_without_bluetooth_io(
    hass, caplog, yaml_setup
):
    config = {DOMAIN: {}} if yaml_setup else {}
    with (
        patch("custom_components.ha_linak.client.establish_connection") as connect,
        patch(
            "custom_components.ha_linak.coordinator.bluetooth.async_ble_device_from_address"
        ) as lookup,
    ):
        assert await async_setup_component(hass, DOMAIN, config)
        await hass.async_block_till_done()
    connect.assert_not_called()
    lookup.assert_not_called()
    assert hass.config_entries.async_entries(DOMAIN) == []
    assert hass.services.has_service(DOMAIN, "read_protocol_inventory")
    issue = ir.async_get(hass).async_get_issue(
        "homeassistant", "config_entry_only_ha_linak"
    )
    if yaml_setup:
        assert issue is not None
        assert issue.translation_key == "config_entry_only"
        assert issue.issue_domain == DOMAIN
        assert issue.severity is ir.IssueSeverity.ERROR
        assert "does not support YAML setup" in caplog.text
    else:
        assert issue is None
        assert "does not support YAML setup" not in caplog.text


async def prepare_setup(hass, result):
    if result.get("step_id") == "name":
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
    return result


async def guide_to_range(hass, result):
    result = await prepare_setup(hass, result)
    if result.get("step_id") == "height":
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"height_correct": True}
        )
    for _ in range(3):
        if result["type"] != "progress":
            break
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
    return result


async def finish_progress(hass, result):
    assert result["type"] == "progress"
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    result = await guide_to_range(hass, result)
    if result["type"] == "form" and result["step_id"] == "finish":
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"minimum_height": 70, "maximum_height": 125}
        )
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
        result = await guide_to_range(hass, result)
    return result


async def test_setup_reads_centimeters_and_unload_disconnects(hass):
    fake = FakeBleak()

    async def connect(*args, **kwargs):
        return fake.reconnect()

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test desk",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS},
    )
    entry.add_to_hass(hass)
    with (
        patch(
            "custom_components.ha_linak.coordinator.bluetooth.async_ble_device_from_address",
            return_value=DEVICE,
        ) as lookup,
        patch(
            "custom_components.ha_linak.client.establish_connection",
            side_effect=connect,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.runtime_data.data.height_cm == 82.38
        states = hass.states.async_all("sensor")
        assert len(states) == 14
        assert any(
            s.state == "82" and s.attributes.get("unit_of_measurement") == "cm"
            for s in states
        )
        assert not hass.states.async_all("cover")
        lookup.return_value = None
        fake.is_connected = False
        entry.runtime_data.desk._disconnected(fake)
        await hass.async_block_till_done(wait_background_tasks=True)
        for state in states:
            offline = hass.states.get(state.entity_id)
            if "stale" in state.attributes and state.state not in (
                "unknown",
                "unavailable",
            ):
                assert offline.state == state.state
                assert offline.attributes["stale"] is True
            elif state.entity_id.endswith("_operation"):
                assert offline.state == "idle"
            else:
                assert offline.state == "unavailable"
        lookup.return_value = DEVICE
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        assert entry.runtime_data.last_update_success
        assert not hass.states.get("sensor.test_desk_height").attributes["stale"]
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert not fake.is_connected


async def test_config_flow_tests_connection_and_prevents_duplicates(hass):
    fake = FakeBleak()
    info = SimpleNamespace(
        address=ADDRESS,
        name="Desk",
        device=DEVICE,
        service_uuids=[SERVICE_UUID],
        connectable=True,
    )

    async def connect(*args, **kwargs):
        return fake.reconnect()

    with (
        patch(
            "custom_components.ha_linak.config_flow.bluetooth.async_discovered_service_info",
            return_value=[info],
        ),
        patch(
            "custom_components.ha_linak.client.establish_connection",
            side_effect=connect,
        ),
        patch("custom_components.ha_linak.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        assert result["type"] == "form"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_ADDRESS: ADDRESS}
        )
        result = await finish_progress(hass, result)
        assert result["type"] == "create_entry", result
        assert result["data"] == {CONF_ADDRESS: ADDRESS, "name": "Desk"}
        from custom_components.ha_linak.setup_session import take_session

        session = take_session(hass, ADDRESS)
        assert session is not None
        await session.disconnect()
        assert not fake.is_connected
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "bluetooth"}, data=info
        )
        assert result["type"] == "abort"
        assert result["reason"] == "already_configured"


async def test_no_devices_has_clear_abort(hass):
    with patch(
        "custom_components.ha_linak.config_flow.bluetooth.async_discovered_service_info",
        return_value=[],
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
    assert result["reason"] == "no_devices_found"


async def test_failed_validation_returns_form_and_closes_link(hass):
    fake = FakeBleak()
    fake.fail_command = 0x80
    info = SimpleNamespace(
        address=ADDRESS,
        name="Desk",
        device=DEVICE,
        service_uuids=[SERVICE_UUID],
        connectable=True,
    )

    async def connect(*args, **kwargs):
        return fake.reconnect()

    with (
        patch(
            "custom_components.ha_linak.config_flow.bluetooth.async_discovered_service_info",
            return_value=[info],
        ),
        patch(
            "custom_components.ha_linak.client.establish_connection",
            side_effect=connect,
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_ADDRESS: ADDRESS}
        )
        result = await finish_progress(hass, result)
    assert result["type"] == "form"
    assert result["step_id"] == "retry"
    assert result["errors"] == {"base": "cannot_connect"}
    assert not fake.is_connected


async def test_diagnostics_do_not_contain_device_identifiers(hass):
    from custom_components.ha_linak.diagnostics import (
        async_get_config_entry_diagnostics,
    )
    from custom_components.ha_linak.client import DeskState
    from custom_components.ha_linak.operation import OperationStatus
    import json

    entry = MockConfigEntry(
        domain=DOMAIN, title="Private location", data={CONF_ADDRESS: ADDRESS}
    )
    entry.runtime_data = SimpleNamespace(
        desk=None,
        last_update_success=False,
        data=DeskState(),
        signal_strength=None,
        bluetooth_backend=None,
        operation=OperationStatus(),
        last_operation=None,
        connection_wanted=True,
        recovery_diagnostics={
            "attempts": 2,
            "consecutive_failures": 1,
            "next_retry_seconds": 30.0,
        },
    )
    result = await async_get_config_entry_diagnostics(hass, entry)
    serialized = json.dumps(result)
    assert ADDRESS not in serialized
    assert "Private location" not in serialized
    assert result["recovery"] == entry.runtime_data.recovery_diagnostics


@pytest.mark.parametrize(
    "failure,error",
    [
        (TimeoutError, "timeout"),
        (ValueError, "unsupported_device"),
        (RuntimeError, "unknown"),
        (DeskAuthenticationError, "authentication_failed"),
        (DeskPairingAgentError, "pairing_agent_unavailable"),
        (DeskPairingTimeout, "pairing_timeout"),
        (DeskPairingUnsupported, "pairing_unsupported"),
        (DeskLinkLost, "connection_lost"),
    ],
)
async def test_validation_errors_show_retry_and_allow_a_new_attempt(
    hass, failure, error
):
    from unittest.mock import AsyncMock

    info = SimpleNamespace(
        address=ADDRESS,
        name="Desk",
        device=DEVICE,
        service_uuids=[SERVICE_UUID],
        connectable=True,
    )
    fake = FakeBleak()
    connect = AsyncMock(side_effect=fake.reconnect)
    with (
        patch(
            "custom_components.ha_linak.config_flow.bluetooth.async_discovered_service_info",
            return_value=[info],
        ),
        patch("custom_components.ha_linak.client.establish_connection", connect),
        patch(
            "custom_components.ha_linak.config_flow.DeskClient.refresh",
            side_effect=failure,
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_ADDRESS: ADDRESS}
        )
        result = await finish_progress(hass, result)
        assert result["step_id"] == "retry"
        assert result["errors"] == {"base": error}
    with (
        patch("custom_components.ha_linak.client.establish_connection", connect),
        patch("custom_components.ha_linak.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        result = await finish_progress(hass, result)
        assert result["type"] == "create_entry", result
        await hass.async_block_till_done()


async def test_progress_revisit_does_not_start_second_connection_and_abort_cleans_up(
    hass,
):
    import asyncio
    from unittest.mock import AsyncMock

    started = asyncio.Event()
    fake = FakeBleak()
    info = SimpleNamespace(
        address=ADDRESS,
        name="Desk",
        device=DEVICE,
        service_uuids=[SERVICE_UUID],
        connectable=True,
    )

    async def subscribe(*args):
        started.set()
        await asyncio.Future()

    fake.start_notify = subscribe
    connect = AsyncMock(side_effect=fake.reconnect)
    with (
        patch(
            "custom_components.ha_linak.config_flow.bluetooth.async_discovered_service_info",
            return_value=[info],
        ),
        patch("custom_components.ha_linak.client.establish_connection", connect),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_ADDRESS: ADDRESS}
        )
        assert result["type"] == "progress"
        await started.wait()
        again = await hass.config_entries.flow.async_configure(result["flow_id"])
        assert again["type"] == "progress"
        connect.assert_awaited_once()
        hass.config_entries.flow.async_abort(result["flow_id"])
        await asyncio.wait_for(fake.disconnected.wait(), timeout=1)
        await hass.async_block_till_done()
        assert not fake.is_connected
        assert not hass.config_entries.async_entries(DOMAIN)


async def test_passive_discovery_is_rejected_without_connecting(hass):
    info = SimpleNamespace(
        address=ADDRESS,
        name="Desk",
        device=DEVICE,
        service_uuids=[SERVICE_UUID],
        connectable=False,
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "bluetooth"}, data=info
    )
    assert result["type"] == "abort"
    assert result["reason"] == "not_connectable"


async def test_discovery_requires_confirmation_before_connection(hass):
    from unittest.mock import AsyncMock

    info = SimpleNamespace(
        address=ADDRESS,
        name="Desk",
        device=BLEDevice(ADDRESS, "Stale", {}),
        service_uuids=[SERVICE_UUID],
        connectable=True,
    )
    fake = FakeBleak()
    connect = AsyncMock(side_effect=fake.reconnect)
    with (
        patch("custom_components.ha_linak.client.establish_connection", connect),
        patch("custom_components.ha_linak.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "bluetooth"}, data=info
        )
        assert result["type"] == "form"
        assert hass.config_entries.flow.async_get(result["flow_id"])["context"][
            "title_placeholders"
        ] == {"name": "Desk (EEFF)"}
        connect.assert_not_awaited()
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_ADDRESS: ADDRESS}
        )
        result = await finish_progress(hass, result)
        assert result["type"] == "create_entry", result
        assert connect.call_args.args[1] is DEVICE
        assert connect.call_args.kwargs["ble_device_callback"]() is DEVICE
        await hass.async_block_till_done()


async def test_device_disappearing_before_validation_gets_retry(hass):
    info = SimpleNamespace(
        address=ADDRESS,
        name="Desk",
        device=DEVICE,
        service_uuids=[SERVICE_UUID],
        connectable=True,
    )
    with (
        patch(
            "custom_components.ha_linak.config_flow.bluetooth.async_discovered_service_info",
            return_value=[info],
        ),
        patch(
            "custom_components.ha_linak.config_flow.bluetooth.async_ble_device_from_address",
            return_value=None,
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_ADDRESS: ADDRESS}
        )
        result = await finish_progress(hass, result)
        assert result["step_id"] == "retry"
        assert result["errors"] == {"base": "cannot_connect"}


async def test_hanging_initial_entry_setup_becomes_ha_setup_retry(hass):
    import asyncio
    from unittest.mock import AsyncMock
    from homeassistant.config_entries import ConfigEntryState

    fake = FakeBleak()

    async def subscribe(*args):
        await asyncio.Future()

    fake.start_notify = subscribe
    entry = MockConfigEntry(
        domain=DOMAIN, title="Desk", unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS}
    )
    entry.add_to_hass(hass)
    with (
        patch(
            "custom_components.ha_linak.client.establish_connection",
            AsyncMock(side_effect=fake.reconnect),
        ),
        patch("custom_components.ha_linak.client.IO_TIMEOUT", 0.01),
    ):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        assert entry.state is ConfigEntryState.SETUP_RETRY
        assert not fake.is_connected
        assert not hass.states.async_all("sensor")


def test_desk_name_ignores_the_address_home_assistant_uses_as_a_name():
    from custom_components.ha_linak.naming import desk_name

    assert desk_name(ADDRESS, ADDRESS.lower(), None, "Desk") == "Desk"
    assert desk_name(ADDRESS, ADDRESS, "") == "LINAK"


async def test_flow_title_uses_the_device_name_when_discovery_only_has_the_address(
    hass,
):
    fake = FakeBleak()
    info = SimpleNamespace(
        address=ADDRESS,
        name=ADDRESS,
        device=DEVICE,
        service_uuids=[SERVICE_UUID],
        connectable=True,
    )

    async def connect(*args, **kwargs):
        return fake.reconnect()

    with (
        patch(
            "custom_components.ha_linak.config_flow.bluetooth.async_discovered_service_info",
            return_value=[info],
        ),
        patch(
            "custom_components.ha_linak.client.establish_connection",
            side_effect=connect,
        ),
        patch("custom_components.ha_linak.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_ADDRESS: ADDRESS}
        )
        result = await finish_progress(hass, result)
        assert result["type"] == "create_entry", result
        assert result["title"] == "Desk"


async def test_setup_replaces_a_title_saved_as_the_address(hass):
    fake = FakeBleak()

    async def connect(*args, **kwargs):
        return fake.reconnect()

    entry = MockConfigEntry(
        domain=DOMAIN,
        title=ADDRESS,
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS},
    )
    entry.add_to_hass(hass)
    with (
        patch(
            "custom_components.ha_linak.coordinator.bluetooth.async_ble_device_from_address",
            return_value=DEVICE,
        ),
        patch(
            "custom_components.ha_linak.client.establish_connection",
            side_effect=connect,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.title == "Desk"
        assert entry.runtime_data.name == "Desk"
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_setup_keeps_a_title_the_user_chose(hass):
    fake = FakeBleak()

    async def connect(*args, **kwargs):
        return fake.reconnect()

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Standing desk",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS},
    )
    entry.add_to_hass(hass)
    with (
        patch(
            "custom_components.ha_linak.coordinator.bluetooth.async_ble_device_from_address",
            return_value=DEVICE,
        ),
        patch(
            "custom_components.ha_linak.client.establish_connection",
            side_effect=connect,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.title == "Standing desk"
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_setup_uses_the_fallback_name_when_no_device_name_is_known(hass):
    fake = FakeBleak()

    async def connect(*args, **kwargs):
        return fake.reconnect()

    entry = MockConfigEntry(
        domain=DOMAIN,
        title=ADDRESS,
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS},
    )
    entry.add_to_hass(hass)
    with (
        patch(
            "custom_components.ha_linak.coordinator.bluetooth.async_ble_device_from_address",
            return_value=BLEDevice(ADDRESS, ADDRESS, {}),
        ),
        patch(
            "custom_components.ha_linak.client.establish_connection",
            side_effect=connect,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.title == "LINAK"
        assert entry.runtime_data.name == "LINAK"
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("phase", ["connection", "notifications"])
async def test_first_refresh_deadline_defers_setup_and_releases_resources(hass, phase):
    import asyncio
    from unittest.mock import AsyncMock
    from homeassistant.config_entries import ConfigEntryState

    fake = FakeBleak()
    original_subscribe = fake.start_notify
    cancelled = asyncio.Event()

    async def blocked(*args, **kwargs):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    connect = AsyncMock(
        side_effect=blocked if phase == "connection" else fake.reconnect
    )
    if phase == "notifications":
        fake.start_notify = blocked
    entry = MockConfigEntry(
        domain=DOMAIN, title="Desk", unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS}
    )
    entry.add_to_hass(hass)
    with (
        patch("custom_components.ha_linak.client.establish_connection", connect),
        patch("custom_components.ha_linak.FIRST_REFRESH_TIMEOUT", 0.02),
    ):
        assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert cancelled.is_set()
    connect.assert_awaited_once()
    assert entry.runtime_data.desk.client is None
    if phase == "notifications":
        assert not fake.is_connected
    assert not hass.states.async_all("sensor")
    assert not hass.states.async_all("number")

    from datetime import timedelta
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant.common import async_fire_time_changed

    fake.start_notify = original_subscribe
    with patch(
        "custom_components.ha_linak.client.establish_connection",
        side_effect=fake.reconnect,
    ):
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
        await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.desk.connected
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("initial_state", ["not_running", "starting"])
async def test_bootstrap_defers_radio_until_home_assistant_started(hass, initial_state):
    from homeassistant.core import CoreState
    from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
    from homeassistant.config_entries import ConfigEntryState
    from unittest.mock import AsyncMock

    entry = MockConfigEntry(
        domain=DOMAIN, title="Desk", unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS}
    )
    entry.add_to_hass(hass)
    fake = FakeBleak()
    connect = AsyncMock(return_value=fake)
    hass.set_state(CoreState[initial_state])
    with patch("custom_components.ha_linak.client.establish_connection", connect):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        assert entry.state is ConfigEntryState.SETUP_RETRY
        connect.assert_not_awaited()
        assert not hass.states.async_all("sensor")
        hass.set_state(CoreState.running)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    connect.assert_awaited_once()
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_first_refresh_allows_connector_and_subscriptions_separate_from_bootstrap(
    hass,
):
    import asyncio
    from unittest.mock import AsyncMock

    fake = FakeBleak()
    entered = asyncio.Event()
    release = asyncio.Event()

    async def connecting(*args, **kwargs):
        entered.set()
        await release.wait()
        return fake

    entry = MockConfigEntry(
        domain=DOMAIN, title="Desk", unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS}
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.ha_linak.client.establish_connection",
        AsyncMock(side_effect=connecting),
    ):
        setup = asyncio.create_task(hass.config_entries.async_setup(entry.entry_id))
        await entered.wait()
        # The overall post-start budget must exceed one connector attempt plus
        # subscriptions/reads; the old outer 20 s deadline cut off that attempt.
        from custom_components.ha_linak import FIRST_REFRESH_TIMEOUT
        from bleak_retry_connector import BLEAK_TIMEOUT

        assert FIRST_REFRESH_TIMEOUT > BLEAK_TIMEOUT
        release.set()
        assert await setup
    assert entry.runtime_data.desk.connected
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_unload_waiting_entry_removes_startup_retry(hass):
    from homeassistant.core import CoreState
    from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
    from unittest.mock import AsyncMock

    entry = MockConfigEntry(
        domain=DOMAIN, title="Desk", unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS}
    )
    entry.add_to_hass(hass)
    hass.set_state(CoreState.starting)
    connect = AsyncMock()
    with patch("custom_components.ha_linak.client.establish_connection", connect):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        assert await hass.config_entries.async_unload(entry.entry_id)
        hass.set_state(CoreState.running)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
        await hass.async_block_till_done(wait_background_tasks=True)
    connect.assert_not_awaited()
