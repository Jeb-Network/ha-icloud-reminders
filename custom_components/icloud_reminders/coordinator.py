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

from .api import AUTH_ERRORS, ReminderListSnapshot, RemindersClient
from .const import (
    CONF_COMPLETED_DAYS,
    CONF_LISTS,
    CONF_SCAN_INTERVAL,
    DEFAULT_COMPLETED_DAYS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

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

    async def _async_update_data(self) -> dict[str, ReminderListSnapshot]:
        options = self.config_entry.options
        try:
            return await self.client.async_snapshot(
                options.get(CONF_LISTS) or None,
                options.get(CONF_COMPLETED_DAYS, DEFAULT_COMPLETED_DAYS),
            )
        except AUTH_ERRORS as err:
            # Apple ended the trusted session: Home Assistant shows a
            # "Reconfigure" notification that asks for a new 6-digit code.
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
