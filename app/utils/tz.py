"""
Application Timezone Utility
To switch timezone for the entire application, change only TIMEZONE below.
Examples:
    ZoneInfo("Asia/Kolkata")  -> IST (+05:30)
    ZoneInfo("UTC")           -> UTC
"""
from zoneinfo import ZoneInfo
from datetime import datetime

# --- Change this one line to switch app-wide timezone ---
TIMEZONE = ZoneInfo("Asia/Kolkata")
# --------------------------------------------------------


def tz_now() -> datetime:
    """Return current naive datetime in APP timezone (for DB storage)."""
    return datetime.now(TIMEZONE).replace(tzinfo=None)
