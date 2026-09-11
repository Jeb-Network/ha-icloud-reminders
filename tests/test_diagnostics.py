"""Diagnostics never leak credentials or reminder content."""

from __future__ import annotations

from custom_components.icloud_reminders.diagnostics import (
    async_get_config_entry_diagnostics,
)
from homeassistant.core import HomeAssistant

from . import fake_icloud


async def test_diagnostics(hass: HomeAssistant, config_entry, fake_account) -> None:
    """Counts only; e-mail and password redacted."""
    fake_account.trusted = True
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    diag = await async_get_config_entry_diagnostics(hass, config_entry)
    text = str(diag)
    assert "user@example.com" not in text
    assert fake_icloud.GOOD_PASSWORD not in text
    assert "Lait" not in text and "Courses" not in text
    assert diag["entry"]["data"] == {"username": "**REDACTED**", "password": "**REDACTED**"}
    assert diag["lists"][0] == {"reminders": 3, "completed": 1, "with_due_date": 0, "all_day": 0}
