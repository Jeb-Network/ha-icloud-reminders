"""A fake pyicloud account: 2FA, lists and reminders held in memory."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
import uuid

from pyicloud.exceptions import PyiCloudFailedLoginException
from pyicloud.services.reminders.models import Reminder, RemindersList

GOOD_PASSWORD = "secret"
GOOD_CODE = "123456"


class FakeReminders:
    """In-memory stand-in for ``RemindersService``."""

    def __init__(self) -> None:
        now = datetime.now(UTC)
        self.lists_ = [
            RemindersList(id="List/COURSES", title="Courses"),
            RemindersList(id="List/MAISON", title="Maison"),
            RemindersList(id="List/FOLDER", title="Dossier", is_group=True),
        ]
        self.items: dict[str, Reminder] = {}
        for rem in (
            Reminder(id="Reminder/1", list_id="List/COURSES", title="Lait", desc="×2"),
            Reminder(id="Reminder/2", list_id="List/COURSES", title="Pain"),
            Reminder(
                id="Reminder/3", list_id="List/COURSES", title="Café",
                completed=True, completed_date=now - timedelta(hours=3),
            ),
            Reminder(
                id="Reminder/4", list_id="List/COURSES", title="Vieux truc",
                completed=True, completed_date=now - timedelta(days=30),
            ),
            Reminder(
                id="Reminder/5", list_id="List/COURSES", title="Effacé", deleted=True,
            ),
            Reminder(
                id="Reminder/6", list_id="List/MAISON", title="Changer filtre",
                due_date=datetime(2026, 9, 12, 0, 0, tzinfo=UTC), all_day=True,
            ),
        ):
            self.items[rem.id] = rem
        self.calls: list[tuple[str, Any]] = []

    def lists(self):
        return list(self.lists_)

    def list_reminders(self, list_id, include_completed=False, results_limit=200):
        list_id = getattr(list_id, "id", list_id)  # real pyicloud takes either
        return SimpleNamespace(
            reminders=[r.model_copy() for r in self.items.values() if r.list_id == list_id]
        )

    def get(self, reminder_id, *, list_context=None):
        self.calls.append(("get", list_context.id if list_context else None))
        return self.items[reminder_id].model_copy()

    def create(self, list_id, title, desc="", due_date=None, all_day=False, time_zone=None, **_):
        list_id = getattr(list_id, "id", list_id)  # real pyicloud takes either
        rem = Reminder(
            id=f"Reminder/{uuid.uuid4().hex[:6]}", list_id=list_id, title=title, desc=desc,
            due_date=due_date, all_day=all_day, time_zone=time_zone,
        )
        self.items[rem.id] = rem
        self.calls.append(("create", rem))
        return rem

    def update(self, rem):
        self.items[rem.id] = rem.model_copy()
        self.calls.append(("update", rem))

    def delete(self, rem):
        self.items[rem.id].deleted = True
        self.calls.append(("delete", rem.id))


class FakeAccount:
    """What the integration sees of ``PyiCloudService``."""

    # shared across instances, like cookies on disk
    trusted = False
    reminders_error: Exception | None = None
    # A new login (as a renewal does) clears reminders_error: the web session
    # ran out, and the saved trusted session gets a working one.
    clear_error_on_login = False
    store: FakeReminders | None = None

    def __init__(self, apple_id, password=None, cookie_directory=None, **_):
        if password != GOOD_PASSWORD:
            raise PyiCloudFailedLoginException("Invalid email/password combination.")
        self.apple_id = apple_id
        if FakeAccount.clear_error_on_login:
            FakeAccount.reminders_error = None
        self.requires_2sa = False
        if FakeAccount.store is None:
            FakeAccount.store = FakeReminders()
        self._reminders = FakeAccount.store

    @property
    def requires_2fa(self) -> bool:
        return not FakeAccount.trusted

    @property
    def reminders(self):
        if FakeAccount.reminders_error is not None:
            raise FakeAccount.reminders_error
        return self._reminders

    def request_2fa_code(self) -> bool:
        return True

    def validate_2fa_code(self, code: str) -> bool:
        if code == GOOD_CODE:
            FakeAccount.trusted = True
            return True
        return False


def reset() -> None:
    FakeAccount.trusted = False
    FakeAccount.reminders_error = None
    FakeAccount.clear_error_on_login = False
    FakeAccount.store = None
