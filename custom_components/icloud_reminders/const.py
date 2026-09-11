"""Constants for the iCloud Reminders integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "icloud_reminders"

# pyicloud keeps its session cookies here, under <config>/.storage/
STORAGE_DIR: Final = "icloud_reminders"

CONF_LISTS: Final = "lists"
CONF_COMPLETED_DAYS: Final = "completed_days"
CONF_SCAN_INTERVAL: Final = "scan_interval"
CONF_VERIFICATION_CODE: Final = "verification_code"
CONF_REQUEST_NEW_CODE: Final = "request_new_code"
CONF_TRUSTED_DEVICE: Final = "trusted_device"

# Completed reminders are kept visible in Home Assistant for this many days,
# then hidden (they stay in Apple Reminders).
DEFAULT_COMPLETED_DAYS: Final = 2
DEFAULT_SCAN_INTERVAL: Final = 60  # seconds
MIN_SCAN_INTERVAL: Final = 30
MAX_SCAN_INTERVAL: Final = 3600
