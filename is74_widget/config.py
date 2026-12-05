"""Static configuration: API endpoints, timeouts and on-disk locations."""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "Is74Widget"
APP_VERSION = "1.0.0"
USER_AGENT = f"Is74Widget/{APP_VERSION} (+windows)"

API_BASE_URL = "https://api.is74.ru"
AUTH_PATH = "/auth/mobile"
TOKEN_CHECK_PATH = "/token/check"
DOMOFONS_PATH = "/domofon/relays"

# Split connect/read timeouts. No automatic retries: an open command must never
# be replayed, otherwise a door could be opened twice.
CONNECT_TIMEOUT = 5.0
READ_TIMEOUT = 10.0
MAX_RETRIES = 0


def app_data_dir() -> Path:
    """Return %APPDATA%\\Is74Widget, or a POSIX equivalent for development runs."""
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / APP_NAME
    return Path.home() / ".config" / APP_NAME


APP_DATA_DIR = app_data_dir()
SESSION_FILE = APP_DATA_DIR / "session.json"
KEY_FILE = APP_DATA_DIR / "session.key"
