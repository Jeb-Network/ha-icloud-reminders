"""To-do entities: reading and writing reminders."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.icloud_reminders.api import due_from_icloud, due_to_icloud
from homeassistant.components.todo import DOMAIN as TODO_DOMAIN
from homeassistant.core import HomeAssistant
from pyicloud.services.reminders.client import RemindersAuthError
from pyicloud.services.reminders.models import Reminder, RemindersList


@pytest.fixture
async def loaded(hass: HomeAssistant, config_entry: MockConfigEntry, fake_account):
    """A trusted account, set up."""
    await hass.config.async_set_time_zone("Europe/Zurich")
    fake_account.trusted = True
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return fake_account


async def _items(hass: HomeAssistant, entity_id: str) -> list[dict]:
    resp = await hass.services.async_call(
        TODO_DOMAIN, "get_items", {"entity_id": entity_id}, blocking=True, return_response=True
    )
    return resp[entity_id]["items"]


async def test_read(hass: HomeAssistant, loaded) -> None:
    """Open items + recently completed ones; old, deleted and folders hidden."""
    state = hass.states.get("todo.courses")
    assert state.state == "2"  # open reminders
    assert state.attributes["friendly_name"] == "Courses"
    items = await _items(hass, "todo.courses")
    assert [i["summary"] for i in items] == ["Lait", "Pain", "Café"]
    assert items[0]["description"] == "×2"
    assert items[2]["status"] == "completed"
    assert hass.states.get("todo.dossier") is None

    maison = await _items(hass, "todo.maison")
    assert maison[0]["due"] == "2026-09-12"


async def test_write(hass: HomeAssistant, loaded) -> None:
    """Add, tick, rename and delete go to iCloud."""
    store = loaded.store
    await hass.services.async_call(
        TODO_DOMAIN, "add_item",
        {"entity_id": "todo.courses", "item": "Bonnet de bain", "description": "×1",
         "due_date": "2026-09-20"},
        blocking=True,
    )
    created = store.calls[-1][1]
    assert created.title == "Bonnet de bain" and created.desc == "×1"
    assert created.all_day is True
    assert created.due_date == datetime(2026, 9, 20, tzinfo=UTC)
    assert "Bonnet de bain" in [i["summary"] for i in await _items(hass, "todo.courses")]

    await hass.services.async_call(
        TODO_DOMAIN, "update_item",
        {"entity_id": "todo.courses", "item": "Lait", "status": "completed", "rename": "Lait entier"},
        blocking=True,
    )
    lait = store.items["Reminder/1"]
    assert lait.completed is True and lait.title == "Lait entier" and lait.desc == "×2"
    assert hass.states.get("todo.courses").state == "2"  # Pain + Bonnet de bain

    await hass.services.async_call(
        TODO_DOMAIN, "update_item",
        {"entity_id": "todo.courses", "item": "Pain", "due_datetime": "2026-09-13 18:30:00"},
        blocking=True,
    )
    pain = store.items["Reminder/2"]
    assert pain.all_day is False and pain.time_zone == "Europe/Zurich"
    assert pain.due_date.astimezone(UTC) == datetime(2026, 9, 13, 16, 30, tzinfo=UTC)

    await hass.services.async_call(
        TODO_DOMAIN, "remove_item", {"entity_id": "todo.courses", "item": ["Pain"]}, blocking=True
    )
    assert store.items["Reminder/2"].deleted is True
    assert "Pain" not in [i["summary"] for i in await _items(hass, "todo.courses")]


async def test_new_list_appears(hass: HomeAssistant, config_entry, fake_account) -> None:
    """With every list selected, a list created later gets its own entity."""
    await hass.config.async_set_time_zone("Europe/Zurich")
    fake_account.trusted = True
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry, options={**config_entry.options, "lists": []}
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    fake_account.store.lists_.append(RemindersList(id="List/ECOLE", title="École"))
    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("todo.ecole") is not None


def test_due_conversions() -> None:
    """All-day dates survive any storage time zone; timed ones stay aware."""
    # all-day stored at midnight UTC, or at midnight Zurich (22:00 UTC the day before)
    for stored in (datetime(2026, 9, 12, 0, 0, tzinfo=UTC), datetime(2026, 9, 11, 22, 0, tzinfo=UTC)):
        rem = Reminder(id="r", list_id="l", title="t", due_date=stored, all_day=True)
        assert due_from_icloud(rem) == date(2026, 9, 12)
    assert due_to_icloud(date(2026, 9, 12), "Europe/Zurich") == (
        datetime(2026, 9, 12, tzinfo=UTC), True, None
    )
    assert due_to_icloud(None, "Europe/Zurich") == (None, False, None)


async def test_web_session_expiry_renews_without_code(
    hass: HomeAssistant, loaded, config_entry
) -> None:
    """The hourly web session runs out (CloudKit 401): renew, no reauth."""
    loaded.reminders_error = RemindersAuthError("HTTP 401: unauthorized")
    loaded.clear_error_on_login = True
    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("todo.courses").state != "unavailable"
    assert hass.config_entries.flow.async_progress_by_handler("icloud_reminders") == []


async def test_renewal_refused_asks_for_code(
    hass: HomeAssistant, loaded, config_entry
) -> None:
    """Apple no longer trusts the saved session: reauth on the first poll."""
    loaded.reminders_error = RemindersAuthError("HTTP 401: unauthorized")
    loaded.trusted = False
    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("todo.courses").state == "unavailable"
    flows = hass.config_entries.flow.async_progress_by_handler("icloud_reminders")
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_session_lost_while_running(hass: HomeAssistant, loaded, config_entry) -> None:
    """Renewed sessions keep being refused: reauth after three polls in a row."""
    loaded.reminders_error = RemindersAuthError("401 Unauthorized")
    for _ in range(2):
        await config_entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        assert hass.config_entries.flow.async_progress_by_handler("icloud_reminders") == []
    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("todo.courses").state == "unavailable"
    flows = hass.config_entries.flow.async_progress_by_handler("icloud_reminders")
    assert [f["context"]["source"] for f in flows] == ["reauth"]
