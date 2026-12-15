"""Native LINAK integration with explicitly configured movement controls."""

import asyncio

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth.match import BluetoothCallbackMatcher
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform, CONF_NAME
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.typing import ConfigType
from homeassistant.exceptions import ConfigEntryNotReady

from .client import REFRESH_TIMEOUT
from .const import DOMAIN
from .coordinator import LinakCoordinator
from .naming import DEFAULT_NAME
from .ownership import has_idasen_conflict
from .services import register_services

PLATFORMS = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.BUTTON,
    Platform.SWITCH,
    Platform.SELECT,
]
FIRST_REFRESH_TIMEOUT = REFRESH_TIMEOUT
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


# HA requires the async setup hook even when registration itself does not await.
async def async_setup(  # NOSONAR(S7503) HA coroutine contract
    hass: HomeAssistant, _config: ConfigType
) -> bool:
    """Register explicit diagnostic reads without starting Bluetooth work."""
    register_services(hass)
    return True


async def _async_first_refresh(coordinator: LinakCoordinator) -> None:
    """Bound initial radio work; HA owns later setup retries."""
    try:
        async with asyncio.timeout(FIRST_REFRESH_TIMEOUT):
            await coordinator.async_config_entry_first_refresh()
    except TimeoutError as error:
        raise ConfigEntryNotReady(
            "Initial Bluetooth connection/read timed out; setup will retry. "
            + coordinator.reachability_hint(),
            translation_domain=DOMAIN,
            translation_key="startup_timeout",
        ) from error


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if hass.state is not CoreState.running and not entry.data.get("idle_disconnect"):
        # HA schedules ConfigEntryNotReady again on HOMEASSISTANT_STARTED.
        # Do not race adapter/proxy startup or block the bootstrap on radio I/O.
        raise ConfigEntryNotReady(
            "Waiting for Home Assistant startup before connecting to the desk",
            translation_domain=DOMAIN,
            translation_key="startup_waiting",
        )
    coordinator = LinakCoordinator(hass, entry)
    entry.runtime_data = coordinator
    registered = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, coordinator.address), entry.entry_id
    )
    connect_in_background = (
        coordinator.connection_wanted
        and coordinator.desk is None
        and registered is not None
        and not has_idasen_conflict(hass, coordinator.address)
    )
    quiet = (
        coordinator.idle_enabled
        and registered is not None
        and coordinator.connection_wanted
        and coordinator.desk is None
    )
    try:
        if quiet:
            coordinator.restore_idle()
        elif connect_in_background:
            coordinator.async_start_disconnected()
        elif coordinator.connection_wanted:
            await _async_first_refresh(coordinator)
        else:
            # A persisted release loads its entities without waiting for the desk.
            await coordinator.async_start_released()
        if connect_in_background:
            if (
                registered is not None
                and registered.name
                and CONF_NAME not in entry.data
                and entry.title.upper() in (DEFAULT_NAME, coordinator.address.upper())
            ):
                coordinator.name = registered.name
        else:
            coordinator.async_repair_title()
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        entry.async_on_unload(
            bluetooth.async_register_callback(
                hass,
                coordinator.async_recover_from_advertisement,
                BluetoothCallbackMatcher(address=coordinator.address, connectable=True),
                bluetooth.BluetoothScanningMode.PASSIVE,
            )
        )
    except BaseException:
        await coordinator.async_close()
        raise

    async def stop(_event):
        await coordinator.async_close()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop))
    if connect_in_background and not quiet:
        coordinator.async_start_background_connection(entry)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_close()
        return True
    return False
