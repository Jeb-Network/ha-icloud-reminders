"""Config flow: sign-in, 6-digit code, lists, re-authentication, options."""

from __future__ import annotations

from pyicloud.exceptions import PyiCloudServiceNotActivatedException
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.icloud_reminders.const import (
    CONF_COMPLETED_DAYS,
    CONF_LISTS,
    CONF_REQUEST_NEW_CODE,
    CONF_SCAN_INTERVAL,
    CONF_VERIFICATION_CODE,
    DOMAIN,
)
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from . import fake_icloud

USER = {CONF_USERNAME: " User@Example.com ", CONF_PASSWORD: fake_icloud.GOOD_PASSWORD}


async def test_full_flow_with_code(hass: HomeAssistant) -> None:
    """Password, wrong code, right code, pick lists → entry."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER)
    assert result["step_id"] == "verification_code"

    # asking for a new code keeps the form open
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_REQUEST_NEW_CODE: True}
    )
    assert result["step_id"] == "verification_code"
    assert result["errors"] == {}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_VERIFICATION_CODE: "000000"}
    )
    assert result["errors"] == {"base": "invalid_code"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_VERIFICATION_CODE: "123 456"}
    )
    assert result["step_id"] == "lists"
    # folders are not offered
    options = result["data_schema"].schema[CONF_LISTS].config["options"]
    assert [o["label"] for o in options] == ["Courses", "Maison"]

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_LISTS: []})
    assert result["errors"] == {CONF_LISTS: "no_list"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_LISTS: ["List/COURSES"]}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "User@Example.com"
    assert result["data"] == {
        CONF_USERNAME: "User@Example.com",
        CONF_PASSWORD: fake_icloud.GOOD_PASSWORD,
    }
    assert result["options"][CONF_LISTS] == ["List/COURSES"]
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.unique_id == "user@example.com"
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("todo.courses") is not None
    assert hass.states.get("todo.maison") is None


async def test_invalid_password(hass: HomeAssistant) -> None:
    """Wrong password → error on the first form."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: "a@b.c", CONF_PASSWORD: "nope"}
    )
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "invalid_auth"}


async def test_reminders_refused(hass: HomeAssistant, fake_account) -> None:
    """Signed in but Reminders refused (ADP / web access off) → explained abort."""
    fake_account.trusted = True
    fake_account.reminders_error = PyiCloudServiceNotActivatedException("nope")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reminders_unavailable"


async def test_already_configured(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    """Same Apple Account twice → abort."""
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: "USER@example.com", CONF_PASSWORD: "x"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_session_expired_then_reauth(
    hass: HomeAssistant, config_entry: MockConfigEntry, fake_account
) -> None:
    """Untrusted session at start-up → reauth flow → new code → reloaded."""
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_ERROR

    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert len(flows) == 1
    flow_id = flows[0]["flow_id"]
    assert flows[0]["context"]["source"] == "reauth"

    # empty password = keep the stored one
    result = await hass.config_entries.flow.async_configure(flow_id, {})
    assert result["step_id"] == "verification_code"
    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_VERIFICATION_CODE: fake_icloud.GOOD_CODE}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.state is ConfigEntryState.LOADED
    assert hass.states.get("todo.courses") is not None


async def test_options(hass: HomeAssistant, config_entry: MockConfigEntry, fake_account) -> None:
    """Options change the lists and reload the entry."""
    fake_account.trusted = True
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("todo.maison") is not None

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_LISTS: ["List/COURSES"], CONF_COMPLETED_DAYS: 0, CONF_SCAN_INTERVAL: 120},
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == {
        CONF_LISTS: ["List/COURSES"],
        CONF_COMPLETED_DAYS: 0,
        CONF_SCAN_INTERVAL: 120,
    }
    # the recently completed "Café" is now hidden, "todo.maison" gone
    state = hass.states.get("todo.maison")
    assert state is None or state.state == "unavailable"
    assert hass.states.get("todo.courses").state == "2"
