"""Adapter selection must not silently route a desk over another radio."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from bleak.exc import BleakError

from custom_components.ha_linak.adapter import fixed_client


@pytest.mark.parametrize("route", ["ready", "full", "missing"])
def test_fixed_path(route):
    manager = Mock()
    other = SimpleNamespace(
        scanner=SimpleNamespace(source="other"), ble_device=object()
    )
    chosen = SimpleNamespace(
        scanner=SimpleNamespace(source="office"), ble_device=object()
    )
    manager.async_scanner_devices_by_address.return_value = (
        [other] if route == "missing" else [other, chosen]
    )
    client = fixed_client("desk", "office")
    backend = object()
    instance = Mock()
    instance._async_get_backend_for_ble_device.return_value = (
        backend if route == "ready" else None
    )
    select = client._async_get_best_available_backend_and_device
    if route == "ready":
        assert select(instance, manager) is backend
    else:
        with pytest.raises(BleakError):
            select(instance, manager)
    manager.async_scanner_devices_by_address.assert_called_once_with("desk", True)
    if route == "missing":
        instance._async_get_backend_for_ble_device.assert_not_called()
    else:
        instance._async_get_backend_for_ble_device.assert_called_once_with(
            manager, chosen.scanner, chosen.ble_device
        )


def test_missing_hook_fails_closed():
    with patch(
        "custom_components.ha_linak.adapter.HaBleakClientWithServiceCache", object
    ):
        with pytest.raises(BleakError, match="unavailable"):
            fixed_client("desk", "office")
