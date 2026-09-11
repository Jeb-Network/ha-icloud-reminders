"""Shared fixtures."""

from __future__ import annotations

from collections.abc import Generator
import sys
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.icloud_reminders.const import (
    CONF_COMPLETED_DAYS,
    CONF_LISTS,
    CONF_SCAN_INTERVAL,
    DOMAIN,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME

from . import fake_icloud


if sys.platform == "win32":
    # Development on Windows only: asyncio needs a local socket pair there,
    # which Home Assistant's socket guard blocks. CI runs on Linux.
    import pytest_socket

    pytest_socket.disable_socket = lambda *args, **kwargs: None


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Allow loading custom_components/ in tests."""
    return


@pytest.fixture(autouse=True)
def fake_account() -> Generator[type[fake_icloud.FakeAccount]]:
    """Replace pyicloud by the in-memory fake account."""
    fake_icloud.reset()
    with patch(
        "custom_components.icloud_reminders.api.PyiCloudService",
        fake_icloud.FakeAccount,
    ):
        yield fake_icloud.FakeAccount


@pytest.fixture
def config_entry() -> MockConfigEntry:
    """An already configured account showing both lists."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="user@example.com",
        unique_id="user@example.com",
        data={CONF_USERNAME: "user@example.com", CONF_PASSWORD: fake_icloud.GOOD_PASSWORD},
        options={
            CONF_LISTS: ["List/COURSES", "List/MAISON"],
            CONF_COMPLETED_DAYS: 2,
            CONF_SCAN_INTERVAL: 60,
        },
    )
