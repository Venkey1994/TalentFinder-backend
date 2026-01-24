"""
Utility functions for role management and display
"""

def get_role_display_name(role: str) -> str:
    """
    Get the user-friendly display name for a role.

    Args:
        role: The internal role name (e.g., 'tenant_admin', 'admin', 'recruiter')

    Returns:
        User-friendly display name (e.g., 'Owner', 'Admin', 'Recruiter')

    Examples:
        >>> get_role_display_name('tenant_admin')
        'Owner'
        >>> get_role_display_name('admin')
        'Admin'
        >>> get_role_display_name('recruiter')
        'Recruiter'
    """
    role_display_map = {
        'tenant_admin': 'Owner',  # Hidden superuser role
        'admin': 'Admin',
        'recruiter': 'Recruiter',
        'viewer': 'Viewer',
        'billing_manager': 'Billing Manager',
    }

    # Default: Capitalize the role if not in map
    return role_display_map.get(role.lower(), role.capitalize())
