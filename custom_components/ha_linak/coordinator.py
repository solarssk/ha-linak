"""Shared BLE state and recovery through Home Assistant."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime
import logging
from time import monotonic

from bleak.exc import BleakError
from bleak.backends.device import BLEDevice
from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_call_later

from .adapter import ADAPTER, AUTO
from .client import (
    BLUETOOTH_BACKENDS,
    DeskClient,
    DeskLinkLost,
    DeskState,
    ProxyPairingTimeout,
    backend_category,
)
from .connection_intent import remember_connection, wants_connection
from .const import DOMAIN, DEFAULT_IDLE_MINUTES, IDLE_MINUTES, MAX_IDLE_MINUTES
from .control_settings import ControlSettings
from .motion import MotionError, MotionFailure, MotionStopped
from .naming import DEFAULT_NAME, desk_name
from .protocol import ReminderClientInactive
from .reminder_settings import InvalidReminderInterval, ReminderProfileActive
from .operation import OperationStatus
from .snapshot import remember, restore
from .setup_session import take_session
from .ownership import has_idasen_conflict

_LOGGER = logging.getLogger(__name__)
# Addresses already explained during the current outage. Kept in hass.data because a
# failed setup builds a new coordinator for every retry.
_UNREACHABLE_WARNED = "ha_linak_unreachable_warned"
ADVERTISEMENT_RECOVERY_INTERVAL = 10
FIRST_WAKE_SECONDS = 9
PROXY_FIRST_WAKE_SECONDS = 6.5
RECONNECT_BACKOFF = (30, 60, 120, 300)


def _failure_reason(error: Exception) -> str:
    if isinstance(error, MotionError):
        return error.reason.value
    return type(error).__name__


class LinakCoordinator(DataUpdateCoordinator[DeskState]):
    BACKENDS = BLUETOOTH_BACKENDS

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=entry.title,
            config_entry=entry,
        )
        self.adapter = entry.options.get(ADAPTER, AUTO)
        self.controls = ControlSettings.from_options(dict(entry.options))
        self.address = entry.data[CONF_ADDRESS]
        self._ownership = asyncio.Lock()
        self._closed = False
        self.measured_at: str | None = None
        self.offline_delta: float | None = None
        self._previous_height: float | None = None
        self.idle_released = False
        self.waking = False
        self.last_wake: dict[str, float | str] = {}
        self._motion_owner: asyncio.Task[object] | None = None
        self._wake_cancelled = False
        self._first_wake_budget: float | None = None
        self._wake_retry_after: float | None = None
        self._idle_generation = 0
        self._idle_cancel: Callable[[], None] | None = None
        self.disconnected_reading_groups: frozenset[str] | None = None
        self._recovery_needed = False
        self._recovery_task: asyncio.Task[None] | None = None
        self._next_advertisement_recovery = 0.0
        self._retry_cancel: Callable[[], None] | None = None
        self._retry_at: float | None = None
        self._fast_retry = False
        self._recovery_failures = 0
        self._recovery_attempts = 0
        self.desk = take_session(hass, self.address)
        if self.desk is not None:
            self.desk.changed = self._changed
            self.desk.device_callback = self._device

    def restore_idle(self) -> None:
        assert self.config_entry is not None
        self.data, self.disconnected_reading_groups, self.measured_at = restore(
            self.config_entry
        )
        self._previous_height = self.data.height_cm
        self.idle_released = True
        self.last_update_success = False

    def _remember_idle(self, fresh: bool = False) -> None:
        if not (
            self.idle_enabled
            and self.config_entry
            and self.desk
            and self.desk.connected
        ):
            return
        measured = remember(self.hass, self.config_entry, self.desk, fresh)
        if measured is None:
            return
        self.measured_at = measured
        height = self.desk.state.height_cm
        if self._previous_height is not None and height is not None:
            self.offline_delta = round(height - self._previous_height, 2)
            self._previous_height = None

    async def async_read_now(self) -> None:
        if not self.connection_wanted or self.waking:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="control_unavailable"
            )
        if self.idle_released:
            await self._async_wake("read")
        else:
            await self.async_refresh()
        if not self.last_update_success:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="control_unavailable"
            )

    @property
    def idle_enabled(self) -> bool:
        return bool(self.config_entry and self.config_entry.data.get("idle_disconnect"))

    async def async_set_idle(self, enabled: bool) -> None:
        entry = self.config_entry
        assert entry is not None
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, "idle_disconnect": enabled}
        )
        self._remember_idle()
        self._reset_idle()
        if not enabled and self.idle_released and self.connection_wanted:
            await self.async_set_connection_wanted(True)
        self.async_update_listeners()

    @property
    def idle_minutes(self) -> int:
        assert self.config_entry is not None
        return self.config_entry.data.get(IDLE_MINUTES, DEFAULT_IDLE_MINUTES)

    @callback
    def set_idle_minutes(self, minutes: float) -> None:
        """Change only the host timer, without starting a BLE session."""
        if not 1 <= minutes <= MAX_IDLE_MINUTES or int(minutes) != minutes:
            raise ServiceValidationError("Expected whole minutes within the idle range")
        entry = self.config_entry
        assert entry is not None
        if minutes == self.idle_minutes:
            return
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, IDLE_MINUTES: int(minutes)}
        )
        self._reset_idle()
        self.async_update_listeners()

    def _reset_idle(self) -> None:
        self._idle_generation += 1
        if self._idle_cancel:
            self._idle_cancel()
            self._idle_cancel = None
        if (
            self.idle_enabled
            and self.connection_wanted
            and not self._closed
            and not self.idle_released
            and self.desk
            and self.desk.connected
        ):
            self._idle_cancel = async_call_later(
                self.hass, self.idle_minutes * 60, self._async_idle
            )

    async def _async_idle(self, _now: datetime) -> None:
        generation = self._idle_generation
        async with self._ownership:
            if generation != self._idle_generation:
                return
            desk = self.desk
            if (
                not self.idle_enabled
                or self._closed
                or self.hass.is_stopping
                or not self.connection_wanted
                or not desk
                or not desk.connected
            ):
                return
            if (
                self.waking
                or self.operation.active
                or not self.last_update_success
                or not await desk.confirm_idle()
                or generation != self._idle_generation
                or self._closed
            ):
                self._reset_idle()
                self._schedule_connection_retry()
                return
            self.disconnected_reading_groups = frozenset(
                k for k, v in desk.settings_health.items() if v.valid
            )
            self._previous_height = desk.state.height_cm
            self.idle_released = True
            self._reset_connection_retry()
            self._reset_idle()
            try:
                await desk.release()
            except BleakError, ConnectionError, TimeoutError:
                _LOGGER.warning("Unable to confirm idle disconnect")
            finally:
                self.last_update_success = False
                self.async_update_listeners()

    def _wake_valid(
        self,
        action: str,
        deadline: float,
        offset: int | None,
        memories: list[int | None],
    ) -> bool:
        if (
            self._wake_cancelled
            or monotonic() >= deadline
            or self._closed
            or self.hass.is_stopping
            or not self.connection_wanted
            or not self.last_update_success
            or self.desk is None
        ):
            return False
        if action == "read":
            return True
        if not self.desk.can_idle or offset != self.data.offset_raw:
            return False
        return action != "memory" or (
            self.desk.settings_health["memories"].valid
            and memories == [m.position_raw for m in self.data.memories]
        )

    async def _scan_for_wake(self) -> None:
        """Ask HA for one short AUTO scanner window, without blocking on its end."""
        try:
            await bluetooth.async_request_active_scan(self.hass, duration=8)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Optional wake scan failed: %s", type(err).__name__)

    def _fixed_esphome_path(self) -> bool:
        """Only bypass discovery for a known, explicitly selected ESPHome proxy."""
        if self.adapter == AUTO:
            return False
        for path in bluetooth.async_scanner_devices_by_address(self.hass, self.address):
            if path.scanner.source == self.adapter:
                return type(path.scanner).__module__ == "bleak_esphome.backend.scanner"
        return False

    async def _refresh_for_wake(self, deadline: float, budget: float) -> None:
        """Reserve time for a second transport before dispatching any movement."""
        started = monotonic()
        self._first_wake_budget = budget
        try:
            await self.async_refresh()
        finally:
            self._first_wake_budget = None
        error = self.last_exception
        if self.last_update_success or not isinstance(error, UpdateFailed):
            return
        cause = error.__cause__
        if not isinstance(cause, (DeskLinkLost, ProxyPairingTimeout)) and not (
            isinstance(cause, TimeoutError)
            and self.desk is not None
            and self.desk.stage not in {"pairing", "idle"}
        ):
            return
        if (
            self._wake_cancelled
            or self._closed
            or self.hass.is_stopping
            or not self.connection_wanted
            or monotonic() >= deadline
        ):
            raise UpdateFailed
        self._wake_retry_after = round(monotonic() - started, 3)
        _LOGGER.debug(
            "LINAK wake retry after %.3fs: %s",
            self._wake_retry_after,
            type(cause).__name__,
        )
        await self.async_refresh()

    def _record_wake(self, started: float, outcome: str, budget: float) -> None:
        self.last_wake = {
            "last_wake_result": "cancelled" if self._wake_cancelled else outcome,
            "last_wake_seconds": round(monotonic() - started, 3),
        }
        if budget:
            self.last_wake["last_wake_first_budget_seconds"] = budget
        if self._wake_retry_after is not None:
            self.last_wake["last_wake_retry_after_seconds"] = self._wake_retry_after
        if (
            self.desk is not None
            and self.desk.link_started_at >= started
            and self.desk.link_ready_at is not None
        ):
            self.last_wake["last_connect_seconds"] = round(
                self.desk.link_ready_at - self.desk.link_started_at,
                3,
            )

    async def _async_wake(self, action: str) -> None:
        started = monotonic()
        deadline = started + 20
        old_offset = self.data.offset_raw
        old_memories = [m.position_raw for m in self.data.memories]
        budget = 0.0
        outcome = "cancelled"
        self._wake_retry_after = None
        self.waking = True
        self._wake_cancelled = False
        self.async_update_listeners()
        try:
            async with asyncio.timeout(20), self._ownership:
                if self._wake_cancelled or not self.connection_wanted or self._closed:
                    raise UpdateFailed
                if self.desk is not None:
                    self.desk.resume()
                self.idle_released = False
                budget = PROXY_FIRST_WAKE_SECONDS
                if not self._fixed_esphome_path():
                    budget = FIRST_WAKE_SECONDS
                    scan = self.hass.async_create_background_task(
                        self._scan_for_wake(), "LINAK idle wake scan"
                    )
                    await asyncio.wait({scan}, timeout=0.2)
                if self._wake_cancelled or self._closed or not self.connection_wanted:
                    raise UpdateFailed
                await self._refresh_for_wake(deadline, budget)
                if not self._wake_valid(action, deadline, old_offset, old_memories):
                    raise UpdateFailed
                outcome = "ready"
        except (TimeoutError, UpdateFailed) as err:
            outcome = "timeout" if isinstance(err, TimeoutError) else "failed"
            _LOGGER.debug(
                "LINAK wake failed action=%s stage=%s elapsed=%.3fs error=%s cancelled=%s",
                action,
                self.desk.stage if self.desk else "discovery",
                monotonic() - started,
                type(err).__name__,
                self._wake_cancelled,
            )
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="control_unavailable"
            ) from err
        finally:
            self._record_wake(started, outcome, budget)
            self.waking = False
            if (
                self.idle_enabled
                and self.connection_wanted
                and not (self.desk and self.desk.connected)
            ):
                self.idle_released = True
                self._reset_connection_retry()
            self._reset_idle()
            self._schedule_connection_retry()
            self.async_update_listeners()

    @property
    def connection_wanted(self) -> bool:
        """The owner's intent, not the observed link; it survives a restart."""
        assert self.config_entry is not None
        return wants_connection(self.config_entry)

    @callback
    def _show_released(self) -> None:
        """Present a deliberate release without logging it as a fault."""
        self.disconnected_reading_groups = None
        self.last_exception = UpdateFailed(
            translation_domain=DOMAIN, translation_key="connection_released"
        )
        self.last_update_success = False
        self.async_update_listeners()

    @callback
    def async_start_disconnected(self) -> None:
        """Seed the platforms before the first live data is available."""
        self.data = DeskState()
        self.last_update_success = False

    async def async_start_released(self) -> None:
        """Load the entities of a persisted release without touching the radio."""
        self.async_start_disconnected()
        if self.desk is not None:
            # A setup wizard may still hold a link; the owner asked for none.
            await self.desk.release()
        self._show_released()

    async def async_set_connection_wanted(self, wanted: bool) -> None:
        """Release the desk or take it back; the newest request wins.

        The intent is saved at once, so a restart or an in-flight refresh sees the
        latest choice. The actions themselves are serialized, and a request that a
        later one superseded does nothing.
        """
        assert self.config_entry is not None
        self._wake_cancelled = True
        remember_connection(self.hass, self.config_entry, wanted)
        async with self._ownership:
            if self.connection_wanted != wanted:
                return
            self.idle_released = False
            self._reset_idle()
            try:
                if not wanted:
                    await self._release()
                    return
                if self.desk is not None:
                    self.desk.resume()
                if self.desk is not None and self.desk.connected:
                    return
                await self.async_refresh()
                if not self.last_update_success and self.connection_wanted:
                    self._schedule_connection_retry()
                    raise HomeAssistantError(
                        translation_domain=DOMAIN, translation_key="connection_failed"
                    )
            finally:
                # The owner's intent changed even when reconnecting did not work.
                self.async_update_listeners()

    async def _release(self) -> None:
        self._reset_connection_retry()
        try:
            await self._async_cancel_background_connection()
            if self.desk is not None:
                await self.desk.release()
        except MotionError as err:
            # The link is down either way; the owner must still hear about a Stop
            # that could not be confirmed.
            raise self._control_error("stop", "released", err) from err
        finally:
            # Cached readings must stop looking live even if the disconnect failed.
            self._show_released()

    @property
    def signal_strength(self) -> int | None:
        """Latest connectable advertisement, not the active GATT link's RSSI."""
        if not bluetooth.async_address_present(
            self.hass, self.address, connectable=True
        ):
            return None
        info = bluetooth.async_last_service_info(
            self.hass, self.address, connectable=True
        )
        if info is None or info.rssi == 127:
            return None
        return info.rssi

    @property
    def bluetooth_backend(self) -> str | None:
        """Return only a known backend category, never its name or details."""
        if (
            self.desk is None
            or self.desk.client is None
            or not self.desk.client.is_connected
        ):
            return None
        return backend_category(self.desk.client)

    @property
    def operation(self) -> OperationStatus:
        """The latest explicit operation, kept apart from the Bluetooth link."""
        if self.desk is None:
            return OperationStatus()
        return self.desk.operation.status

    @property
    def last_operation(self) -> OperationStatus | None:
        """The latest settled result, which outlives the return to idle."""
        return None if self.desk is None else self.desk.operation.last

    def _note_idle_activity(self) -> None:
        if self.idle_enabled and (
            not self._idle_cancel
            or self.operation.active
            or not self.desk
            or not self.desk.can_idle
        ):
            self._reset_idle()

    @callback
    def _changed(self) -> None:
        if self.idle_released:
            return
        self._note_idle_activity()
        if self.desk is not None and self.desk.connected:
            self._reset_connection_retry()
            self.disconnected_reading_groups = None
            self._recovery_needed = False
            self._remember_idle()
            self._validate_control_reference(self.desk.state)
            if self.last_update_success and self.data is not None:
                # Publish the updated position without initiating a refresh.
                self.data = self.desk.state
                self.async_update_listeners()
            else:
                self.async_set_updated_data(self.desk.state)
        else:
            already_failed = not self.last_update_success
            if (
                not already_failed
                and self.desk is not None
                and (
                    self.desk.unexpectedly_disconnected
                    or self.desk.position_needs_refresh
                )
            ):
                self._fast_retry = self.desk.unexpectedly_disconnected
                self._recovery_needed = True
                self.disconnected_reading_groups = self.desk.settings_at_disconnect
            self.async_set_update_error(
                UpdateFailed("Desk disconnected or invalid position")
            )
            if already_failed:
                # HA notifies listeners only on the first error; the always
                # available Operation sensor must still follow later changes.
                self.async_update_listeners()
            self._schedule_recovery()

    @callback
    def _schedule_recovery(self) -> None:
        """Request one HA refresh after an outage, once control cleanup yields."""
        entry = self.config_entry
        if (
            not self._recovery_needed
            or self._closed
            or self.hass.is_stopping
            or self._recovery_task is not None
            or entry is None
            or entry.state is not ConfigEntryState.LOADED
            or not self.connection_wanted
            or self.desk is None
            or self.desk.control_busy
        ):
            return
        self._recovery_needed = False
        self.async_start_background_connection(entry)

    @callback
    def async_recover_from_advertisement(
        self,
        _service_info: bluetooth.BluetoothServiceInfoBleak,
        _change: bluetooth.BluetoothChange,
    ) -> None:
        """Recover when HA detects the desk while its link is down."""
        entry = self.config_entry
        now = monotonic()
        if (
            self._closed
            or self.hass.is_stopping
            or self._recovery_task is not None
            or entry is None
            or entry.state is not ConfigEntryState.LOADED
            or not self.connection_wanted
            or (
                self.desk is not None
                and (self.desk.connected or self.desk.control_busy)
            )
            or now < self._next_advertisement_recovery
        ):
            return
        self._next_advertisement_recovery = now + ADVERTISEMENT_RECOVERY_INTERVAL
        self.async_start_background_connection(entry)

    @callback
    def async_start_background_connection(self, entry: ConfigEntry) -> None:
        """Start the owned refresh after setup or loss of a runtime link."""
        if self._recovery_task is not None or self.idle_released or self.waking:
            return
        self._cancel_connection_retry()
        task = entry.async_create_background_task(
            self.hass,
            self._async_recover(),
            "LINAK connection recovery",
            eager_start=False,
        )
        self._recovery_task = task
        # Completion also covers cancellation before the coroutine starts.
        task.add_done_callback(self._clear_recovery_task)

    @callback
    def _clear_recovery_task(self, task: asyncio.Task[None]) -> None:
        if self._recovery_task is task:
            self._recovery_task = None
            if not task.cancelled():
                self._schedule_connection_retry()

    @property
    def recovery_diagnostics(self) -> dict[str, int | float | None]:
        """Describe owned retries without exposing BLE objects or identifiers."""
        return {
            "attempts": self._recovery_attempts,
            "consecutive_failures": self._recovery_failures,
            "next_retry_seconds": round(max(0, self._retry_at - monotonic()), 3)
            if self._retry_at is not None
            else None,
        }

    def _can_recover(self) -> bool:
        entry = self.config_entry
        return (
            not self._closed
            and not self.idle_released
            and not self.waking
            and not self.hass.is_stopping
            and entry is not None
            and entry.state is ConfigEntryState.LOADED
            and self.connection_wanted
            and (
                self.desk is None or not (self.desk.connected or self.desk.control_busy)
            )
        )

    @callback
    def _cancel_connection_retry(self) -> None:
        if self._retry_cancel is not None:
            self._retry_cancel()
            self._retry_cancel = None
        self._retry_at = None

    @callback
    def _reset_connection_retry(self) -> None:
        self._cancel_connection_retry()
        self._fast_retry = False
        self._recovery_failures = 0
        self._next_advertisement_recovery = 0.0

    @callback
    def _schedule_connection_retry(self) -> None:
        """Retry a failed connection even when no new advertisement arrives."""
        if (
            not self._can_recover()
            or self._recovery_task is not None
            or self._retry_cancel is not None
        ):
            return
        self._recovery_failures += 1
        # Only a lost live session earns one quick retry. Preserve normal
        # startup backoff and give the next attempt the full connector budget.
        delays = (1, *RECONNECT_BACKOFF) if self._fast_retry else RECONNECT_BACKOFF
        delay = delays[min(self._recovery_failures - 1, len(delays) - 1)]
        self._retry_at = monotonic() + delay
        self._retry_cancel = async_call_later(self.hass, delay, self._retry_connection)
        _LOGGER.debug("Read-only connection retry scheduled in %ss", delay)

    @callback
    def _retry_connection(self, _now: datetime) -> None:
        self._retry_cancel = None
        self._retry_at = None
        if self._can_recover() and self._recovery_task is None:
            assert self.config_entry is not None
            self.async_start_background_connection(self.config_entry)

    async def _async_recover(self) -> None:
        """Use the coordinator's serialized refresh, never replay a control."""
        if (
            not self._closed
            and not self.hass.is_stopping
            and self.connection_wanted
            and self.config_entry is not None
            and self.config_entry.state is ConfigEntryState.LOADED
            and (self.desk is None or not self.desk.connected)
        ):
            self._recovery_attempts += 1
            _LOGGER.debug(
                "Starting read-only connection recovery attempt %s",
                self._recovery_attempts,
            )
            # The debounced request API may return before a delayed refresh
            # starts. Own the serialized refresh until it finishes so unload
            # can cancel and drain the actual connector work.
            await self.async_refresh()

    def _validate_control_reference(self, state: DeskState) -> None:
        """A changed calibration can invalidate previously configured bounds."""
        if self.controls is not None and state.offset_raw is not None:
            try:
                self.controls.limits(state.offset_raw)
            except ValueError:
                self.controls = None

    def reachability_hint(self) -> str:
        """Home Assistant's own explanation of why no connection path to the desk exists.

        Never raises: it only decorates a failure that is already being reported.
        """
        try:
            if bluetooth.async_scanner_count(self.hass, connectable=True) == 0:
                return "No connectable Bluetooth adapter or proxy is available"
            return bluetooth.async_address_reachability_diagnostics(
                self.hass,
                self.address,
                bluetooth.BluetoothReachabilityIntent.CONNECTION,
            )
        except Exception:  # noqa: BLE001
            return "Reachability diagnostics are unavailable"

    def _warn_unreachable_once(self) -> None:
        """Explain an outage once; Home Assistant itself logs the failure only once."""
        warned = self.hass.data.setdefault(_UNREACHABLE_WARNED, set())
        if self.address in warned:
            return
        warned.add(self.address)
        _LOGGER.warning(
            "LINAK desk cannot be reached for a connection: %s",
            self.reachability_hint(),
        )

    def _device(self) -> BLEDevice:
        device = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if device is None:
            raise ConnectionError("Desk is not reachable through Bluetooth")
        return device

    def _require_connection_wanted(self) -> None:
        if not self.connection_wanted:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="connection_released"
            )

    async def _discard_if_released(self, desk: DeskClient) -> None:
        """A release that raced a refresh must not be revived by its result."""
        if self.connection_wanted:
            return
        try:
            await desk.release()
        except Exception as err:
            # Only the class is logged: raw backend messages stay out of the log.
            _LOGGER.warning(
                "Release after a raced refresh failed: %s", type(err).__name__
            )
        self._require_connection_wanted()

    async def _async_update_data(self) -> DeskState:
        self._require_connection_wanted()
        if self.idle_released:
            raise UpdateFailed("Idle Bluetooth connection")
        if self.desk is not None and self.desk.control_busy:
            if not self.desk.connected:
                raise UpdateFailed("Desk disconnected during control cleanup")
            return self.desk.state
        if has_idasen_conflict(self.hass, self.address):
            if self.desk is not None:
                await self.desk.disconnect()
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="idasen_conflict"
            )
        desk = await self._async_resolve_desk()
        try:
            if not self.waking or self._motion_owner is None:
                state = await desk.refresh(allow_partial_settings=True)
            else:
                state = await desk.refresh(
                    allow_partial_settings=True, motion_owner=self._motion_owner
                )
            await self._discard_if_released(desk)
            self.disconnected_reading_groups = None
            self._reset_idle()
            self._remember_idle(fresh=True)
            self._validate_control_reference(state)
            self._update_device_identity()
            self._reset_connection_retry()
            self.hass.data.get(_UNREACHABLE_WARNED, set()).discard(self.address)
            return state
        except (BleakError, ConnectionError, TimeoutError, ValueError) as err:
            if desk.stage == "connection":
                self._warn_unreachable_once()
            raise UpdateFailed(
                f"Unable to read LINAK desk (stage={desk.stage}, "
                f"reason={_failure_reason(err)})"
            ) from err

    def _connection_adapter(self) -> str:
        """Alternate bonded and HA routes during recovery."""
        prefer_bond = self._first_wake_budget is not None or (
            self._recovery_task is asyncio.current_task()
            and self._recovery_failures % 2 == 0
        )
        if self.adapter != AUTO or not prefer_bond:
            return self.adapter
        for path in bluetooth.async_scanner_devices_by_address(self.hass, self.address):
            details = path.ble_device.details
            if (
                isinstance(details, dict)
                and details.get("props", {}).get("Bonded") is True
            ):
                return path.scanner.source
        return AUTO

    async def _async_resolve_desk(self) -> DeskClient:
        """Reuse a live session or resolve current metadata for a new link."""
        # Discovery is needed for a new link, not for reads on a live session.
        # A peripheral may stop advertising while it remains connected.
        if self.desk is not None and (
            self.desk.connected or self.desk.position_needs_refresh
        ):
            return self.desk
        device = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if device is None:
            if self.desk is not None:
                await self.desk.disconnect()
            self._warn_unreachable_once()
            raise UpdateFailed("Desk is not reachable through Bluetooth")
        if self.desk is None:
            self.desk = DeskClient(device, self._changed, self._device)
        else:
            self.desk.device = device
        self.desk.adapter = self._connection_adapter()
        self.desk.allow_adapter_fallback = self.adapter == AUTO
        self.desk.wake_connect_timeout = self._first_wake_budget
        return self.desk

    @callback
    def async_repair_title(self) -> None:
        """Improve generated device metadata while preserving explicit names."""
        entry = self.config_entry
        assert entry is not None
        if CONF_NAME in entry.data:
            self.name = entry.title
            return
        desk = self.desk
        name = (
            desk_name(self.address, desk.device_name, desk.device.name)
            if desk is not None
            else DEFAULT_NAME
        )
        if entry.title.upper() == self.address.upper():
            self.hass.config_entries.async_update_entry(entry, title=name)
            self.name = name
        elif entry.title == DEFAULT_NAME and name != DEFAULT_NAME:
            self.name = name

    @callback
    def _update_device_identity(self) -> None:
        """Refresh an existing registry entry after reconnect or a released boot."""
        if self.desk is None or self.config_entry is None:
            return
        self.async_repair_title()
        registry = dr.async_get(self.hass)
        identity = self.desk.identity
        for device in dr.async_entries_for_config_entry(
            registry, self.config_entry.entry_id
        ):
            if (DOMAIN, self.address) not in device.identifiers:
                continue
            model = identity.model or device.model
            firmware = identity.firmware or device.sw_version
            if (
                device.name != self.name
                or device.model != model
                or device.sw_version != firmware
            ):
                registry.async_update_device(
                    device.id,
                    name=self.name,
                    model=model,
                    sw_version=firmware,
                )

    async def async_set_reminder_profile(self, profile: int) -> None:
        """Configure reminders without travel limits, activation or a new client."""
        await self._async_reminder_change(
            lambda desk: desk.set_reminder_profile(profile)
        )

    async def async_set_reminder_sitting_minutes(self, minutes: float) -> None:
        """Keep the original profile 1 sitting control and standard button."""
        await self.async_set_reminder_interval_minutes(1, False, minutes)

    async def async_set_reminder_interval_minutes(
        self, profile: int, standing: bool, minutes: float
    ) -> None:
        """Set one duration through the shared reminder transaction."""
        await self._async_reminder_change(
            lambda desk: desk.set_reminder_interval_minutes(profile, standing, minutes)
        )

    async def async_set_panel_unit_preference(self, inch: bool) -> None:
        """Change the panel preference independently of HA presentation units."""
        await self._async_reminder_change(
            lambda desk: desk.set_panel_unit_preference(inch)
        )

    async def _async_reminder_change(
        self, change: Callable[[DeskClient], Awaitable[DeskState]]
    ) -> None:
        self._require_connection_wanted()
        if has_idasen_conflict(self.hass, self.address):
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="idasen_conflict"
            )
        if self.desk is None or not self.desk.connected:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="control_unavailable"
            )
        try:
            await change(self.desk)
        except InvalidReminderInterval as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="reminder_interval_invalid"
            ) from err
        except ReminderProfileActive as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="reminder_profile_active"
            ) from err
        except ReminderClientInactive as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="reminder_client_inactive"
            ) from err
        except MotionError as err:
            key = "control_unavailable"
            if err.reason == MotionFailure.BUSY:
                key = "control_busy"
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key=key
            ) from err
        except (BleakError, ConnectionError, TimeoutError, ValueError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="reminder_failed"
            ) from err
        finally:
            self._changed()

    async def async_move_to_cm(self, height_cm: float) -> None:
        await self._async_control("target", height_cm)

    async def async_move_to_memory(self, index: int) -> None:
        await self._async_control("memory", index)

    async def async_stop(self) -> None:
        await self._async_control("stop")

    async def _async_prepare_control(self, action: str) -> DeskClient:
        if self.waking:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="control_unavailable"
            )
        if (
            self.idle_released
            and action != "stop"
            and self.controls is not None
            and self.connection_wanted
            and self.data.height_cm is not None
        ):
            await self._async_wake(action)
        if action != "stop" and has_idasen_conflict(self.hass, self.address):
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="idasen_conflict"
            )
        if self.desk is None or (action != "stop" and not self.desk.connected):
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="control_unavailable"
            )
        if action != "stop" and self.controls is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="range_not_configured"
            )
        return self.desk

    async def _async_control(self, action: str, value: float | int = 0) -> None:
        if action == "stop" and self.waking:
            self._wake_cancelled = True
            return
        if action != "stop" and self.idle_released and not self.waking:
            self._motion_owner = asyncio.current_task()
            try:
                await self._dispatch_control(action, value)
            finally:
                self._clear_motion_owner()
            return
        await self._dispatch_control(action, value)

    def _clear_motion_owner(self) -> None:
        """Release the request even when discovery never created a desk."""
        self._motion_owner = None
        if self.desk is not None:
            self.desk.clear_motion_check()

    async def _dispatch_control(self, action: str, value: float) -> None:
        desk = await self._async_prepare_control(action)
        settings = self.controls
        backend = self.bluetooth_backend or "not_connected"
        try:
            if action == "stop":
                await desk.stop()
            elif settings is not None:
                if action == "memory":
                    await desk.move_to_memory(int(value), settings)
                else:
                    await desk.move_to_cm(value, settings)
                # The last in-tolerance sample can precede the final Stop.
                # Preserve newer notifications and never repeat the move.
                await desk.confirm_idle()
        except MotionStopped:
            # Intentional interruption is a normal control outcome. Failed Stop
            # cleanup raises an ordinary MotionError and remains visible.
            return
        except (
            MotionError,
            BleakError,
            ConnectionError,
            TimeoutError,
            ValueError,
        ) as err:
            raise self._control_error(action, backend, err) from err
        finally:
            self._changed()

    def _control_error(
        self, action: str, backend: str, error: Exception
    ) -> HomeAssistantError:
        if isinstance(error, MotionError) and error.reason == MotionFailure.BUSY:
            return ServiceValidationError(
                translation_domain=DOMAIN, translation_key="control_busy"
            )
        assert self.desk is not None
        _LOGGER.warning(
            "LINAK %s failed during %s: reason=%s backend=%s",
            action,
            self.desk.stage,
            _failure_reason(error),
            backend,
        )
        if (
            action != "stop"
            and isinstance(error, MotionError)
            and error.reason == MotionFailure.REVERSE
        ):
            # The desk turned back by itself, which its anti-collision can do. The
            # cause is inferred from position, not read from a panel error code.
            key = "movement_reversed"
        else:
            key = "stop_failed" if action == "stop" else "movement_failed"
        return HomeAssistantError(translation_domain=DOMAIN, translation_key=key)

    async def _async_cancel_background_connection(self) -> None:
        self._recovery_needed = False
        self._cancel_connection_retry()
        if (task := self._recovery_task) is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def async_close(self) -> None:
        self._closed = True
        self._wake_cancelled = True
        self._reset_idle()
        await self._async_cancel_background_connection()
        await self.async_shutdown()
        if self.desk is not None:
            self.desk.close_operation_resets()
            await self.desk.disconnect()
