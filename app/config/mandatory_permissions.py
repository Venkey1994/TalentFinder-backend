"""Mandatory baseline permissions that CANNOT be removed from roles

These are VIEW-ONLY permissions that ensure every user has basic access:
- JD View (jd:read) - View job descriptions only (no create/edit/delete)
- My Resumes View (my_resumes:read) - View own resumes only (no create/edit/delete)
- Dashboard View (analytics:read) - View analytics dashboard
- Support (support:read) - Access support features
"""

# ✅ BASELINE PERMISSIONS - ALWAYS ENABLED FOR ALL USERS (Cannot be toggled off)
# These are VIEW-ONLY - No create/edit/delete permissions are mandatory
BASELINE_PERMISSIONS = [
    "jd:read",              # JD View ONLY - DEFAULT (no create/edit/delete)
    "my_resumes:read",      # My Resumes View ONLY - DEFAULT (no create/edit/delete)
    "analytics:read",       # Dashboard View - DEFAULT
    "support:read",         # Support - DEFAULT (accessible to all)
]

MANDATORY_PERMISSIONS_BY_ROLE = {
    "viewer": [
        # Baseline permissions (inherited from BASELINE_PERMISSIONS)
        "jd:read",          # ✅ DEFAULT - Cannot disable
        "my_resumes:read",  # ✅ DEFAULT - Cannot disable
        "analytics:read",   # ✅ DEFAULT - Cannot disable
        "support:read",     # ✅ DEFAULT - Cannot disable
    ],
    "recruiter": [
        # Baseline permissions - ONLY VIEW (no create/edit/delete)
        "jd:read",          # ✅ DEFAULT - Cannot disable (JD View only)
        "my_resumes:read",  # ✅ DEFAULT - Cannot disable (My Resumes View only)
        "analytics:read",   # ✅ DEFAULT - Cannot disable (Dashboard View only)
        "support:read",     # ✅ DEFAULT - Cannot disable (Support access)
    ],
    "standard_user": [
        # Baseline permissions
        "jd:read",          # ✅ DEFAULT - Cannot disable
        "my_resumes:read",  # ✅ DEFAULT - Cannot disable
        "analytics:read",   # ✅ DEFAULT - Cannot disable
        "support:read",     # ✅ DEFAULT - Cannot disable
    ],
    "billing_manager": [
        # Baseline permissions - ONLY VIEW
        "jd:read",          # ✅ DEFAULT - Cannot disable (JD View only)
        "my_resumes:read",  # ✅ DEFAULT - Cannot disable (My Resumes View only)
        "analytics:read",   # ✅ DEFAULT - Cannot disable (Dashboard View only)
        "support:read",     # ✅ DEFAULT - Cannot disable (Support access)
    ],
    "admin": [
        # Baseline permissions (even admin needs these)
        "jd:read",          # ✅ DEFAULT - Cannot disable
        "my_resumes:read",  # ✅ DEFAULT - Cannot disable
        "analytics:read",   # ✅ DEFAULT - Cannot disable
        "support:read",     # ✅ DEFAULT - Cannot disable
    ],
}

def get_mandatory_permissions(role_code: str) -> list[str]:
    """
    Get mandatory permissions for a role.
    Includes both baseline (all users) and role-specific mandatory permissions.

    Args:
        role_code: The role code (e.g., 'viewer', 'recruiter')

    Returns:
        List of mandatory permission codes that must be assigned to this role
    """
    # Get role-specific mandatory permissions
    role_permissions = MANDATORY_PERMISSIONS_BY_ROLE.get(role_code, [])

    # Combine with baseline permissions (ensuring no duplicates)
    all_mandatory = list(set(BASELINE_PERMISSIONS + role_permissions))

    return all_mandatory

def get_baseline_permissions() -> list[str]:
    """
    Get baseline permissions that ALL users must have (cannot be toggled off).

    Returns:
        List of baseline permission codes
    """
    return BASELINE_PERMISSIONS.copy()

def validate_role_permissions(role_code: str, permission_codes: list[str]) -> tuple[bool, str]:
    """
    Validate that a role has all its mandatory permissions.

    Args:
        role_code: The role code being validated
        permission_codes: List of permission codes currently assigned

    Returns:
        Tuple of (is_valid, error_message)
        - is_valid: True if all mandatory permissions are present
        - error_message: Empty string if valid, otherwise describes missing permissions
    """
    mandatory = get_mandatory_permissions(role_code)
    missing = set(mandatory) - set(permission_codes)
    if missing:
        return False, f"Role '{role_code}' missing mandatory permissions: {sorted(missing)}"
    return True, ""
