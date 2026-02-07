"""
Permission cascading and dependency management.

When a parent permission is removed, automatically remove all child permissions.
When a permission is added, automatically add required dependencies.
"""

from typing import List, Set

# Define permission groups - parent permissions and their children
PERMISSION_GROUPS = {
    # Internal Database - if parent removed, remove all children
    "internal_db:access": [
        "internal_db:read",
        "internal_db:create",
        "internal_db:update",
        "internal_db:delete",
    ],

    # Job Descriptions - if parent removed, remove all children
    "jd:manage": [
        "jd:read",
        "jd:create",
        "jd:update",
        "jd:delete",
    ],

    # Resumes - if parent removed, remove all children
    "resumes:manage": [
        "resumes:read",
        "resumes:create",
        "resumes:upload",
        "resumes:update",
        "resumes:delete",
    ],

    # Assessments - if parent removed, remove all children
    "assessments:manage": [
        "assessments:read",
        "assessments:create",
        "assessments:update",
        "assessments:delete",
    ],
}

# Define permission dependencies - if permission A requires B, removing B should remove A
PERMISSION_DEPENDENCIES = {
    # AI Talent Match requires Internal DB access
    "ai_match:run": ["internal_db:read"],
    "ai_match:apply": ["ai_match:run", "internal_db:read"],

    # Resume Scoring requires JD and Resume access
    "scoring:score": ["jd:read", "resumes:read"],
    "scoring:export": ["scoring:read"],

    # Assessments require JD access
    "assessments:create": ["jd:read"],
    "assessments:update": ["assessments:read"],
    "assessments:delete": ["assessments:read"],

    # CRUD hierarchy - delete requires read
    "jd:delete": ["jd:read"],
    "jd:update": ["jd:read"],
    "jd:create": ["jd:read"],

    "resumes:delete": ["resumes:read"],
    "resumes:update": ["resumes:read"],
    "resumes:create": ["resumes:read"],

    "internal_db:delete": ["internal_db:read"],
    "internal_db:update": ["internal_db:read"],
    "internal_db:create": ["internal_db:read"],

    "assessments:delete": ["assessments:read"],
    "assessments:update": ["assessments:read"],
}


def get_permissions_to_remove(
    removed_permission_codes: List[str],
    current_permission_codes: List[str]
) -> List[str]:
    """
    Calculate which permissions should be automatically removed based on cascading rules.

    Args:
        removed_permission_codes: Permissions being removed by admin
        current_permission_codes: Current permissions the user/role has

    Returns:
        List of additional permission codes that should be removed
    """
    additional_removals = set()

    for removed_perm in removed_permission_codes:
        # Check if this is a parent permission with children
        if removed_perm in PERMISSION_GROUPS:
            children = PERMISSION_GROUPS[removed_perm]
            for child in children:
                if child in current_permission_codes:
                    additional_removals.add(child)
                    print(f"[CASCADE] {removed_perm} removed → also removing child: {child}")

        # Check if other permissions depend on this one
        for perm, deps in PERMISSION_DEPENDENCIES.items():
            if removed_perm in deps and perm in current_permission_codes:
                additional_removals.add(perm)
                print(f"[CASCADE] {removed_perm} removed → also removing dependent: {perm}")

    return list(additional_removals)


def get_permissions_to_add(
    added_permission_codes: List[str],
    current_permission_codes: List[str]
) -> List[str]:
    """
    Calculate which permissions should be automatically added based on dependency rules.

    Args:
        added_permission_codes: Permissions being added by admin
        current_permission_codes: Current permissions the user/role has

    Returns:
        List of additional permission codes that should be added
    """
    additional_additions = set()

    for added_perm in added_permission_codes:
        # Check if this permission has required dependencies
        if added_perm in PERMISSION_DEPENDENCIES:
            deps = PERMISSION_DEPENDENCIES[added_perm]
            for dep in deps:
                if dep not in current_permission_codes and dep not in added_permission_codes:
                    additional_additions.add(dep)
                    print(f"[CASCADE] {added_perm} added → also adding required: {dep}")

    return list(additional_additions)


def validate_and_cascade_permissions(
    new_permission_codes: List[str],
    old_permission_codes: List[str]
) -> tuple[List[str], List[str]]:
    """
    Validate permission changes and apply cascading rules.

    Args:
        new_permission_codes: New permissions being set
        old_permission_codes: Current permissions

    Returns:
        Tuple of (final_permission_codes, warnings)
    """
    warnings = []

    # Find what's being added and removed
    new_set = set(new_permission_codes)
    old_set = set(old_permission_codes)

    added = list(new_set - old_set)
    removed = list(old_set - new_set)

    # Get cascading additions
    cascade_add = get_permissions_to_add(added, list(old_set))
    if cascade_add:
        warnings.append(f"Auto-added required permissions: {', '.join(cascade_add)}")

    # Get cascading removals
    cascade_remove = get_permissions_to_remove(removed, list(old_set))
    if cascade_remove:
        warnings.append(f"Auto-removed dependent permissions: {', '.join(cascade_remove)}")

    # Apply cascading
    final_permissions = new_set.copy()
    final_permissions.update(cascade_add)
    final_permissions = final_permissions - set(cascade_remove)

    return list(final_permissions), warnings


async def get_permission_codes_from_ids(db, permission_ids: List[int]) -> List[str]:
    """Helper to convert permission IDs to codes"""
    from sqlalchemy import text

    if not permission_ids:
        return []

    result = await db.execute(
        text("SELECT code FROM permissions WHERE id = ANY(:perm_ids)"),
        {"perm_ids": permission_ids}
    )
    return [row[0] for row in result.fetchall()]


async def get_permission_ids_from_codes(db, permission_codes: List[str]) -> List[int]:
    """Helper to convert permission codes to IDs"""
    from sqlalchemy import text

    if not permission_codes:
        return []

    result = await db.execute(
        text("SELECT id FROM permissions WHERE code = ANY(:perm_codes)"),
        {"perm_codes": permission_codes}
    )
    return [row[0] for row in result.fetchall()]
