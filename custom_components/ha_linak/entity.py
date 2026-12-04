"""Shared identity for LINAK entities, including local Bluetooth metadata."""

from collections.abc import Callable
import math
from typing import TypedDict

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import (
    CONNECTION_BLUETOOTH,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import LinakCoordinator


class _ReportedIdentity(TypedDict, total=False):
    model: str
    sw_version: str


class LinakEntity(CoordinatorEntity[LinakCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: LinakCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_{key}"
        self._attr_translation_key = key

    @property
    def device_info(self) -> DeviceInfo:
        """Use reported identity; never invent an exact model from a MAC/name."""
        coordinator = self.coordinator
        identity = coordinator.desk.identity if coordinator.desk else None
        reported: _ReportedIdentity = {}
        if identity:
            if identity.model:
                reported["model"] = identity.model
            if identity.firmware:
                reported["sw_version"] = identity.firmware
        return DeviceInfo(
            identifiers={(DOMAIN, coordinator.address)},
            connections={(CONNECTION_BLUETOOTH, format_mac(coordinator.address))},
            name=coordinator.name,
            manufacturer="LINAK",
            **reported,
        )


class LinakReminderEntity(LinakEntity):
    """Reminder configuration requires a ready link and a valid last-read group."""

    @property
    def available(self) -> bool:
        desk = self.coordinator.desk
        return (
            super().available
            and desk is not None
            and desk.connected
            and desk.settings_health["reminders"].valid
            and self.coordinator.data.reminders is not None
        )


def whole_centimeters(value: float | None) -> int | None:
    """Round only HA-facing heights; protocol and movement retain exact values."""
    return math.floor(value + 0.5) if value is not None else None


def track_memory_slots(
    hass: HomeAssistant,
    entry,
    coordinator: LinakCoordinator,
    unique_prefix: str,
    factory: Callable[[int], LinakEntity],
    async_add_entities,
) -> None:
    """Create one entity per stored position, also when the desk is not readable.

    A persisted release starts without capabilities. Slots registered earlier are
    restored by their registered numbers, and any slot the first connection
    reveals is added afterwards.
    """
    if coordinator.data.capabilities is not None:
        created = set(range(coordinator.data.capabilities.memory_slots))
    else:
        created = _registered_slots(
            hass, entry, f"{coordinator.address}_{unique_prefix}"
        )
    async_add_entities([factory(index) for index in sorted(created)])

    def add_revealed_slots() -> None:
        capabilities = coordinator.data.capabilities
        revealed = (
            set(range(capabilities.memory_slots)) - created
            if capabilities is not None
            else set()
        )
        if revealed:
            async_add_entities([factory(index) for index in sorted(revealed)])
            created.update(revealed)

    entry.async_on_unload(coordinator.async_add_listener(add_revealed_slots))


def _registered_slots(hass: HomeAssistant, entry, prefix: str) -> set[int]:
    """Zero-based slot numbers this entry registered, whatever gaps exist."""
    registry = er.async_get(hass)
    slots: set[int] = set()
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        number = item.unique_id.removeprefix(prefix)
        if item.unique_id.startswith(prefix) and number.isdecimal() and int(number) > 0:
            slots.add(int(number) - 1)
    return slots
