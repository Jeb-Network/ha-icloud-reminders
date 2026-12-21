"""Thin, thread-safe wrapper around pyicloud's Reminders service.

pyicloud is synchronous and its HTTP session is not safe to share between
threads, so every call goes through the executor and is serialised by a lock.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import logging
from typing import Any, TypeVar

from pyicloud import PyiCloudService
from pyicloud.exceptions import (
    PyiCloudAPIResponseException,
    PyiCloudConnectionException,
    PyiCloud2FARequiredException,
    PyiCloud2SARequiredException,
    PyiCloudAuthRequiredException,
    PyiCloudFailedLoginException,
)
from pyicloud.services.reminders.client import RemindersApiError, RemindersAuthError
from pyicloud.services.reminders.models import Reminder, RemindersList

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)

_T = TypeVar("_T")

# HTTP codes with which iCloud says the web session is no longer valid.
SESSION_EXPIRED_CODES: frozenset[int | str] = frozenset({401, 421, "401", "421"})


def is_list_local_error(err: BaseException) -> bool:
    """True for errors that concern one list only (share revoked, list gone).

    Network faults, throttling (429) and server errors (5xx) concern the whole
    poll: they must fail it, not hide lists one by one.
    """
    if isinstance(err, PyiCloudConnectionException) or is_session_expired(err):
        return False
    code = getattr(err, "code", None)
    try:
        status = int(code) if code is not None else None
    except (TypeError, ValueError):
        status = None
    if status is not None and (status == 429 or status >= 500):
        return False
    return isinstance(err, (RemindersApiError, PyiCloudAPIResponseException))


def is_session_expired(err: BaseException) -> bool:
    """True when ``err`` is iCloud saying "sign in again" over plain HTTP."""
    return (
        isinstance(err, PyiCloudAPIResponseException)
        and err.code in SESSION_EXPIRED_CODES
    )


class _Unset:
    """Marker: a field the caller did not change."""


UNSET: Any = _Unset()

# Errors meaning "Apple wants you to sign in again" (password or 2FA code).
AUTH_ERRORS: tuple[type[Exception], ...] = (
    PyiCloudFailedLoginException,
    PyiCloud2FARequiredException,
    PyiCloud2SARequiredException,
    PyiCloudAuthRequiredException,
    RemindersAuthError,
)


@dataclass(slots=True)
class ReminderListSnapshot:
    """One Reminders list and the reminders shown in Home Assistant."""

    id: str
    title: str
    reminders: list[Reminder]


class RemindersClient:
    """Owns one pyicloud session for one Apple Account."""

    def __init__(
        self, hass: HomeAssistant, username: str, password: str, cookie_dir: str
    ) -> None:
        """Initialise the client (no network access yet)."""
        self._hass = hass
        self._username = username
        self._password = password
        self._cookie_dir = cookie_dir
        self._lock = asyncio.Lock()
        self.api: PyiCloudService | None = None
        # Lists seen at the last read, kept so writes can tell pyicloud which
        # zone a reminder lives in (lists shared *with* the account are in a
        # shared zone, and a lookup without that context finds nothing).
        self._lists: dict[str, RemindersList] = {}

    async def _run(self, func: Callable[..., _T], *args: Any) -> _T:
        async with self._lock:
            return await self._hass.async_add_executor_job(func, *args)

    # ------------------------------------------------------------ sign-in --
    async def async_login(self) -> None:
        """Sign in; reuses the trusted session stored in the cookie folder."""
        self.api = await self._run(self._login)

    def _login(self) -> PyiCloudService:
        return PyiCloudService(
            self._username,
            self._password,
            self._cookie_dir,
            with_family=False,
        )

    async def async_refresh_session(self) -> None:
        """Get a new web session from the saved trusted session (no code needed).

        Apple's web session lasts about an hour. When it runs out, CloudKit
        answers 401. Build a fresh ``PyiCloudService`` from the cookie folder,
        the same way a reload does: pyicloud first checks the saved session
        token, then logs in with the token and the trust token. This is the
        same path a reload of the integration takes.

        Raises one of AUTH_ERRORS only when Apple really wants the password
        or a new code.
        """
        await self._run(self._refresh_session)

    def _refresh_session(self) -> None:
        _LOGGER.info("iCloud web session expired: renewing it from the saved session")
        api = self._login()
        if api.requires_2fa or api.requires_2sa:
            _LOGGER.warning(
                "Apple did not accept the saved session: a new code is needed"
            )
            # This exception takes only the Apple ID
            # (PyiCloud2FARequiredException also needs a response object).
            raise PyiCloud2SARequiredException(self._username)
        # Fresh service objects: the old ``reminders`` service keeps the old
        # session state, so a retry through it can fail again.
        self.api = api
        self._lists = {}
        _LOGGER.info("iCloud web session renewed without a new code")

    @property
    def requires_2fa(self) -> bool:
        """Apple is waiting for a 6-digit code (two-factor authentication)."""
        return bool(self.api and self.api.requires_2fa)

    @property
    def requires_2sa(self) -> bool:
        """Legacy two-step verification (trusted device + code)."""
        return bool(self.api and not self.api.requires_2fa and self.api.requires_2sa)

    async def async_request_2fa_code(self) -> bool:
        """Ask Apple to send a new code."""
        assert self.api is not None
        return bool(await self._run(self.api.request_2fa_code))

    async def async_validate_2fa_code(self, code: str) -> bool:
        """Check the 6-digit code; on success the session becomes trusted."""
        assert self.api is not None
        return bool(await self._run(self.api.validate_2fa_code, code))

    async def async_trusted_devices(self) -> list[dict[str, Any]]:
        """Trusted devices for legacy two-step verification."""
        assert self.api is not None
        return await self._run(lambda: list(self.api.trusted_devices or []))

    async def async_send_verification_code(self, device: dict[str, Any]) -> bool:
        """Send a legacy two-step code to ``device``."""
        assert self.api is not None
        return bool(await self._run(self.api.send_verification_code, device))

    async def async_validate_verification_code(
        self, device: dict[str, Any], code: str
    ) -> bool:
        """Check a legacy two-step code."""
        assert self.api is not None
        return bool(
            await self._run(self.api.validate_verification_code, device, code)
        )

    # -------------------------------------------------------------- reads --
    async def async_fetch_lists(self) -> list[RemindersList]:
        """All reminder lists of the account (folders excluded)."""
        return await self._run(self._fetch_lists)

    def _fetch_lists(self) -> list[RemindersList]:
        assert self.api is not None
        lists = [
            lst
            for lst in self.api.reminders.lists()
            if not lst.is_group and not lst.deleted
        ]
        self._lists = {lst.id: lst for lst in lists}
        return lists

    def _list_context(self, list_id: str) -> RemindersList | None:
        """The list a reminder belongs to, with its zone (re-read if unknown)."""
        if list_id not in self._lists:
            self._fetch_lists()
        return self._lists.get(list_id)

    async def async_snapshot(
        self, list_ids: list[str] | None, completed_days: int
    ) -> dict[str, ReminderListSnapshot]:
        """Read the selected lists (all lists when ``list_ids`` is empty)."""
        return await self._run(self._snapshot, list_ids, completed_days)

    def _snapshot(
        self, list_ids: list[str] | None, completed_days: int
    ) -> dict[str, ReminderListSnapshot]:
        assert self.api is not None
        service = self.api.reminders
        cutoff = dt_util.utcnow() - timedelta(days=completed_days)
        result: dict[str, ReminderListSnapshot] = {}
        for lst in self._fetch_lists():
            if list_ids and lst.id not in list_ids:
                continue
            try:
                # Pass the list itself: it carries the zone (private or shared).
                batch = service.list_reminders(
                    list_id=lst, include_completed=True, results_limit=200
                )
            except AUTH_ERRORS:
                raise
            except (RemindersApiError, PyiCloudAPIResponseException) as err:
                if not is_list_local_error(err):
                    raise
                # One list failing (for example a share revoked mid-poll) must
                # not take the other lists down: skip it for this poll only.
                _LOGGER.warning("Could not read list %s: %s", lst.title, err)
                continue
            result[lst.id] = ReminderListSnapshot(
                id=lst.id,
                title=lst.title,
                reminders=[
                    rem
                    for rem in batch.reminders
                    if not rem.deleted and _visible(rem, cutoff)
                ],
            )
        return result

    # ------------------------------------------------------------- writes --
    async def async_create(
        self,
        list_id: str,
        title: str,
        description: str | None,
        due: date | datetime | None,
    ) -> None:
        """Add a reminder to a list."""
        due_date, all_day, time_zone = due_to_icloud(due, self._hass.config.time_zone)
        await self._run(
            lambda: self.api.reminders.create(  # type: ignore[union-attr]
                list_id=self._list_context(list_id) or list_id,
                title=title,
                desc=description or "",
                due_date=due_date,
                all_day=all_day,
                time_zone=time_zone,
            )
        )

    async def async_update(
        self,
        list_id: str,
        reminder_id: str,
        *,
        title: Any = UNSET,
        description: Any = UNSET,
        completed: Any = UNSET,
        due: Any = UNSET,
    ) -> None:
        """Change only the fields given; leave everything else as iCloud has it.

        The item Home Assistant sends is built from the last poll, so copying
        all of it back would undo edits made on a device since then.
        """
        if due is not UNSET:
            due_fields = due_to_icloud(due, self._hass.config.time_zone)

        def _update() -> None:
            assert self.api is not None
            service = self.api.reminders
            rem = service.get(reminder_id, list_context=self._list_context(list_id))
            if rem.deleted:
                # Deleted on a device since the last poll (Recently Deleted).
                raise LookupError(f"Reminder {reminder_id} was deleted")
            if title is not UNSET:
                rem.title = title
            if description is not UNSET:
                rem.desc = description or ""
            if completed is not UNSET and completed != rem.completed:
                rem.completed = completed
                rem.completed_date = None  # pyicloud stamps "now" when completing
            if due is not UNSET:
                rem.due_date, rem.all_day, rem.time_zone = due_fields
            service.update(rem)

        await self._run(_update)

    async def async_delete(self, list_id: str, reminder_ids: list[str]) -> None:
        """Delete reminders (moved to Recently Deleted by Apple)."""

        def _delete() -> None:
            assert self.api is not None
            service = self.api.reminders
            context = self._list_context(list_id)
            for rid in reminder_ids:
                service.delete(service.get(rid, list_context=context))

        await self._run(_delete)


def _visible(rem: Reminder, cutoff: datetime) -> bool:
    """Open reminders, plus the ones completed recently."""
    if not rem.completed:
        return True
    done = rem.completed_date or rem.modified
    return done is not None and _aware(done) >= cutoff


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=dt_util.UTC)


def due_from_icloud(rem: Reminder) -> date | datetime | None:
    """Due date of a reminder as Home Assistant expects it."""
    if rem.due_date is None:
        return None
    due = _aware(rem.due_date)
    if rem.all_day:
        # All-day reminders are stored as midnight in *some* time zone (UTC or
        # the device's). Shifting by 12 h before taking the date gives the
        # right day for every zone between UTC-12 and UTC+12.
        return (due.astimezone(dt_util.UTC) + timedelta(hours=12)).date()
    return dt_util.as_local(due)


def due_to_icloud(
    due: date | datetime | None, time_zone: str | None
) -> tuple[datetime | None, bool, str | None]:
    """Home Assistant due value -> (due_date, all_day, time_zone) for iCloud."""
    if due is None:
        return None, False, None
    if isinstance(due, datetime):
        if due.tzinfo is None:
            due = due.replace(tzinfo=dt_util.get_default_time_zone())
        return due, False, time_zone
    return datetime(due.year, due.month, due.day, tzinfo=dt_util.UTC), True, None
