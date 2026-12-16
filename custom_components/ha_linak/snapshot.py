"""Last stationary readings for display only, scoped to one config entry."""

from datetime import UTC, datetime
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .client import DeskClient, DeskState
from .protocol import decode_position, StoredPosition, ReminderSettings

KEY = "idle_snapshot_v1"


def _word(value: int) -> int:
    if type(value) is not int or not 0 <= value <= 65535:
        raise ValueError
    return value


def _reminders(values: list[int] | None) -> ReminderSettings | None:
    if values is None:
        return None
    if len(values) != 7 or any(_word(v) > 255 for v in values):
        raise ValueError
    return ReminderSettings(
        values[0], tuple((values[i], values[i + 1]) for i in (1, 3, 5)), 0
    )


def restore(entry: ConfigEntry) -> tuple[DeskState, frozenset[str], str | None]:
    """Invalid or missing snapshots leave the desk offline until an explicit read."""
    try:
        raw = entry.data[KEY]
        measured = datetime.fromisoformat(raw["measured"])
        if measured.tzinfo is None or raw["address"] != entry.data["address"]:
            raise ValueError
        state = DeskState(
            position=decode_position(_word(raw["position"]).to_bytes(4, "little")),
            offset_raw=_word(raw["offset"]),
        )
        groups = set()
        memories = raw["memories"]
        if memories is not None:
            if not isinstance(memories, list) or len(memories) > 4:
                raise ValueError
            state.memories = [
                StoredPosition(None if v is None else _word(v), 0) for v in memories
            ]
            groups.add("memories")
        state.reminders = _reminders(raw["reminders"])
        if state.reminders:
            groups.add("reminders")
        return state, frozenset(groups), measured.isoformat()
    except ValueError, TypeError, KeyError, IndexError:
        return DeskState(), frozenset(), None


def remember(
    hass: HomeAssistant, entry: ConfigEntry, desk: DeskClient, fresh: bool
) -> str | None:
    """Persist changes at rest, never a target, pending operation or transport state."""
    state = desk.state
    if state.position is None or state.position.speed_raw or state.offset_raw is None:
        return None
    reminders = state.reminders
    data: dict[str, Any] = {
        "address": entry.data["address"],
        "position": state.position.position_raw,
        "offset": state.offset_raw,
        "memories": [m.position_raw for m in state.memories]
        if desk.settings_health["memories"].valid
        else None,
        "reminders": [
            reminders.flags_raw,
            *(v for pair in reminders.profiles_raw for v in pair),
        ]
        if reminders and desk.settings_health["reminders"].valid
        else None,
    }
    previous = entry.data.get(KEY)
    if (
        not fresh
        and isinstance(previous, dict)
        and all(previous.get(k) == v for k, v in data.items())
        and isinstance(previous.get("measured"), str)
    ):
        return str(previous["measured"])
    measured = datetime.now(UTC).isoformat()
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, KEY: {**data, "measured": measured}}
    )
    return measured
