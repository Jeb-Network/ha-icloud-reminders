"""iCloud Reminders: your Apple Reminders lists as Home Assistant to-do lists."""

from __future__ import annotations

import os

from pyicloud.exceptions import PyiCloudException, PyiCloudFailedLoginException
from requests.exceptions import RequestException

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

from .api import RemindersClient
from .const import DOMAIN, STORAGE_DIR
from .coordinator import IcloudRemindersConfigEntry, RemindersCoordinator

PLATFORMS: list[Platform] = [Platform.TODO]


def cookie_dir(hass: HomeAssistant) -> str:
    """Folder holding pyicloud's trusted-session cookies."""
    return hass.config.path(".storage", STORAGE_DIR)


async def async_setup_entry(hass: HomeAssistant, entry: IcloudRemindersConfigEntry) -> bool:
    """Sign in with the stored session and start polling."""
    path = cookie_dir(hass)
    await hass.async_add_executor_job(lambda: os.makedirs(path, mode=0o700, exist_ok=True))

    client = RemindersClient(
        hass, entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD], path
    )
    try:
        await client.async_login()
    except PyiCloudFailedLoginException as err:
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="auth_expired"
        ) from err
    except (PyiCloudException, RequestException) as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_connect",
            translation_placeholders={"error": str(err)},
        ) from err

    if client.requires_2fa or client.requires_2sa:
        # The stored session is no longer trusted: a new code is needed.
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="auth_expired"
        )

    coordinator = RemindersCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def _async_options_updated(
    hass: HomeAssistant, entry: IcloudRemindersConfigEntry
) -> None:
    """Lists or refresh rate changed: reload."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: IcloudRemindersConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
