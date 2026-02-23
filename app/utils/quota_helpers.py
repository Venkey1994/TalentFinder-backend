"""
Quota Value Helpers
Shared utilities for handling quota values that can be integers or "unlimited" strings.
Used across plan_upgrade, plan_downgrade, subscription, and other services.
"""
def sanitize_quota_value(value, default="0") -> str:
    """Sanitize quota values for database storage in VARCHAR(20) columns.

    Always returns str because asyncpg requires exact type matching:
    - VARCHAR columns need str values (int is rejected by asyncpg)

    Examples:
        sanitize_quota_value(100)         -> "100"
        sanitize_quota_value("unlimited") -> "unlimited"
        sanitize_quota_value(-1)          -> "unlimited"
        sanitize_quota_value(None, "5")   -> "5"
        sanitize_quota_value("10")        -> "10"
        sanitize_quota_value(None, "0")   -> "0"
    """
    if value is None:
        if isinstance(default, int):
            return "unlimited" if default == -1 else str(default)
        if isinstance(default, str):
            d = default.strip().lower()
            if d in ("unlimited", "-1"):
                return "unlimited"
            try:
                return str(int(d))
            except (ValueError, TypeError):
                return "0"
        return "0"

    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("unlimited", "-1"):
            return "unlimited"
        if s == "":
            return sanitize_quota_value(None, default)
        try:
            return str(int(s))
        except (ValueError, TypeError):
            return sanitize_quota_value(None, default)

    if isinstance(value, (int, float)):
        if int(value) == -1:
            return "unlimited"
        return str(int(value))

    return sanitize_quota_value(None, default)


def parse_quota_limit(value, default: int = 0) -> int:
    """Parse a quota value from a column for numeric comparison.
    Returns int for numeric values, -1 for unlimited, default for None/invalid.
    Used when READING from company_settings quota columns.

    Examples:
        parse_quota_limit("100")       -> 100
        parse_quota_limit("unlimited") -> -1
        parse_quota_limit(None, 5)     -> 5
        parse_quota_limit("5")         -> 5
        parse_quota_limit(100)         -> 100
    """
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value).strip().lower()
    if s in ("unlimited", "-1"):
        return -1
    try:
        return int(s)
    except (ValueError, TypeError):
        return default


def is_unlimited(value) -> bool:
    """Check if a quota value represents unlimited.

    Examples:
        is_unlimited("unlimited") -> True
        is_unlimited(-1)          -> True
        is_unlimited("100")       -> False
    """
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return int(value) == -1
    s = str(value).strip().lower()
    return s in ("unlimited", "-1")
