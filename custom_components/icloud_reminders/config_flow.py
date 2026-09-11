"""Config flow: Apple Account, 6-digit code, then the lists to show."""

from __future__ import annotations

from collections.abc import Mapping
import logging
import os
from typing import Any

from pyicloud.exceptions import (
    PyiCloudAcceptTermsException,
    PyiCloudException,
    PyiCloudFailedLoginException,
    PyiCloudServiceNotActivatedException,
    PyiCloudServiceUnavailable,
)
from pyicloud.services.reminders.client import RemindersApiError
from requests.exceptions import RequestException
import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from . import cookie_dir
from .api import AUTH_ERRORS, RemindersClient
from .const import (
    CONF_COMPLETED_DAYS,
    CONF_LISTS,
    CONF_REQUEST_NEW_CODE,
    CONF_SCAN_INTERVAL,
    CONF_TRUSTED_DEVICE,
    CONF_VERIFICATION_CODE,
    DEFAULT_COMPLETED_DAYS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .coordinator import IcloudRemindersConfigEntry

_LOGGER = logging.getLogger(__name__)

_PASSWORD = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
)
USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): TextSelector(
            TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
        ),
        vol.Required(CONF_PASSWORD): _PASSWORD,
    }
)
CODE_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_VERIFICATION_CODE): TextSelector(
            TextSelectorConfig(autocomplete="one-time-code")
        ),
        vol.Optional(CONF_REQUEST_NEW_CODE, default=False): BooleanSelector(),
    }
)


def _lists_selector(lists: dict[str, str]) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[SelectOptionDict(value=k, label=v) for k, v in lists.items()],
            multiple=True,
            mode=SelectSelectorMode.LIST,
        )
    )


class IcloudRemindersConfigFlow(ConfigFlow, domain=DOMAIN):
    """Sign in to an Apple Account and pick the Reminders lists."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialise the flow."""
        self._username = ""
        self._password = ""
        self._client: RemindersClient | None = None
        self._lists: dict[str, str] = {}
        self._devices: list[dict[str, Any]] = []
        self._device: dict[str, Any] | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: IcloudRemindersConfigEntry) -> OptionsFlow:
        """Options: lists, completed items, refresh rate."""
        return IcloudRemindersOptionsFlow()

    # ------------------------------------------------------------- steps ---
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Apple Account e-mail and password."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._username = user_input[CONF_USERNAME].strip()
            self._password = user_input[CONF_PASSWORD]
            await self.async_set_unique_id(self._username.lower())
            self._abort_if_unique_id_configured()
            if not (errors := await self._async_login()):
                return await self._async_after_login()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA, {CONF_USERNAME: self._username} if self._username else {}
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Apple ended the trusted session."""
        self._username = entry_data[CONF_USERNAME]
        self._password = entry_data[CONF_PASSWORD]
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Sign in again; the password field may stay empty."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(CONF_PASSWORD):
                self._password = user_input[CONF_PASSWORD]
            if not (errors := await self._async_login()):
                return await self._async_after_login()
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Optional(CONF_PASSWORD): _PASSWORD}),
            description_placeholders={"username": self._username},
            errors=errors,
        )

    async def async_step_verification_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The 6-digit code shown on the iPhone / iPad / Mac."""
        errors: dict[str, str] = {}
        assert self._client is not None
        if user_input is not None:
            code = (user_input.get(CONF_VERIFICATION_CODE) or "").replace(" ", "")
            if user_input.get(CONF_REQUEST_NEW_CODE):
                if not await self._safe(self._client.async_request_2fa_code()):
                    errors["base"] = "send_code_failed"
            elif not code:
                errors["base"] = "invalid_code"
            elif await self._safe(self._client.async_validate_2fa_code(code)):
                return await self._async_after_login()
            else:
                # Do not ask Apple for a new code here: the one on screen may
                # still be valid, and new requests invalidate the previous one.
                errors["base"] = "invalid_code"
        return self.async_show_form(
            step_id="verification_code",
            data_schema=CODE_SCHEMA,
            description_placeholders={"username": self._username},
            errors=errors,
        )

    async def async_step_trusted_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Legacy two-step verification: choose where to send the code."""
        errors: dict[str, str] = {}
        assert self._client is not None
        if not self._devices:
            self._devices = await self._client.async_trusted_devices()
        choices = {
            str(i): dev.get("deviceName") or f"SMS {dev.get('phoneNumber', '')}"
            for i, dev in enumerate(self._devices)
        }
        if user_input is not None:
            self._device = self._devices[int(user_input[CONF_TRUSTED_DEVICE])]
            if await self._safe(self._client.async_send_verification_code(self._device)):
                return await self.async_step_legacy_code()
            errors["base"] = "send_code_failed"
        return self.async_show_form(
            step_id="trusted_device",
            data_schema=vol.Schema({vol.Required(CONF_TRUSTED_DEVICE): vol.In(choices)}),
            errors=errors,
        )

    async def async_step_legacy_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Legacy two-step verification code."""
        errors: dict[str, str] = {}
        assert self._client is not None and self._device is not None
        if user_input is not None:
            code = user_input[CONF_VERIFICATION_CODE].replace(" ", "")
            if await self._safe(
                self._client.async_validate_verification_code(self._device, code)
            ):
                return await self._async_after_login()
            errors["base"] = "invalid_code"
        return self.async_show_form(
            step_id="legacy_code",
            data_schema=vol.Schema({vol.Required(CONF_VERIFICATION_CODE): str}),
            errors=errors,
        )

    async def async_step_lists(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Which Reminders lists become to-do lists."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input[CONF_LISTS]:
                return self.async_create_entry(
                    title=self._username,
                    data={CONF_USERNAME: self._username, CONF_PASSWORD: self._password},
                    options={
                        CONF_LISTS: user_input[CONF_LISTS],
                        CONF_COMPLETED_DAYS: DEFAULT_COMPLETED_DAYS,
                        CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL,
                    },
                )
            errors[CONF_LISTS] = "no_list"
        return self.async_show_form(
            step_id="lists",
            data_schema=vol.Schema(
                {vol.Required(CONF_LISTS, default=list(self._lists)): _lists_selector(self._lists)}
            ),
            errors=errors,
        )

    # ----------------------------------------------------------- helpers ---
    @staticmethod
    async def _safe(coro: Any) -> bool:
        """Run a 2FA helper; an iCloud error counts as a failure."""
        try:
            return bool(await coro)
        except (PyiCloudException, RequestException) as err:
            _LOGGER.warning("iCloud verification step failed: %s", err)
            return False

    async def _async_login(self) -> dict[str, str]:
        """Sign in; returns form errors (empty on success)."""
        path = cookie_dir(self.hass)
        await self.hass.async_add_executor_job(
            lambda: os.makedirs(path, mode=0o700, exist_ok=True)
        )
        self._client = RemindersClient(self.hass, self._username, self._password, path)
        self._devices, self._device = [], None
        try:
            await self._client.async_login()
        except PyiCloudFailedLoginException:
            return {"base": "invalid_auth"}
        except PyiCloudAcceptTermsException:
            return {"base": "accept_terms"}
        except (PyiCloudException, RequestException) as err:
            _LOGGER.warning("Cannot reach iCloud: %s", err)
            return {"base": "cannot_connect"}
        except Exception:
            _LOGGER.exception("Unexpected error while signing in to iCloud")
            return {"base": "unknown"}
        return {}

    async def _async_after_login(self) -> ConfigFlowResult:
        """Ask for a code if needed, then check that Reminders is readable."""
        assert self._client is not None
        if self._client.requires_2fa:
            return await self.async_step_verification_code()
        if self._client.requires_2sa:
            return await self.async_step_trusted_device()
        try:
            lists = await self._client.async_fetch_lists()
        except (
            *AUTH_ERRORS,
            PyiCloudServiceNotActivatedException,
            PyiCloudServiceUnavailable,
        ) as err:
            # Signed in, but Apple refuses the Reminders data: usually Advanced
            # Data Protection, or "Access iCloud Data on the Web" turned off.
            _LOGGER.warning("iCloud Reminders not accessible: %s", err)
            return self.async_abort(reason="reminders_unavailable")
        except (PyiCloudException, RemindersApiError, RequestException) as err:
            _LOGGER.warning("Cannot read iCloud Reminders: %s", err)
            return self.async_abort(reason="cannot_connect")
        self._lists = {lst.id: lst.title for lst in lists}

        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(), data_updates={CONF_PASSWORD: self._password}
            )
        if not self._lists:
            return self.async_abort(reason="no_lists")
        return await self.async_step_lists()


class IcloudRemindersOptionsFlow(OptionsFlow):
    """Change the lists, completed-items window and refresh rate."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Single options form."""
        entry: IcloudRemindersConfigEntry = self.config_entry
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input[CONF_LISTS]:
                return self.async_create_entry(
                    data={
                        CONF_LISTS: user_input[CONF_LISTS],
                        CONF_COMPLETED_DAYS: int(user_input[CONF_COMPLETED_DAYS]),
                        CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                    }
                )
            errors[CONF_LISTS] = "no_list"

        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        try:
            lists = await entry.runtime_data.client.async_fetch_lists()
        except (PyiCloudException, RemindersApiError, RequestException):
            return self.async_abort(reason="cannot_connect")
        names = {lst.id: lst.title for lst in lists}
        current = [i for i in (entry.options.get(CONF_LISTS) or names) if i in names]
        schema = vol.Schema(
            {
                vol.Required(CONF_LISTS, default=current): _lists_selector(names),
                vol.Required(
                    CONF_COMPLETED_DAYS,
                    default=entry.options.get(CONF_COMPLETED_DAYS, DEFAULT_COMPLETED_DAYS),
                ): NumberSelector(
                    NumberSelectorConfig(min=0, max=30, step=1, mode=NumberSelectorMode.BOX)
                ),
                vol.Required(
                    CONF_SCAN_INTERVAL,
                    default=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL,
                        max=MAX_SCAN_INTERVAL,
                        step=10,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
