"""Explicit movement and reminder actions on the coordinator's existing connection."""

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import LinakEntity, LinakReminderEntity, track_memory_slots
from .reminder_settings import STANDARD_SITTING_MINUTES


# HA requires this coroutine hook even when constructing entities needs no I/O.
async def async_setup_entry(  # NOSONAR(S7503) HA coroutine contract
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [
            LinakStop(coordinator),
            LinakReadNow(coordinator, "read_now"),
            LinakStandardSittingTime(coordinator, "reminder_1_standard_time"),
        ]
    )
    track_memory_slots(
        hass,
        entry,
        coordinator,
        "go_to_memory_",
        lambda index: LinakMemory(coordinator, index),
        async_add_entities,
    )


class LinakStandardSittingTime(LinakReminderEntity, ButtonEntity):
    """Set one documented standard value, not a factory reset."""

    _attr_icon = "mdi:timer-refresh-outline"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False

    async def async_press(self) -> None:
        await self.coordinator.async_set_reminder_sitting_minutes(
            STANDARD_SITTING_MINUTES
        )


class LinakReadNow(LinakEntity, ButtonEntity):
    _attr_icon = "mdi:refresh"

    @property
    def available(self) -> bool:
        c = self.coordinator
        return (
            c.connection_wanted
            and not c.waking
            and not (c.desk and c.desk.control_busy)
        )

    async def async_press(self) -> None:
        await self.coordinator.async_read_now()


class LinakStop(LinakEntity, ButtonEntity):
    _attr_icon = "mdi:stop"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "stop")

    @property
    def available(self) -> bool:
        desk = self.coordinator.desk
        return self.coordinator.waking or (
            desk is not None and (desk.connected or desk.control_busy)
        )

    async def async_press(self) -> None:
        await self.coordinator.async_stop()


class LinakMemory(LinakEntity, ButtonEntity):
    _attr_icon = "mdi:table-chair"

    def __init__(self, coordinator, index: int) -> None:
        super().__init__(coordinator, f"go_to_memory_{index + 1}")
        self.index = index

    @property
    def available(self) -> bool:
        memories = self.coordinator.data.memories
        return (
            self.coordinator.controls is not None
            and (
                (
                    self.coordinator.desk is not None
                    and super().available
                    and self.coordinator.desk.settings_health["memories"].valid
                )
                or (
                    self.coordinator.idle_released
                    and "memories"
                    in (self.coordinator.disconnected_reading_groups or ())
                )
            )
            and self.index < len(memories)
            and memories[self.index].position_raw is not None
        )

    async def async_press(self) -> None:
        state = self.coordinator.data
        if self.index >= len(state.memories) or state.offset_raw is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="memory_unavailable"
            )
        raw = state.memories[self.index].position_raw
        if raw is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="memory_unavailable"
            )
        await self.coordinator.async_move_to_memory(self.index)
