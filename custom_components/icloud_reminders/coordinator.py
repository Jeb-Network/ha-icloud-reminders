"""Polls iCloud for the reminders of the selected lists."""

from __future__ import annotations

from datetime import timedelta
import logging

from pyicloud.exceptions import (
    PyiCloudException,
    PyiCloudServiceNotActivatedException,
    PyiCloudServiceUnavailable,
)
from pyicloud.services.reminders.client import RemindersApiError
from requests.exceptions import RequestException

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from pyicloud.services.reminders.client import RemindersAuthError

from .api import AUTH_ERRORS, ReminderListSnapshot, RemindersClient, is_session_expired
from .const import (
    CONF_COMPLETED_DAYS,
    CONF_LISTS,
    CONF_SCAN_INTERVAL,
    DEFAULT_COMPLETED_DAYS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

# Polls in a row where iCloud refuses a session that was just renewed without
# a code. After this many, ask the user to sign in again.
MAX_REFUSALS_AFTER_RENEWAL = 3


def is_session_lost(err: BaseException) -> bool:
    """True when iCloud refused the web session (CloudKit 401/403, or 401/421)."""
    return isinstance(err, RemindersAuthError) or is_session_expired(err)


type IcloudRemindersConfigEntry = ConfigEntry[RemindersCoordinator]


class RemindersCoordinator(DataUpdateCoordinator[dict[str, ReminderListSnapshot]]):
    """Keeps a snapshot of every selected Reminders list."""

    config_entry: IcloudRemindersConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: IcloudRemindersConfigEntry,
        client: RemindersClient,
    ) -> None:
        """Initialise the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(
                seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
        )
        self.client = client
        self._refused_after_renewal = 0

    async def _async_update_data(self) -> dict[str, ReminderListSnapshot]:
        try:
            try:
                data = await self._async_snapshot()
            except (*AUTH_ERRORS, PyiCloudException) as err:
                if not is_session_lost(err):
                    raise
                # Apple's web session lasts about an hour, and CloudKit then
                # answers 401. That is not Apple ending the trusted session:
                # renew from the saved session first. Only a renewal that
                # Apple refuses asks the user for a new code.
                _LOGGER.info("iCloud refused the web session (%s): renewing", err)
                await self.client.async_refresh_session()
                try:
                    data = await self._async_snapshot()
                except (*AUTH_ERRORS, PyiCloudException) as retry_err:
                    if not is_session_lost(retry_err):
                        raise
                    # Renewed, and still refused. Try again next poll; ask for
                    # a code only if this keeps happening.
                    self._refused_after_renewal += 1
                    _LOGGER.warning(
                        "iCloud still refused the renewed session (%s), %s time(s) in a row",
                        retry_err,
                        self._refused_after_renewal,
                    )
                    if self._refused_after_renewal >= MAX_REFUSALS_AFTER_RENEWAL:
                        raise ConfigEntryAuthFailed(
                            translation_domain=DOMAIN, translation_key="auth_expired"
                        ) from retry_err
                    raise UpdateFailed(
                        translation_domain=DOMAIN,
                        translation_key="update_failed",
                        translation_placeholders={"error": str(retry_err)},
                    ) from retry_err
        except ConfigEntryAuthFailed:
            raise
        except UpdateFailed:
            raise
        except AUTH_ERRORS as err:
            # The renewal itself was refused: Apple wants a new code. Home
            # Assistant shows a "Reconfigure" notification.
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="auth_expired"
            ) from err
        except (PyiCloudServiceNotActivatedException, PyiCloudServiceUnavailable) as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="reminders_unavailable"
            ) from err
        except (PyiCloudException, RemindersApiError, RequestException) as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        self._refused_after_renewal = 0
        return data

    async def _async_snapshot(self) -> dict[str, ReminderListSnapshot]:
        options = self.config_entry.options
        return await self.client.async_snapshot(
            options.get(CONF_LISTS) or None,
            options.get(CONF_COMPLETED_DAYS, DEFAULT_COMPLETED_DAYS),
        )
