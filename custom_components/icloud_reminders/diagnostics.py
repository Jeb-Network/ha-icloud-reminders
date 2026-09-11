"""Diagnostics: what to attach to a bug report (no credentials, no list content)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .coordinator import IcloudRemindersConfigEntry

TO_REDACT = {CONF_USERNAME, CONF_PASSWORD}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: IcloudRemindersConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": {**entry.options, "lists": len(entry.options.get("lists") or [])},
        },
        "coordinator": {
            "last_update_success": coordinator.last_update_success,
            "update_interval": str(coordinator.update_interval),
        },
        "lists": [
            {
                "reminders": len(snap.reminders),
                "completed": sum(1 for rem in snap.reminders if rem.completed),
                "with_due_date": sum(1 for rem in snap.reminders if rem.due_date),
                "all_day": sum(1 for rem in snap.reminders if rem.all_day),
            }
            for snap in (coordinator.data or {}).values()
        ],
    }
