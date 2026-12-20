"""To-do list entities: one per Apple Reminders list."""

from __future__ import annotations

from typing import Any

from pyicloud.exceptions import PyiCloudException
from pyicloud.services.reminders.client import RemindersApiError
from requests.exceptions import RequestException

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import due_from_icloud
from .const import DOMAIN
from .coordinator import IcloudRemindersConfigEntry, RemindersCoordinator

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: IcloudRemindersConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create one entity per list, and new ones when lists appear."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def _add_new_lists() -> None:
        new = [lid for lid in coordinator.data if lid not in known]
        if not new:
            return
        known.update(new)
        async_add_entities(ReminderTodoList(coordinator, lid) for lid in new)

    _add_new_lists()
    entry.async_on_unload(coordinator.async_add_listener(_add_new_lists))


class ReminderTodoList(CoordinatorEntity[RemindersCoordinator], TodoListEntity):
    """An Apple Reminders list."""

    _attr_has_entity_name = True
    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
        | TodoListEntityFeature.SET_DUE_DATE_ON_ITEM
        | TodoListEntityFeature.SET_DUE_DATETIME_ON_ITEM
    )

    def __init__(self, coordinator: RemindersCoordinator, list_id: str) -> None:
        """Initialise the entity."""
        super().__init__(coordinator)
        self._list_id = list_id
        self._attr_unique_id = f"{coordinator.config_entry.unique_id}_{list_id}"
        # Named after the list: "Courses" -> todo.courses
        self._attr_name = coordinator.data[list_id].title

    @property
    def available(self) -> bool:
        """Unavailable when the list was deleted or deselected."""
        return super().available and self._list_id in self.coordinator.data

    @callback
    def _handle_coordinator_update(self) -> None:
        if (snap := self.coordinator.data.get(self._list_id)) is not None:
            self._attr_name = snap.title
        super()._handle_coordinator_update()

    @property
    def todo_items(self) -> list[TodoItem] | None:
        """Reminders of the list, open ones first."""
        snap = self.coordinator.data.get(self._list_id)
        if snap is None:
            return None
        items = [
            TodoItem(
                uid=rem.id,
                summary=rem.title,
                status=TodoItemStatus.COMPLETED if rem.completed else TodoItemStatus.NEEDS_ACTION,
                description=rem.desc or None,
                due=due_from_icloud(rem),
            )
            for rem in snap.reminders
        ]
        items.sort(key=lambda it: it.status == TodoItemStatus.COMPLETED)
        return items

    async def _write(self, action: str, coro: Any) -> None:
        try:
            await coro
        except (
            PyiCloudException,
            RemindersApiError,
            RequestException,
            LookupError,  # reminder deleted on a device since the last poll
            ValueError,  # undecodable title, or an ambiguous list ID
        ) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="write_failed",
                translation_placeholders={"action": action, "error": str(err)},
            ) from err
        await self.coordinator.async_refresh()

    async def async_create_todo_item(self, item: TodoItem) -> None:
        """Add a reminder."""
        await self._write(
            "create",
            self.coordinator.client.async_create(
                self._list_id, item.summary or "", item.description, item.due
            ),
        )

    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Rename, tick, untick, change notes or due date.

        Only the fields that differ from the last poll are sent, so a tick in
        Home Assistant cannot undo a rename made on a phone a moment earlier.
        """
        assert item.uid is not None
        old = next(
            (it for it in self.todo_items or [] if it.uid == item.uid), None
        )
        changes: dict[str, Any] = {}
        summary = item.summary or ""
        completed = item.status == TodoItemStatus.COMPLETED
        if old is None or summary != (old.summary or ""):
            changes["title"] = summary
        status_changed = old is None or completed != (
            old.status == TodoItemStatus.COMPLETED
        )
        # Assist ("mark milk as done") sends only uid, summary and status, so
        # description and due arrive as None. Read that as "unchanged", or a
        # voice tick would wipe the notes and due date.
        status_only = (
            old is not None
            and status_changed
            and "title" not in changes
            and item.description is None
            and item.due is None
        )
        if not status_only:
            if old is None or item.description != old.description:
                changes["description"] = item.description
            if old is None or item.due != old.due:
                changes["due"] = item.due
        if status_changed:
            changes["completed"] = completed
        if not changes:
            return
        await self._write(
            "update",
            self.coordinator.client.async_update(self._list_id, item.uid, **changes),
        )

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        """Delete reminders."""
        await self._write("delete", self.coordinator.client.async_delete(self._list_id, uids))
