"""
Application Timezone Utility
To switch timezone for the entire application, change only TIMEZONE below.
Examples:
    ZoneInfo("Asia/Kolkata")  -> IST (+05:30)
    ZoneInfo("UTC")           -> UTC
"""
from zoneinfo import ZoneInfo
from datetime import datetime
from typing import Optional

# --- Change this one line to switch app-wide timezone ---
TIMEZONE = ZoneInfo("Asia/Kolkata")
# --------------------------------------------------------


def tz_now() -> datetime:
    """Return current naive datetime in APP timezone (for DB storage)."""
    return datetime.now(TIMEZONE).replace(tzinfo=None)


def format_ist(dt: Optional[datetime], fmt: str = "%d %b %Y, %I:%M %p") -> str:
    """
    Format a datetime for display in the app timezone (IST by default).

    - If dt is naive (no tzinfo), it is assumed to already be in APP timezone.
    - If dt is UTC-aware, it is converted to APP timezone first.
    - Returns 'N/A' if dt is None.

    Usage:
        from app.utils.tz import format_ist
        format_ist(some_datetime)          # "05 Mar 2026, 02:30 PM"
        format_ist(some_datetime, "%d/%m/%Y")  # "05/03/2026"
    """
    if dt is None:
        return "N/A"
    if dt.tzinfo is None:
        # Naive — treat as already in APP timezone
        aware = dt.replace(tzinfo=TIMEZONE)
    else:
        # Aware (e.g. UTC) — convert to APP timezone
        aware = dt.astimezone(TIMEZONE)
    return aware.strftime(fmt)
