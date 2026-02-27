"""
Feature Permission Service (RBAC06 & RBAC07)
Handles user-level feature permission assignment with:
- Plan-aware enforcement (RBAC06)
- Mandatory permission dependency enforcement (RBAC07)
"""
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, text
from typing import Dict, List, Optional, Any, Tuple, Set
from uuid import UUID
from datetime import datetime
from app.utils.tz import tz_now
from enum import Enum


class FeatureFlag(str, Enum):
    """Available feature flags for user-level assignment"""
    RESUME_UPLOAD = "resume_upload"
    RESUME_DATABASE_ACCESS = "resume_database_access"
    RESUME_SCORING = "resume_scoring"
    VIEW_SCORING = "view_scoring"  # View resume scoring results
    ASSESSMENT = "assessment"
    AI_INTERVIEW = "ai_interview"
    AI_TALENT_MATCH = "ai_talent_match"
    VIEW_AI_MATCH = "view_ai_match"  # View AI talent match results
    API_ACCESS = "api_access"
    REPORTING = "reporting"
    # Additional granular features
    JD_CREATE = "jd_create"
    JD_MANAGE = "jd_manage"
    BULK_OPERATIONS = "bulk_operations"
    EXPORT_DATA = "export_data"


# Feature flag to permission field mapping
FEATURE_TO_PERMISSION_MAP = {
    FeatureFlag.RESUME_UPLOAD: "can_upload_resumes",
    FeatureFlag.RESUME_DATABASE_ACCESS: "can_access_internal_db",
    FeatureFlag.RESUME_SCORING: "can_run_scoring",
    FeatureFlag.VIEW_SCORING: "can_view_scoring",
    FeatureFlag.ASSESSMENT: "can_create_assessments",
    FeatureFlag.AI_INTERVIEW: "can_run_ai_interviews",
    FeatureFlag.API_ACCESS: "can_api_access",
    FeatureFlag.REPORTING: "can_view_analytics",
    FeatureFlag.JD_CREATE: "can_create_jd",
    FeatureFlag.JD_MANAGE: "can_manage_jd",
    FeatureFlag.AI_TALENT_MATCH: "can_run_ai_match",
    FeatureFlag.VIEW_AI_MATCH: "can_view_ai_match",
    FeatureFlag.BULK_OPERATIONS: "can_bulk_operations",
    FeatureFlag.EXPORT_DATA: "can_export",
}


# Plan-based feature availability
# Maps plan_id to available features
PLAN_FEATURES = {
    # Free Trial (plan_id: 1)
    1: {
        "name": "Free Trial",
        "features": [
            FeatureFlag.RESUME_UPLOAD,
            FeatureFlag.RESUME_DATABASE_ACCESS,
            FeatureFlag.JD_CREATE,
            FeatureFlag.JD_MANAGE,
            FeatureFlag.REPORTING,
        ],
        "limits": {
            "resume_upload": 50,
            "resume_scoring": 10,
            "assessment": 5,
        }
    },
    # Starter (plan_id: 2)
    2: {
        "name": "Starter",
        "features": [
            FeatureFlag.RESUME_UPLOAD,
            FeatureFlag.RESUME_DATABASE_ACCESS,
            FeatureFlag.RESUME_SCORING,
            FeatureFlag.VIEW_SCORING,
            FeatureFlag.ASSESSMENT,
            FeatureFlag.JD_CREATE,
            FeatureFlag.JD_MANAGE,
            FeatureFlag.REPORTING,
            FeatureFlag.EXPORT_DATA,
        ],
        "limits": {
            "resume_upload": 500,
            "resume_scoring": 100,
            "assessment": 50,
        }
    },
    # Professional (plan_id: 3)
    3: {
        "name": "Professional",
        "features": [
            FeatureFlag.RESUME_UPLOAD,
            FeatureFlag.RESUME_DATABASE_ACCESS,
            FeatureFlag.RESUME_SCORING,
            FeatureFlag.VIEW_SCORING,
            FeatureFlag.ASSESSMENT,
            FeatureFlag.AI_INTERVIEW,
            FeatureFlag.JD_CREATE,
            FeatureFlag.JD_MANAGE,
            FeatureFlag.AI_TALENT_MATCH,
            FeatureFlag.VIEW_AI_MATCH,
            FeatureFlag.REPORTING,
            FeatureFlag.EXPORT_DATA,
            FeatureFlag.BULK_OPERATIONS,
        ],
        "limits": {
            "resume_upload": 2000,
            "resume_scoring": 500,
            "assessment": 200,
            "ai_interview": 100,
        }
    },
    # Enterprise (plan_id: 4)
    4: {
        "name": "Enterprise",
        "features": [
            FeatureFlag.RESUME_UPLOAD,
            FeatureFlag.RESUME_DATABASE_ACCESS,
            FeatureFlag.RESUME_SCORING,
            FeatureFlag.VIEW_SCORING,
            FeatureFlag.ASSESSMENT,
            FeatureFlag.AI_INTERVIEW,
            FeatureFlag.API_ACCESS,
            FeatureFlag.JD_CREATE,
            FeatureFlag.JD_MANAGE,
            FeatureFlag.AI_TALENT_MATCH,
            FeatureFlag.VIEW_AI_MATCH,
            FeatureFlag.REPORTING,
            FeatureFlag.EXPORT_DATA,
            FeatureFlag.BULK_OPERATIONS,
        ],
        "limits": {
            "resume_upload": -1,  # Unlimited
            "resume_scoring": -1,
            "assessment": -1,
            "ai_interview": -1,
        }
    },
}


# Feature metadata for UI display
FEATURE_METADATA = {
    FeatureFlag.RESUME_UPLOAD: {
        "name": "Resume Upload",
        "description": "Upload and parse resumes",
        "category": "Resume Management",
        "icon": "upload",
    },
    FeatureFlag.RESUME_DATABASE_ACCESS: {
        "name": "Resume Database Access",
        "description": "Access internal resume database",
        "category": "Resume Management",
        "icon": "database",
    },
    FeatureFlag.RESUME_SCORING: {
        "name": "Run Resume Scoring",
        "description": "Execute AI-powered resume scoring operations",
        "category": "AI Features",
        "icon": "score",
    },
    FeatureFlag.VIEW_SCORING: {
        "name": "View Resume Scoring",
        "description": "View resume scoring results and reports",
        "category": "AI Features",
        "icon": "eye",
    },
    FeatureFlag.ASSESSMENT: {
        "name": "Assessment",
        "description": "Create and manage candidate assessments",
        "category": "Assessment",
        "icon": "assessment",
    },
    FeatureFlag.AI_INTERVIEW: {
        "name": "AI Interview",
        "description": "Conduct AI-powered interviews",
        "category": "AI Features",
        "icon": "interview",
    },
    FeatureFlag.API_ACCESS: {
        "name": "API Access",
        "description": "Access platform via API",
        "category": "Integration",
        "icon": "api",
    },
    FeatureFlag.REPORTING: {
        "name": "Reporting",
        "description": "View reports and analytics",
        "category": "Analytics",
        "icon": "chart",
    },
    FeatureFlag.JD_CREATE: {
        "name": "Create Job Descriptions",
        "description": "Create new job descriptions",
        "category": "Job Descriptions",
        "icon": "add",
    },
    FeatureFlag.JD_MANAGE: {
        "name": "Manage Job Descriptions",
        "description": "Edit and manage job descriptions",
        "category": "Job Descriptions",
        "icon": "edit",
    },
    FeatureFlag.AI_TALENT_MATCH: {
        "name": "Run AI Talent Match",
        "description": "Execute AI-powered candidate matching operations",
        "category": "AI Features",
        "icon": "match",
    },
    FeatureFlag.VIEW_AI_MATCH: {
        "name": "View AI Talent Match",
        "description": "View AI talent matching results and reports",
        "category": "AI Features",
        "icon": "eye",
    },
    FeatureFlag.BULK_OPERATIONS: {
        "name": "Bulk Operations",
        "description": "Perform bulk actions on resumes and candidates",
        "category": "Operations",
        "icon": "bulk",
    },
    FeatureFlag.EXPORT_DATA: {
        "name": "Export Data",
        "description": "Export data to Excel, CSV, PDF",
        "category": "Operations",
        "icon": "export",
    },
}


# ==========================================
# RBAC07: MANDATORY PERMISSION DEPENDENCIES
# ==========================================
# System-level dependency matrix that cannot be overridden by Tenant Admins.
# When a parent permission is enabled, all dependencies are auto-enabled.
# Dependencies cannot be disabled while the parent permission is enabled.

PERMISSION_DEPENDENCIES: Dict[FeatureFlag, List[FeatureFlag]] = {
    # Resume Scoring requires Resume Upload and Resume Database Access
    FeatureFlag.RESUME_SCORING: [
        FeatureFlag.RESUME_UPLOAD,
        FeatureFlag.RESUME_DATABASE_ACCESS,
    ],
    # AI Talent Match requires Resume Database Access
    FeatureFlag.AI_TALENT_MATCH: [
        FeatureFlag.RESUME_DATABASE_ACCESS,
    ],
    # AI Interview requires Assessment
    FeatureFlag.AI_INTERVIEW: [
        FeatureFlag.ASSESSMENT,
    ],
    # Bulk Operations requires Resume Database Access
    FeatureFlag.BULK_OPERATIONS: [
        FeatureFlag.RESUME_DATABASE_ACCESS,
    ],
    # Export Data requires Reporting
    FeatureFlag.EXPORT_DATA: [
        FeatureFlag.REPORTING,
    ],
    # Assessment requires Resume Database Access (to view candidates)
    FeatureFlag.ASSESSMENT: [
        FeatureFlag.RESUME_DATABASE_ACCESS,
    ],
    # JD Manage requires JD Create
    FeatureFlag.JD_MANAGE: [
        FeatureFlag.JD_CREATE,
    ],
}

# Reverse dependency map: which parent permissions require this permission
# Used to check if a permission can be revoked
REVERSE_DEPENDENCIES: Dict[FeatureFlag, List[FeatureFlag]] = {}

# Build reverse dependency map
for parent, dependencies in PERMISSION_DEPENDENCIES.items():
    for dep in dependencies:
        if dep not in REVERSE_DEPENDENCIES:
            REVERSE_DEPENDENCIES[dep] = []
        REVERSE_DEPENDENCIES[dep].append(parent)


def get_all_dependencies(feature: FeatureFlag, visited: Set[FeatureFlag] = None) -> List[FeatureFlag]:
    """
    Get all dependencies for a feature (including transitive dependencies).
    Uses recursion with cycle detection.
    """
    if visited is None:
        visited = set()

    if feature in visited:
        return []  # Prevent cycles

    visited.add(feature)
    direct_deps = PERMISSION_DEPENDENCIES.get(feature, [])
    all_deps = list(direct_deps)

    # Get transitive dependencies
    for dep in direct_deps:
        transitive = get_all_dependencies(dep, visited.copy())
        for t in transitive:
            if t not in all_deps:
                all_deps.append(t)

    return all_deps


def get_dependent_parents(feature: FeatureFlag) -> List[FeatureFlag]:
    """
    Get all parent permissions that depend on this feature.
    """
    return REVERSE_DEPENDENCIES.get(feature, [])


def get_dependency_info(feature: FeatureFlag) -> Dict[str, Any]:
    """
    Get dependency information for a feature including metadata.
    """
    dependencies = get_all_dependencies(feature)
    dependent_parents = get_dependent_parents(feature)

    return {
        "feature": feature.value,
        "feature_name": FEATURE_METADATA.get(feature, {}).get("name", feature.value),
        "requires": [
            {
                "feature": dep.value,
                "name": FEATURE_METADATA.get(dep, {}).get("name", dep.value),
            }
            for dep in dependencies
        ],
        "required_by": [
            {
                "feature": parent.value,
                "name": FEATURE_METADATA.get(parent, {}).get("name", parent.value),
            }
            for parent in dependent_parents
        ],
        "has_dependencies": len(dependencies) > 0,
        "is_dependency": len(dependent_parents) > 0,
    }


class FeaturePermissionService:
    """Service for managing user-level feature permissions"""

    def __init__(self, tenant_db: AsyncSession, main_db: AsyncSession = None):
        self.tenant_db = tenant_db
        self.main_db = main_db

    async def get_tenant_plan_id(self, tenant_id: UUID) -> int:
        """Get the current plan ID for a tenant"""
        if not self.main_db:
            return 1  # Default to Free Trial

        try:
            result = await self.main_db.execute(
                text("SELECT plan_id FROM tenants WHERE id = :tenant_id"),
                {"tenant_id": tenant_id}
            )
            row = result.fetchone()
            return row[0] if row else 1
        except Exception as e:
            print(f"[RBAC06] Error getting tenant plan: {e}")
            return 1

    async def get_tenant_status(self, tenant_id: UUID) -> Tuple[str, Optional[str]]:
        """Get tenant status and suspension reason if any"""
        if not self.main_db:
            return ("ACTIVE", None)

        try:
            result = await self.main_db.execute(
                text("SELECT status, suspension_reason FROM tenants WHERE id = :tenant_id"),
                {"tenant_id": tenant_id}
            )
            row = result.fetchone()
            if row:
                return (row[0], row[1])
            return ("ACTIVE", None)
        except Exception as e:
            print(f"[RBAC06] Error getting tenant status: {e}")
            return ("ACTIVE", None)

    def get_plan_features(self, plan_id: int) -> List[FeatureFlag]:
        """Get list of features available in a plan"""
        plan = PLAN_FEATURES.get(plan_id, PLAN_FEATURES[1])
        return plan.get("features", [])

    def is_feature_in_plan(self, feature: FeatureFlag, plan_id: int) -> bool:
        """Check if a feature is available in the given plan"""
        plan_features = self.get_plan_features(plan_id)
        return feature in plan_features

    async def get_user_feature_flags(self, user_id: UUID) -> Dict[str, bool]:
        """Get all feature flags for a user"""
        try:
            result = await self.tenant_db.execute(
                text("SELECT permissions FROM users WHERE id = :user_id"),
                {"user_id": user_id}
            )
            row = result.fetchone()
            if row and row[0]:
                permissions = row[0]
                # Extract feature flags from permissions
                feature_flags = {}
                for feature, perm_key in FEATURE_TO_PERMISSION_MAP.items():
                    feature_flags[feature.value] = permissions.get(perm_key, False)
                return feature_flags
            return {f.value: False for f in FeatureFlag}
        except Exception as e:
            print(f"[RBAC06] Error getting user feature flags: {e}")
            return {f.value: False for f in FeatureFlag}

    async def get_user_feature_permissions_detail(
        self,
        user_id: UUID,
        tenant_id: UUID
    ) -> Dict[str, Any]:
        """
        Get detailed feature permissions for a user including plan availability.
        Returns comprehensive info for UI display.
        """
        plan_id = await self.get_tenant_plan_id(tenant_id)
        plan_features = self.get_plan_features(plan_id)
        user_flags = await self.get_user_feature_flags(user_id)

        # Get user info
        try:
            result = await self.tenant_db.execute(
                text("SELECT role, email, full_name FROM users WHERE id = :user_id"),
                {"user_id": user_id}
            )
            row = result.fetchone()
            user_role = row[0] if row else "standard_user"
            user_email = row[1] if row else ""
            user_name = row[2] if row else ""
        except Exception:
            user_role = "standard_user"
            user_email = ""
            user_name = ""

        features = []
        for feature in FeatureFlag:
            in_plan = feature in plan_features
            enabled = user_flags.get(feature.value, False)
            metadata = FEATURE_METADATA.get(feature, {})

            features.append({
                "feature_code": feature.value,
                "name": metadata.get("name", feature.value),
                "description": metadata.get("description", ""),
                "category": metadata.get("category", "Other"),
                "icon": metadata.get("icon", ""),
                "available_in_plan": in_plan,
                "enabled_for_user": enabled and in_plan,  # Only truly enabled if in plan
                "can_be_assigned": in_plan,
                "reason": None if in_plan else "Feature not included in current plan",
            })

        return {
            "user_id": str(user_id),
            "user_email": user_email,
            "user_name": user_name,
            "user_role": user_role,
            "plan_id": plan_id,
            "plan_name": PLAN_FEATURES.get(plan_id, {}).get("name", "Unknown"),
            "features": features,
            "last_updated": tz_now().isoformat(),
        }

    async def assign_feature_flag(
        self,
        user_id: UUID,
        feature: FeatureFlag,
        enabled: bool,
        tenant_id: UUID,
        acting_admin_id: UUID,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Assign or revoke a single feature flag for a user (RBAC06 + RBAC07).
        When enabling: auto-enables required dependencies.
        When disabling: blocks if parent permissions depend on this feature.
        Returns (success, message, details).
        """
        # Check tenant status
        tenant_status, suspension_reason = await self.get_tenant_status(tenant_id)
        if tenant_status in ["SUSPENDED", "EXPIRED"]:
            return (
                False,
                f"Cannot modify feature permissions while tenant is {tenant_status.lower()}",
                {"tenant_status": tenant_status, "reason": suspension_reason}
            )

        plan_id = await self.get_tenant_plan_id(tenant_id)
        plan_features = self.get_plan_features(plan_id)
        plan_name = PLAN_FEATURES.get(plan_id, {}).get("name", "Unknown")

        # Check plan availability for the feature itself
        if enabled and not self.is_feature_in_plan(feature, plan_id):
            return (
                False,
                f"Feature '{feature.value}' is not available in the {plan_name} plan",
                {"plan_id": plan_id, "plan_name": plan_name, "feature": feature.value}
            )

        # RBAC07: Get dependencies if enabling
        auto_enabled_deps = []
        if enabled:
            dependencies = get_all_dependencies(feature)
            # Check all dependencies are in plan
            missing_deps = [d for d in dependencies if d not in plan_features]
            if missing_deps:
                return (
                    False,
                    f"Cannot enable '{feature.value}' - required dependencies not in plan: {', '.join(d.value for d in missing_deps)}",
                    {
                        "feature": feature.value,
                        "missing_dependencies": [d.value for d in missing_deps],
                        "plan_name": plan_name,
                    }
                )
            auto_enabled_deps = dependencies

        # RBAC07: Check dependency removal protection if disabling
        blocking_parents = []
        if not enabled:
            dependent_parents = get_dependent_parents(feature)
            if dependent_parents:
                # Check which parents are currently enabled for this user
                user_flags = await self.get_user_feature_flags(user_id)
                blocking_parents = [
                    p for p in dependent_parents
                    if user_flags.get(p.value, False)
                ]
                if blocking_parents:
                    return (
                        False,
                        f"Cannot disable '{feature.value}' - it is required by: {', '.join(FEATURE_METADATA.get(p, {}).get('name', p.value) for p in blocking_parents)}",
                        {
                            "feature": feature.value,
                            "required_by": [
                                {"code": p.value, "name": FEATURE_METADATA.get(p, {}).get("name", p.value)}
                                for p in blocking_parents
                            ],
                            "action": "disable_parent_first",
                        }
                    )

        # Get current permissions
        try:
            result = await self.tenant_db.execute(
                text("SELECT permissions, role, email FROM users WHERE id = :user_id AND is_active = true"),
                {"user_id": user_id}
            )
            row = result.fetchone()
            if not row:
                return (False, "User not found or inactive", {"user_id": str(user_id)})

            current_perms = row[0] or {}
            user_role = row[1]
            user_email = row[2]

            # Check if user is a Viewer (cannot have permissions expanded)
            if user_role and user_role.lower() == "viewer" and enabled:
                return (
                    False,
                    "Viewer role cannot be assigned additional feature permissions",
                    {"user_role": user_role, "feature": feature.value}
                )

            # Update the main permission
            perm_key = FEATURE_TO_PERMISSION_MAP.get(feature)
            if perm_key:
                current_perms[perm_key] = enabled

            # RBAC07: Auto-enable dependencies
            enabled_dependencies = []
            if enabled and auto_enabled_deps:
                for dep in auto_enabled_deps:
                    dep_perm_key = FEATURE_TO_PERMISSION_MAP.get(dep)
                    if dep_perm_key and not current_perms.get(dep_perm_key, False):
                        current_perms[dep_perm_key] = True
                        enabled_dependencies.append({
                            "feature": dep.value,
                            "name": FEATURE_METADATA.get(dep, {}).get("name", dep.value),
                            "permission_key": dep_perm_key,
                        })

            # Save updated permissions
            import json
            await self.tenant_db.execute(
                text("UPDATE users SET permissions = :perms::jsonb WHERE id = :user_id"),
                {"user_id": user_id, "perms": json.dumps(current_perms)}
            )
            await self.tenant_db.commit()

            # Build response message
            if enabled and enabled_dependencies:
                dep_names = ", ".join(d["name"] for d in enabled_dependencies)
                message = f"Feature '{feature.value}' enabled. Auto-enabled dependencies: {dep_names}"
            else:
                message = f"Feature '{feature.value}' {'enabled' if enabled else 'disabled'} for user"

            return (
                True,
                message,
                {
                    "user_id": str(user_id),
                    "user_email": user_email,
                    "feature": feature.value,
                    "enabled": enabled,
                    "permission_key": perm_key,
                    "auto_enabled_dependencies": enabled_dependencies,
                    "dependency_enforcement": True if enabled_dependencies else False,
                }
            )

        except Exception as e:
            await self.tenant_db.rollback()
            print(f"[RBAC06/07] Error assigning feature flag: {e}")
            return (False, f"Failed to update feature permission: {str(e)}", {})

    async def bulk_assign_feature_flags(
        self,
        user_id: UUID,
        feature_flags: Dict[str, bool],
        tenant_id: UUID,
        acting_admin_id: UUID,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Bulk assign/revoke multiple feature flags for a user (RBAC06 + RBAC07).
        Enforces dependency rules: auto-enables dependencies, blocks invalid revocations.
        Returns (success, message, details).
        """
        # Check tenant status
        tenant_status, suspension_reason = await self.get_tenant_status(tenant_id)
        if tenant_status in ["SUSPENDED", "EXPIRED"]:
            return (
                False,
                f"Cannot modify feature permissions while tenant is {tenant_status.lower()}",
                {"tenant_status": tenant_status, "reason": suspension_reason}
            )

        plan_id = await self.get_tenant_plan_id(tenant_id)
        plan_features = self.get_plan_features(plan_id)
        plan_name = PLAN_FEATURES.get(plan_id, {}).get("name", "Unknown")

        # Get current user flags for dependency checking
        user_flags = await self.get_user_feature_flags(user_id)

        # Parse and validate all features
        blocked_features = []
        valid_features: Dict[FeatureFlag, bool] = {}
        features_to_enable: List[FeatureFlag] = []
        features_to_disable: List[FeatureFlag] = []

        for feature_code, enabled in feature_flags.items():
            try:
                feature = FeatureFlag(feature_code)
                if enabled and feature not in plan_features:
                    blocked_features.append(feature_code)
                else:
                    valid_features[feature] = enabled
                    if enabled:
                        features_to_enable.append(feature)
                    else:
                        features_to_disable.append(feature)
            except ValueError:
                # Invalid feature code, skip
                continue

        if blocked_features:
            return (
                False,
                f"Some features are not available in the {plan_name} plan",
                {
                    "blocked_features": blocked_features,
                    "plan_id": plan_id,
                    "plan_name": plan_name
                }
            )

        # RBAC07: Resolve dependencies for features being enabled
        all_dependencies_to_enable: Dict[FeatureFlag, List[FeatureFlag]] = {}
        missing_plan_deps = []

        for feature in features_to_enable:
            dependencies = get_all_dependencies(feature)
            all_dependencies_to_enable[feature] = dependencies
            # Check all dependencies are in plan
            for dep in dependencies:
                if dep not in plan_features:
                    missing_plan_deps.append({
                        "parent": feature.value,
                        "dependency": dep.value,
                    })

        if missing_plan_deps:
            return (
                False,
                "Cannot enable features - some required dependencies are not in plan",
                {
                    "missing_dependencies": missing_plan_deps,
                    "plan_name": plan_name,
                }
            )

        # RBAC07: Check dependency removal protection for features being disabled
        blocked_revocations = []
        for feature in features_to_disable:
            dependent_parents = get_dependent_parents(feature)
            # Check if any parent will remain enabled after this bulk operation
            for parent in dependent_parents:
                # Parent is still enabled if: currently enabled AND not being disabled in this request
                parent_will_be_enabled = (
                    user_flags.get(parent.value, False) and
                    parent not in features_to_disable
                ) or parent in features_to_enable

                if parent_will_be_enabled:
                    blocked_revocations.append({
                        "feature": feature.value,
                        "required_by": parent.value,
                        "required_by_name": FEATURE_METADATA.get(parent, {}).get("name", parent.value),
                    })

        if blocked_revocations:
            return (
                False,
                "Cannot disable some features - they are required by other enabled features",
                {
                    "blocked_revocations": blocked_revocations,
                    "action": "disable_parent_first",
                }
            )

        # Get current user info
        try:
            result = await self.tenant_db.execute(
                text("SELECT permissions, role, email FROM users WHERE id = :user_id AND is_active = true"),
                {"user_id": user_id}
            )
            row = result.fetchone()
            if not row:
                return (False, "User not found or inactive", {"user_id": str(user_id)})

            current_perms = row[0] or {}
            user_role = row[1]
            user_email = row[2]

            # Check if user is a Viewer
            if user_role and user_role.lower() == "viewer":
                if features_to_enable:
                    return (
                        False,
                        "Viewer role cannot be assigned additional feature permissions",
                        {"user_role": user_role}
                    )

            # Update permissions with dependency resolution
            updated_features = []
            auto_enabled_deps = []

            # First, apply explicit feature changes
            for feature, enabled in valid_features.items():
                perm_key = FEATURE_TO_PERMISSION_MAP.get(feature)
                if perm_key:
                    current_perms[perm_key] = enabled
                    updated_features.append({
                        "feature": feature.value,
                        "enabled": enabled,
                        "permission_key": perm_key,
                        "explicit": True,
                    })

            # RBAC07: Auto-enable dependencies
            for feature in features_to_enable:
                dependencies = all_dependencies_to_enable.get(feature, [])
                for dep in dependencies:
                    dep_perm_key = FEATURE_TO_PERMISSION_MAP.get(dep)
                    if dep_perm_key and not current_perms.get(dep_perm_key, False):
                        current_perms[dep_perm_key] = True
                        auto_enabled_deps.append({
                            "feature": dep.value,
                            "name": FEATURE_METADATA.get(dep, {}).get("name", dep.value),
                            "permission_key": dep_perm_key,
                            "required_by": feature.value,
                        })

            # Save
            import json
            await self.tenant_db.execute(
                text("UPDATE users SET permissions = :perms::jsonb WHERE id = :user_id"),
                {"user_id": user_id, "perms": json.dumps(current_perms)}
            )
            await self.tenant_db.commit()

            # Build message
            msg_parts = [f"Updated {len(updated_features)} feature permissions"]
            if auto_enabled_deps:
                msg_parts.append(f"Auto-enabled {len(auto_enabled_deps)} dependencies")

            return (
                True,
                ". ".join(msg_parts),
                {
                    "user_id": str(user_id),
                    "user_email": user_email,
                    "updated_features": updated_features,
                    "auto_enabled_dependencies": auto_enabled_deps,
                    "dependency_enforcement": True if auto_enabled_deps else False,
                }
            )

        except Exception as e:
            await self.tenant_db.rollback()
            print(f"[RBAC06/07] Error in bulk assign: {e}")
            return (False, f"Failed to update feature permissions: {str(e)}", {})

    async def check_user_feature_access(
        self,
        user_id: UUID,
        feature: FeatureFlag,
        tenant_id: UUID,
    ) -> Tuple[bool, str]:
        """
        Check if a user has access to a specific feature.
        Returns (has_access, reason).
        """
        # Check plan first
        plan_id = await self.get_tenant_plan_id(tenant_id)
        if not self.is_feature_in_plan(feature, plan_id):
            plan_name = PLAN_FEATURES.get(plan_id, {}).get("name", "Unknown")
            return (False, f"Feature not available in {plan_name} plan")

        # Check user permission
        user_flags = await self.get_user_feature_flags(user_id)
        if user_flags.get(feature.value, False):
            return (True, "Access granted")

        return (False, "Feature not enabled for user")

    def get_all_features_metadata(self) -> List[Dict[str, Any]]:
        """Get metadata for all available features"""
        return [
            {
                "code": feature.value,
                **FEATURE_METADATA.get(feature, {}),
            }
            for feature in FeatureFlag
        ]

    def get_plan_available_features(self, plan_id: int) -> List[Dict[str, Any]]:
        """Get features available in a specific plan with metadata"""
        plan = PLAN_FEATURES.get(plan_id, PLAN_FEATURES[1])
        features = plan.get("features", [])

        return [
            {
                "code": feature.value,
                "available": True,
                **FEATURE_METADATA.get(feature, {}),
            }
            for feature in features
        ]


async def check_feature_access(
    tenant_db: AsyncSession,
    main_db: AsyncSession,
    user_id: UUID,
    tenant_id: UUID,
    feature: FeatureFlag,
) -> Tuple[bool, str]:
    """
    Standalone function to check feature access.
    Use this in endpoint dependencies.
    """
    service = FeaturePermissionService(tenant_db, main_db)
    return await service.check_user_feature_access(user_id, feature, tenant_id)
