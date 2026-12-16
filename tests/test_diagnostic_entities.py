"""Desk readings, opt-in Bluetooth details and connection failure semantics."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from bleak.backends import BleakBackend
from homeassistant.const import CONF_ADDRESS, EntityCategory
from homeassistant.helpers import entity_registry as er, device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_linak.const import DOMAIN
from custom_components.ha_linak.client import DeskState
from custom_components.ha_linak.coordinator import LinakCoordinator
from custom_components.ha_linak.binary_sensor import LinakConnectionSensor
from custom_components.ha_linak.diagnostics import async_get_config_entry_diagnostics
from custom_components.ha_linak.sensor import (
    LinakDiagnosticSensor,
    LinakOperationSensor,
    LinakSensor,
)
from test_client import FakeBleak
from test_integration import ADDRESS, DEVICE


@pytest.mark.parametrize("data", [None, DeskState()])
async def test_offline_sensor_has_no_value_without_a_cached_reading(hass, data):
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_ADDRESS: ADDRESS})
    coordinator = LinakCoordinator(hass, entry)
    coordinator.data = data
    coordinator.last_update_success = False
    coordinator.disconnected_reading_groups = frozenset({"memories"})
    sensor = LinakSensor(coordinator, "memory_1")

    assert sensor.native_value is None
    assert not sensor.available


async def test_categories_registry_identity_and_optional_diagnostics(hass):
    entry = MockConfigEntry(
        domain=DOMAIN, title="Desk", unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS}
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    memory = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{ADDRESS}_memory_1",
        config_entry=entry,
        entity_category=EntityCategory.DIAGNOSTIC,
    )
    registry.async_update_entity(memory.entity_id, name="My saved height")
    # Existing enabled entries override the default-disabled setting.
    signal = registry.async_get_or_create(
        "sensor", DOMAIN, f"{ADDRESS}_signal_strength", config_entry=entry
    )
    backend = registry.async_get_or_create(
        "sensor", DOMAIN, f"{ADDRESS}_bluetooth_backend", config_entry=entry
    )
    fake = FakeBleak()
    with (
        patch(
            "custom_components.ha_linak.coordinator.bluetooth.async_ble_device_from_address",
            return_value=DEVICE,
        ),
        patch(
            "custom_components.ha_linak.client.establish_connection",
            AsyncMock(return_value=fake),
        ),
        patch(
            "custom_components.ha_linak.coordinator.bluetooth.async_address_present",
            return_value=True,
        ),
        patch(
            "custom_components.ha_linak.coordinator.bluetooth.async_last_service_info",
            return_value=SimpleNamespace(
                rssi=-65, name="Private desk", address=ADDRESS, source="Private proxy"
            ),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        entries = er.async_entries_for_config_entry(registry, entry.entry_id)
        assert len(entries) == 36
        selects = [item for item in entries if item.domain == "select"]
        assert {item.unique_id for item in selects} == {
            f"{ADDRESS}_reminder_profile",
            f"{ADDRESS}_panel_unit_preference",
        }
        for select in selects:
            assert select.entity_category == EntityCategory.CONFIG
            assert select.disabled_by is None
        by_key = {
            item.unique_id.removeprefix(ADDRESS + "_"): item
            for item in entries
            if item.domain != "select"
        }
        for key in [
            "height",
            "memory_1",
            "memory_2",
            "memory_3",
            "memory_4",
            "reminder_profile",
            "reminder_1_sit",
            "reminder_3_stand",
        ]:
            assert by_key[key].entity_category is None
        assert registry.async_get(memory.entity_id).name == "My saved height"
        for key in [
            "target_height",
            "stop",
            "go_to_memory_1",
            "go_to_memory_4",
            "operation",
        ]:
            assert by_key[key].disabled_by is None
            assert by_key[key].entity_category is None
        # Keep connected is a configuration control the owner enables on purpose.
        assert by_key["keep_connected"].entity_category == EntityCategory.CONFIG
        assert by_key["keep_connected"].disabled_by is not None
        assert by_key["idle_disconnect"].entity_category == EntityCategory.CONFIG
        for key in ("reminder_1_sitting_time", "reminder_1_standard_time"):
            assert by_key[key].entity_category == EntityCategory.CONFIG
            assert by_key[key].disabled_by == er.RegistryEntryDisabler.INTEGRATION
            assert hass.states.get(by_key[key].entity_id) is None
        for profile in range(1, 4):
            for kind in ("sit", "stand"):
                item = by_key[f"reminder_{profile}_{kind}"]
                assert item.disabled_by is None
                assert hass.states.get(item.entity_id) is not None
            for kind in ("sitting", "standing"):
                item = by_key[f"reminder_{profile}_{kind}_time"]
                assert item.entity_category == EntityCategory.CONFIG
                assert item.disabled_by == er.RegistryEntryDisabler.INTEGRATION
                assert hass.states.get(item.entity_id) is None
        assert hass.states.get("switch.desk_keep_connected") is None
        assert (
            hass.states.get(by_key["reminder_profile"].entity_id).attributes["icon"]
            == "mdi:bell-outline"
        )
        for key in ["offset", "connection", "signal_strength", "bluetooth_backend"]:
            assert by_key[key].entity_category == EntityCategory.DIAGNOSTIC
        assert hass.states.get(signal.entity_id).state == "-65"
        assert (
            hass.states.get(signal.entity_id).attributes["unit_of_measurement"] == "dBm"
        )
        assert hass.states.get(backend.entity_id).state == "bleak_esphome"
        connected_id = by_key["connection"].entity_id
        assert hass.states.get(connected_id).state == "on"
        device = dr.async_get(hass).async_get(by_key["height"].device_id)
        assert (dr.CONNECTION_BLUETOOTH, dr.format_mac(ADDRESS)) in device.connections
        assert device.name == "Desk"
        result = await async_get_config_entry_diagnostics(hass, entry)
        assert result["bluetooth"] == {
            "signal_strength": -65,
            "signal_strength_source": "advertisement",
            "backend": "bleak_esphome",
        }
        serialized = json.dumps(result)
        assert ADDRESS not in serialized
        assert "Private" not in serialized
        # Connection goes off while RSSI remains valid from a present advertiser.
        fake.is_connected = False
        entry.runtime_data._changed()
        await hass.async_block_till_done()
        assert hass.states.get(connected_id).state == "off"
        assert hass.states.get(by_key["height"].entity_id).attributes["stale"] is True
        assert hass.states.get(by_key["operation"].entity_id).state == "idle"
        assert hass.states.get(signal.entity_id).state == "-65"
        assert hass.states.get(backend.entity_id).state == "unavailable"
        fake.is_connected = True
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(connected_id).state == "on"
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_optional_entities_start_disabled_but_connection_is_enabled(hass):
    entry = MockConfigEntry(
        domain=DOMAIN, title="Desk", unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS}
    )
    entry.add_to_hass(hass)
    with (
        patch(
            "custom_components.ha_linak.coordinator.bluetooth.async_ble_device_from_address",
            return_value=DEVICE,
        ),
        patch(
            "custom_components.ha_linak.client.establish_connection",
            AsyncMock(return_value=FakeBleak()),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        registry = er.async_get(hass)
        entries = er.async_entries_for_config_entry(registry, entry.entry_id)
        for key in ("signal_strength", "bluetooth_backend"):
            entity = next(
                item for item in entries if item.unique_id == f"{ADDRESS}_{key}"
            )
            assert entity.disabled_by == er.RegistryEntryDisabler.INTEGRATION
            assert hass.states.get(entity.entity_id) is None
        assert len(hass.states.async_all("binary_sensor")) == 1
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    "present,info,expected",
    [
        (False, SimpleNamespace(rssi=-50), None),
        (True, None, None),
        (True, SimpleNamespace(rssi=127), None),
        (True, SimpleNamespace(rssi=-76), -76),
    ],
)
async def test_rssi_requires_present_connectable_advertisement(
    hass, present, info, expected
):
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_ADDRESS: ADDRESS})
    coordinator = LinakCoordinator(hass, entry)
    sensor = LinakDiagnosticSensor(coordinator, "signal_strength")
    with (
        patch(
            "custom_components.ha_linak.coordinator.bluetooth.async_address_present",
            return_value=present,
        ) as presence,
        patch(
            "custom_components.ha_linak.coordinator.bluetooth.async_last_service_info",
            return_value=info,
        ),
    ):
        assert sensor.native_value == expected
        assert sensor.available == (expected is not None)
        presence.assert_called_with(hass, ADDRESS, connectable=True)


@pytest.mark.parametrize(
    "backend,connected,expected",
    [
        (BleakBackend.BLUEZ_DBUS, True, "bluez_dbus"),
        ("bleak_esphome", True, "bleak_esphome"),
        ("Private proxy name", True, "other"),
        ("bluez_dbus", False, None),
    ],
)
async def test_backend_is_active_category_not_adapter_identity(
    hass, backend, connected, expected
):
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_ADDRESS: ADDRESS})
    coordinator = LinakCoordinator(hass, entry)
    coordinator.desk = SimpleNamespace(
        client=SimpleNamespace(backend_id=backend, is_connected=connected)
    )
    sensor = LinakDiagnosticSensor(coordinator, "bluetooth_backend")
    assert sensor.native_value == expected
    assert sensor.available == (expected is not None)


async def test_no_session_has_no_backend_and_connection_is_off(hass):
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_ADDRESS: ADDRESS})
    coordinator = LinakCoordinator(hass, entry)
    assert coordinator.bluetooth_backend is None
    connection = LinakConnectionSensor(coordinator, "connection")
    assert connection.available
    assert not connection.is_on
    operation = LinakOperationSensor(coordinator, "operation")
    assert operation.available
    assert operation.native_value == "idle"
    assert operation.extra_state_attributes is None
    coordinator.desk = SimpleNamespace(client=None)
    assert coordinator.bluetooth_backend is None


async def test_rssi_expires_during_repeated_connection_failures_and_timer_unloads(hass):
    from datetime import timedelta
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant.common import async_fire_time_changed
    from homeassistant.helpers.update_coordinator import UpdateFailed

    entry = MockConfigEntry(
        domain=DOMAIN, title="Desk", unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS}
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    signal = registry.async_get_or_create(
        "sensor", DOMAIN, f"{ADDRESS}_signal_strength", config_entry=entry
    )
    fake = FakeBleak()
    with (
        patch(
            "custom_components.ha_linak.coordinator.bluetooth.async_ble_device_from_address",
            return_value=DEVICE,
        ),
        patch(
            "custom_components.ha_linak.client.establish_connection",
            AsyncMock(return_value=fake),
        ),
        patch(
            "custom_components.ha_linak.coordinator.bluetooth.async_address_present",
            return_value=True,
        ) as present,
        patch(
            "custom_components.ha_linak.coordinator.bluetooth.async_last_service_info",
            return_value=SimpleNamespace(rssi=-65),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coordinator = entry.runtime_data
        fake.is_connected = False
        coordinator._changed()
        await hass.async_block_till_done()
        assert hass.states.get(signal.entity_id).state == "-65"
        # Keep GATT attempts failing while HA's advertisement presence expires.
        present.return_value = False
        with patch.object(
            coordinator,
            "_async_update_data",
            AsyncMock(side_effect=UpdateFailed("offline")),
        ):
            await coordinator.async_refresh()
            await coordinator.async_refresh()
            await hass.async_block_till_done()
            assert hass.states.get(signal.entity_id).state == "-65"
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
            await hass.async_block_till_done()
            assert hass.states.get(signal.entity_id).state == "unavailable"
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        reads_after_unload = present.call_count
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=180))
        await hass.async_block_till_done()
        assert present.call_count == reads_after_unload
