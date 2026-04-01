"""Permission dependency definitions and validation"""

PERMISSION_DEPENDENCIES = {
    # ===== AI Features =====
    # AI Talent Match requires both Internal DB and JD access
    "ai_match:run": ["internal_db:read", "jd:read"],
    "ai_match:apply": ["ai_match:run", "internal_db:read"],

    # Resume Scoring requires JD and Resume access
    "scoring:score": ["jd:read", "resumes:read"],
    "scoring:run": ["jd:read", "resumes:read"],
    "scoring:export": ["scoring:read"],

    # AI Interviews require Resume access
    "ai_interviews:run": ["resumes:read"],
    "ai_interview:read": ["resumes:read"],
    "ai_interview:create": ["resumes:read"],
    "ai_interview:update": ["resumes:read"],
    "ai_interview:share": ["resumes:read"],
    "ai_interview:invite": ["resumes:read"],
    "ai_interview:publish": ["resumes:read"],
    "ai_interview:archive": ["resumes:read"],
    "ai_interview:delete": ["resumes:read"],

    # ===== Assessments =====
    # Assessments require JD access to create/update
    "assessments:create": ["jd:read"],
    "assessments:update": ["assessments:read", "jd:read"],
    "assessments:delete": ["assessments:read"],
    "assessments:add_question": ["assessments:update"],
    "assessments:archive": ["assessments:read"],
    "assessments:review": ["assessments:read"],

    # HR Question Bank follows assessment access
    "hr_question_bank:read": ["assessments:read"],
    "hr_question_bank:create": ["hr_question_bank:read"],
    "hr_question_bank:update": ["hr_question_bank:read"],
    "hr_question_bank:delete": ["hr_question_bank:read"],

    # ===== CRUD Hierarchy (Delete requires Read) =====
    "jd:delete": ["jd:read"],
    "resumes:delete": ["resumes:read"],
    "internal_db:delete": ["internal_db:read"],
    "users:delete": ["users:read"],
    "roles:delete": ["roles:read"],
    "settings:delete": ["settings:read"],
    "invoices:delete": ["invoices:read"],

    # ===== CRUD Hierarchy (Update requires Read) =====
    "jd:update": ["jd:read"],
    "resumes:update": ["resumes:read"],
    "internal_db:update": ["internal_db:read"],
    "users:update": ["users:read"],
    "roles:update": ["roles:read"],
    "settings:update": ["settings:read"],
    "billing:update": ["billing:read"],
    "invoices:update": ["invoices:read"],
    "usage:manage": ["usage:read"],

    # ===== CRUD Hierarchy (Create might require Read) =====
    "resumes:create": ["resumes:read"],  # Need to see resumes to create
    "internal_db:create": ["internal_db:read"],  # Need to see DB to create
    "users:create": ["users:read"],  # Need to see users to create
    "roles:create": ["roles:read"],  # Need to see roles to create
    "assessments:create": ["jd:read"],  # Assessments tied to JDs
    "invoices:create": ["invoices:read"],  # Need to see invoices to create
}

# Friendly error messages for specific permission + missing dependency combinations
ERROR_MESSAGES = {
    "ai_match:run": {
        "internal_db:read": "AI Talent Match requires Internal Resume Database access. Contact your admin to grant 'View Internal Resume Database' permission.",
        "jd:read": "AI Talent Match requires Job Description access. Contact your admin to grant 'View Job Descriptions' permission.",
    },
    "scoring:score": {
        "jd:read": "Resume Scoring requires Job Description access. Contact your admin to grant 'View Job Descriptions' permission.",
        "resumes:read": "Resume Scoring requires Resume access. Contact your admin to grant 'View Resumes' permission.",
    },
    "scoring:run": {
        "jd:read": "Resume Scoring requires Job Description access. Contact your admin to grant 'View Job Descriptions' permission.",
        "resumes:read": "Resume Scoring requires Resume access. Contact your admin to grant 'View Resumes' permission.",
    },
    "ai_interviews:run": {
        "resumes:read": "AI Interviews require Resume access. Contact your admin to grant 'View Resumes' permission.",
    },
    "ai_interview:read": {
        "resumes:read": "AI Interviews require Resume access. Contact your admin to grant 'View Resumes' permission.",
    },
    "ai_interview:create": {
        "resumes:read": "AI Interviews require Resume access. Contact your admin to grant 'View Resumes' permission.",
    },
    "ai_interview:update": {
        "resumes:read": "AI Interviews require Resume access. Contact your admin to grant 'View Resumes' permission.",
    },
    "ai_interview:share": {
        "resumes:read": "AI Interviews require Resume access. Contact your admin to grant 'View Resumes' permission.",
    },
    "ai_interview:invite": {
        "resumes:read": "AI Interviews require Resume access. Contact your admin to grant 'View Resumes' permission.",
    },
    "ai_interview:publish": {
        "resumes:read": "AI Interviews require Resume access. Contact your admin to grant 'View Resumes' permission.",
    },
    "ai_interview:archive": {
        "resumes:read": "AI Interviews require Resume access. Contact your admin to grant 'View Resumes' permission.",
    },
    "ai_interview:delete": {
        "resumes:read": "AI Interviews require Resume access. Contact your admin to grant 'View Resumes' permission.",
    },
    "assessments:create": {
        "jd:read": "Creating Assessments requires Job Description access. Contact your admin to grant 'View Job Descriptions' permission.",
    },
    "hr_question_bank:read": {
        "assessments:read": "HR Question Bank requires Assessment access. Contact your admin to grant 'View Assessments' permission.",
    },
}

def get_all_dependencies(permission_code: str, visited: set = None) -> list[str]:
    """
    Get all dependencies recursively for a permission.

    Args:
        permission_code: The permission code to check
        visited: Set of already visited permissions (for cycle detection)

    Returns:
        List of all required permission codes (including transitive dependencies)

    Example:
        ai_match:apply → ai_match:run → [internal_db:read, jd:read]
    """
    if visited is None:
        visited = set()

    if permission_code in visited:
        return []  # Prevent cycles

    visited.add(permission_code)

    direct_deps = PERMISSION_DEPENDENCIES.get(permission_code, [])
    all_deps = list(direct_deps)

    # Recursively get transitive dependencies
    for dep in direct_deps:
        transitive = get_all_dependencies(dep, visited)
        for t_dep in transitive:
            if t_dep not in all_deps:
                all_deps.append(t_dep)

    return all_deps

def get_missing_dependencies(permission_code: str, user_permissions: set[str]) -> list[str]:
    """
    Check which dependencies are missing for a permission.

    Args:
        permission_code: The permission being checked
        user_permissions: Set of permission codes the user currently has

    Returns:
        List of missing permission codes required for this permission to work
    """
    all_deps = get_all_dependencies(permission_code)
    missing = [dep for dep in all_deps if dep not in user_permissions]
    return missing

def get_friendly_error_message(permission_code: str, missing_deps: list[str]) -> str:
    """
    Generate an actionable error message for missing dependencies.

    Args:
        permission_code: The permission that failed
        missing_deps: List of missing dependency permission codes

    Returns:
        User-friendly error message explaining what's needed
    """
    perm_messages = ERROR_MESSAGES.get(permission_code, {})

    # Try to find a specific message for the first missing dependency
    for missing in missing_deps:
        if missing in perm_messages:
            return perm_messages[missing]

    # Generic message with details
    missing_str = ", ".join(f"'{dep}'" for dep in missing_deps)
    return f"This feature requires additional permissions: {missing_str}. Contact your admin to request access."
