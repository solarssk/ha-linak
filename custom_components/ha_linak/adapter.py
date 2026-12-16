"""Per-desk Bluetooth routing. Automatic selection stays with Home Assistant."""

from typing import Any

from bleak.exc import BleakError
from habluetooth.usage import HaBleakClientWithServiceCache

ADAPTER = "bluetooth_adapter"
AUTO = "auto"


def fixed_client(
    address: str, source: str, *, allow_fallback: bool = False
) -> type[HaBleakClientWithServiceCache]:
    """Keep manual routes fixed and let Auto fall back during slot allocation."""
    base = HaBleakClientWithServiceCache
    if not all(
        hasattr(base, hook)
        for hook in (
            "_async_get_best_available_backend_and_device",
            "_async_get_backend_for_ble_device",
        )
    ):
        raise BleakError("Fixed Bluetooth routing unavailable in this HA version")

    class RoutedClient(HaBleakClientWithServiceCache):
        def _async_get_best_available_backend_and_device(self, manager: Any) -> Any:
            for path in manager.async_scanner_devices_by_address(address, True):
                if path.scanner.source == source:
                    backend = self._async_get_backend_for_ble_device(
                        manager, path.scanner, path.ble_device
                    )
                    if backend is not None:
                        return backend
                    if not allow_fallback:
                        raise BleakError("Selected Bluetooth adapter has no free slot")
                    break
            if allow_fallback:
                return super()._async_get_best_available_backend_and_device(manager)
            raise BleakError("Selected Bluetooth adapter cannot see the desk")

    return RoutedClient
