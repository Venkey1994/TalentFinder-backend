"""
Tenant Admin Role Management Service (RBAC02)
Handles Tenant Admin role validation, assignment, and feature access control.
"""
from typing import Optional, List, Dict, Any, Tuple
from uuid import UUID
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
import logging

from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.dependencies import get_client_ip

logger = logging.getLogger(__name__)


# Plan feature definitions by name (case-insensitive matching)
# Used when plan_id is from external system (Admin API) and not in known ID range
PLAN_FEATURES_BY_NAME = {
    "free": {
        "plan_name": "Free Trial",
        "teams_enabled": False,
        "max_teams": 0,
        "max_team_size": 0,
        "features": ["jd", "resumes", "assessments"],
        "can_manage_users": True,
        "can_view_billing": True,
        "can_view_usage": True,
    },
    "trial": {
        "plan_name": "Free Trial",
        "teams_enabled": False,
        "max_teams": 0,
        "max_team_size": 0,
        "features": ["jd", "resumes", "assessments"],
        "can_manage_users": True,
        "can_view_billing": True,
        "can_view_usage": True,
    },
    "starter": {
        "plan_name": "Starter",
        "teams_enabled": False,
        "max_teams": 0,
        "max_team_size": 0,
        "features": ["jd", "resumes", "assessments", "analytics"],
        "can_manage_users": True,
        "can_view_billing": True,
        "can_view_usage": True,
    },
    "professional": {
        "plan_name": "Professional",
        "teams_enabled": True,
        "max_teams": 5,
        "max_team_size": 10,
        "features": ["jd", "resumes", "assessments", "analytics", "internal_db", "ai_interview"],
        "can_manage_users": True,
        "can_view_billing": True,
        "can_view_usage": True,
    },
    "enterprise": {
        "plan_name": "Enterprise",
        "teams_enabled": True,
        "max_teams": -1,  # Unlimited
        "max_team_size": -1,  # Unlimited
        "features": ["jd", "resumes", "assessments", "analytics", "internal_db", "ai_interview", "api_access"],
        "can_manage_users": True,
        "can_view_billing": True,
        "can_view_usage": True,
    },
    "custom": {
        "plan_name": "Custom",
        "teams_enabled": True,
        "max_teams": -1,
        "max_team_size": -1,
        "features": ["jd", "resumes", "assessments", "analytics", "internal_db", "ai_interview", "api_access"],
        "can_manage_users": True,
        "can_view_billing": True,
        "can_view_usage": True,
    },
}

# Default features for unknown plans (fallback - assumes basic paid plan WITHOUT teams)
DEFAULT_PAID_PLAN = {
    "plan_name": "Paid Plan",
    "teams_enabled": False,  # Default to no teams for unknown plans
    "max_teams": 0,
    "max_team_size": 0,
    "features": ["jd", "resumes", "assessments", "analytics"],
    "can_manage_users": True,
    "can_view_billing": True,
    "can_view_usage": True,
}

# Plan feature definitions - which features are available per plan
# For plans not in this list (plan_id > 5), we check plan_name
PLAN_FEATURES = {
    1: PLAN_FEATURES_BY_NAME["trial"],   # Free Trial
    2: PLAN_FEATURES_BY_NAME["starter"],  # Starter
    3: PLAN_FEATURES_BY_NAME["professional"],  # Professional
    4: PLAN_FEATURES_BY_NAME["enterprise"],  # Enterprise
    5: PLAN_FEATURES_BY_NAME["custom"],  # Custom
}


def get_plan_features_by_name(plan_name: str) -> Dict[str, Any]:
    """
    Get plan features by matching plan name (case-insensitive).
    Matches if the plan name contains any of the known plan type keywords.
    E.g., "Agency Starter Monthly" matches "starter"
    """
    if not plan_name:
        return DEFAULT_PAID_PLAN

    plan_name_lower = plan_name.lower()

    # Check for plan type keywords in the plan name
    # Order matters - check more specific first
    if "enterprise" in plan_name_lower:
        return PLAN_FEATURES_BY_NAME["enterprise"]
    elif "professional" in plan_name_lower:
        return PLAN_FEATURES_BY_NAME["professional"]
    elif "starter" in plan_name_lower:
        return PLAN_FEATURES_BY_NAME["starter"]
    elif "trial" in plan_name_lower or "free" in plan_name_lower:
        return PLAN_FEATURES_BY_NAME["trial"]
    elif "custom" in plan_name_lower:
        return PLAN_FEATURES_BY_NAME["custom"]

    # Unknown plan name - default to basic paid plan (no teams)
    logger.info(f"Unknown plan name '{plan_name}', using DEFAULT_PAID_PLAN")
    return DEFAULT_PAID_PLAN


class TenantAdminService:
    """
    Service for managing Tenant Admin role and permissions (RBAC02).
    """

    def __init__(self, tenant_db: AsyncSession, main_db: AsyncSession = None):
        self.tenant_db = tenant_db
        self.main_db = main_db

    async def get_tenant_admin_count(self) -> int:
        """
        Get count of active Tenant Admins for the current tenant.
        """
        try:
            # Check users table for role = 'admin' or 'tenant_admin'
            result = await self.tenant_db.execute(
                text("""
                    SELECT COUNT(*) FROM users
                    WHERE is_active = true
                    AND (LOWER(role) = 'admin' OR LOWER(role) = 'tenant_admin')
                """)
            )
            return result.scalar() or 0
        except Exception as e:
            logger.error(f"Error getting tenant admin count: {e}")
            return 0

    async def get_tenant_admins(self) -> List[Dict[str, Any]]:
        """
        Get list of all active Tenant Admins.
        """
        try:
            result = await self.tenant_db.execute(
                text("""
                    SELECT id, email, full_name, role, is_active, created_at
                    FROM users
                    WHERE is_active = true
                    AND (LOWER(role) = 'admin' OR LOWER(role) = 'tenant_admin')
                    ORDER BY created_at ASC
                """)
            )
            rows = result.fetchall()
            return [
                {
                    "id": row[0],
                    "email": row[1],
                    "full_name": row[2],
                    "role": row[3],
                    "is_active": row[4],
                    "created_at": row[5],
                }
                for row in rows
            ]
        except Exception as e:
            logger.error(f"Error getting tenant admins: {e}")
            return []

    async def is_last_tenant_admin(self, user_id: UUID) -> bool:
        """
        Check if the given user is the last active Tenant Admin.
        """
        admins = await self.get_tenant_admins()
        if len(admins) <= 1:
            # Check if the user is in the admin list
            for admin in admins:
                if str(admin["id"]) == str(user_id):
                    return True
        return False

    async def validate_admin_action(
        self,
        user_id: UUID,
        action: str,  # "deactivate", "role_change", "revoke"
        new_role: str = None,
    ) -> Tuple[bool, str]:
        """
        Validate that an action won't leave the tenant without a Tenant Admin.
        Returns (is_valid, error_message).
        """
        # Get current user's role
        try:
            result = await self.tenant_db.execute(
                text("SELECT role, is_active FROM users WHERE id = :uid"),
                {"uid": user_id}
            )
            row = result.fetchone()
            if not row:
                return True, ""  # User not found, allow action (will fail elsewhere)

            current_role = (row[0] or "").lower()
            is_active = row[1]

            # If user is not an admin, no restriction
            if current_role not in ["admin", "tenant_admin"]:
                return True, ""

            # If user is already inactive, no restriction
            if not is_active:
                return True, ""

        except Exception as e:
            logger.error(f"Error checking user role: {e}")
            return True, ""

        # Check if this is the last admin
        if await self.is_last_tenant_admin(user_id):
            if action == "deactivate":
                return False, "Cannot deactivate the last Tenant Admin. Assign another admin first."
            elif action == "role_change":
                if new_role and new_role.lower() not in ["admin", "tenant_admin"]:
                    return False, "Cannot change role of the last Tenant Admin. Assign another admin first."
            elif action == "revoke":
                return False, "Cannot revoke Tenant Admin role from the last admin. Assign another admin first."

        return True, ""

    async def get_plan_features(self, tenant_id: UUID = None) -> Dict[str, Any]:
        """
        Get features available for the tenant's current plan.
        Uses plan_tier from main DB plans table to determine team permissions.
        """
        plan_id = 1  # Default to Free Trial
        plan_name = None
        plan_tier = None

        # Try to get plan from company_settings first
        try:
            result = await self.tenant_db.execute(
                text("SELECT current_plan_id, current_plan_name FROM company_settings LIMIT 1")
            )
            row = result.fetchone()
            if row:
                if row[0]:
                    plan_id = row[0]
                if row[1]:
                    plan_name = row[1]
        except Exception as e:
            logger.debug(f"Error getting plan from company_settings: {e}")

            # Fall back to main DB tenant table
            if self.main_db and tenant_id:
                try:
                    result = await self.main_db.execute(
                        text("SELECT plan_id FROM tenants WHERE id = :tid"),
                        {"tid": tenant_id}
                    )
                    row = result.fetchone()
                    if row and row[0]:
                        plan_id = row[0]
                except Exception as e2:
                    logger.debug(f"Error getting plan from tenants: {e2}")

        # Get plan_tier from main DB plans table
        if self.main_db and plan_id:
            try:
                result = await self.main_db.execute(
                    text("SELECT plan_tier FROM plans WHERE id = :plan_id LIMIT 1"),
                    {"plan_id": plan_id}
                )
                tier_row = result.fetchone()
                if tier_row and tier_row[0]:
                    plan_tier = tier_row[0]
                    logger.debug(f"Retrieved plan_tier from plans table: {plan_tier}")
            except Exception as e:
                logger.debug(f"Error getting plan_tier from plans table: {e}")

        # If plan_id is in known range (1-5), use PLAN_FEATURES
        if plan_id in PLAN_FEATURES:
            logger.debug(f"Using PLAN_FEATURES for plan_id: {plan_id}")
            return PLAN_FEATURES[plan_id]

        # For unknown plan_id, use plan_tier to determine features
        if plan_tier:
            plan_tier_upper = plan_tier.upper()
            # Only allow teams for PROFESSIONAL and ENTERPRISE tiers
            if plan_tier_upper in ["PROFESSIONAL", "ENTERPRISE"]:
                features = PLAN_FEATURES_BY_NAME.get(plan_tier.lower(), DEFAULT_PAID_PLAN)
                logger.info(f"Matched plan by tier: plan_id={plan_id}, plan_tier='{plan_tier}', teams_enabled={features.get('teams_enabled')}")
                return features

        # Fallback to plan_name matching if tier not available
        if plan_name:
            features = get_plan_features_by_name(plan_name)
            logger.info(f"Matched plan by name: plan_id={plan_id}, plan_name='{plan_name}', teams_enabled={features.get('teams_enabled')}")
            return features

        # Last fallback - unknown plan without tier or name (disable teams)
        logger.info(f"Using DEFAULT_PAID_PLAN for unknown plan_id: {plan_id} (no plan_tier or plan_name)")
        return DEFAULT_PAID_PLAN

    async def is_feature_available(self, feature: str, tenant_id: UUID = None) -> bool:
        """
        Check if a feature is available in the tenant's plan.
        """
        plan_features = await self.get_plan_features(tenant_id)
        return feature in plan_features.get("features", [])

    async def is_teams_enabled(self, tenant_id: UUID = None) -> Tuple[bool, int, int]:
        """
        Check if teams feature is enabled for the tenant's plan.
        Returns (is_enabled, max_teams, max_team_size).
        """
        plan_features = await self.get_plan_features(tenant_id)
        return (
            plan_features.get("teams_enabled", False),
            plan_features.get("max_teams", 0),
            plan_features.get("max_team_size", 0),
        )

    async def get_current_team_count(self) -> int:
        """
        Get current number of teams in the tenant.
        """
        try:
            result = await self.tenant_db.execute(
                text("SELECT COUNT(*) FROM teams WHERE is_active = true")
            )
            return result.scalar() or 0
        except Exception as e:
            # Teams table may not exist
            logger.debug(f"Error getting team count (table may not exist): {e}")
            return 0

    async def validate_team_creation(self, tenant_id: UUID = None) -> Tuple[bool, str]:
        """
        Validate if a new team can be created based on plan limits.
        Returns (is_valid, error_message).
        """
        teams_enabled, max_teams, _ = await self.is_teams_enabled(tenant_id)

        if not teams_enabled:
            return False, "Team creation is not available in your current plan. Please upgrade to Professional or higher."

        if max_teams != -1:  # Not unlimited
            current_count = await self.get_current_team_count()
            if current_count >= max_teams:
                return False, f"You have reached the maximum number of teams ({max_teams}) for your plan."

        return True, ""

    async def get_consumption_metrics(self, tenant_id: UUID = None) -> Dict[str, Any]:
        """
        Get unit consumption metrics for the Tenant Admin dashboard.
        """
        metrics = {
            "resume_uploads": {"used": 0, "limit": 0, "remaining": 0, "percentage": 0},
            "resume_scoring": {"used": 0, "limit": 0, "remaining": 0, "percentage": 0},
            "assessments": {"used": 0, "limit": 0, "remaining": 0, "percentage": 0},
            "ai_interviews": {"used": 0, "limit": 0, "remaining": 0, "percentage": 0},
            "storage_gb": {"used": 0, "limit": 0, "remaining": 0, "percentage": 0},
            "seats": {"used": 0, "limit": 0, "remaining": 0, "percentage": 0},
        }

        try:
            # Get limits from company_settings
            result = await self.tenant_db.execute(
                text("""
                    SELECT max_resume_uploads, max_resume_searches, max_assessments,
                           max_ai_interviews, storage_limit_gb, max_seats,
                           current_resume_count, current_seat_count, current_storage_used_gb
                    FROM company_settings LIMIT 1
                """)
            )
            row = result.fetchone()
            if row:
                # Resume uploads
                limit = row[0] or 0
                used = row[6] or 0
                if limit == -1:
                    metrics["resume_uploads"] = {"used": used, "limit": "Unlimited", "remaining": "Unlimited", "percentage": 0}
                else:
                    metrics["resume_uploads"] = {
                        "used": used,
                        "limit": limit,
                        "remaining": max(0, limit - used),
                        "percentage": int((used / limit) * 100) if limit > 0 else 0,
                    }

                # Resume scoring
                limit = row[1] or 0
                if limit == -1:
                    metrics["resume_scoring"] = {"used": 0, "limit": "Unlimited", "remaining": "Unlimited", "percentage": 0}
                else:
                    metrics["resume_scoring"] = {"used": 0, "limit": limit, "remaining": limit, "percentage": 0}

                # Assessments
                limit = row[2] or 0
                if limit == -1:
                    metrics["assessments"] = {"used": 0, "limit": "Unlimited", "remaining": "Unlimited", "percentage": 0}
                else:
                    metrics["assessments"] = {"used": 0, "limit": limit, "remaining": limit, "percentage": 0}

                # AI Interviews
                limit = row[3] or 0
                if limit == -1:
                    metrics["ai_interviews"] = {"used": 0, "limit": "Unlimited", "remaining": "Unlimited", "percentage": 0}
                else:
                    metrics["ai_interviews"] = {"used": 0, "limit": limit, "remaining": limit, "percentage": 0}

                # Storage
                limit = row[4] or 0
                used = float(row[8] or 0)
                if limit == -1:
                    metrics["storage_gb"] = {"used": used, "limit": "Unlimited", "remaining": "Unlimited", "percentage": 0}
                else:
                    metrics["storage_gb"] = {
                        "used": used,
                        "limit": limit,
                        "remaining": max(0, limit - used),
                        "percentage": int((used / limit) * 100) if limit > 0 else 0,
                    }

                # Seats
                limit = row[5] or 5
                used = row[7] or 0
                if limit == -1:
                    metrics["seats"] = {"used": used, "limit": "Unlimited", "remaining": "Unlimited", "percentage": 0}
                else:
                    metrics["seats"] = {
                        "used": used,
                        "limit": limit,
                        "remaining": max(0, limit - used),
                        "percentage": int((used / limit) * 100) if limit > 0 else 0,
                    }

        except Exception as e:
            logger.error(f"Error getting consumption metrics: {e}")

        return metrics

    async def get_billing_visibility(self, tenant_id: UUID = None) -> Dict[str, Any]:
        """
        Get billing and subscription details visible to Tenant Admin.
        """
        billing = {
            "plan_name": "Free Trial",
            "plan_id": 1,
            "billing_cycle": None,
            "subscription_status": "trial",
            "plan_start_date": None,
            "plan_expiry_date": None,
            "trial_end_date": None,
            "payment_status": "none",
            "resource_limits": {},
        }

        try:
            result = await self.tenant_db.execute(
                text("""
                    SELECT current_plan_id, current_plan_name, subscription_status,
                           plan_start_date, plan_expiry_date, trial_start_date, trial_end_date,
                           payment_status, max_seats, max_jobs, max_resume_uploads,
                           max_resume_searches, max_assessments, max_ai_interviews, storage_limit_gb
                    FROM company_settings LIMIT 1
                """)
            )
            row = result.fetchone()
            if row:
                billing = {
                    "plan_id": row[0] or 1,
                    "plan_name": row[1] or "Free Trial",
                    "subscription_status": row[2] or "trial",
                    "plan_start_date": row[3].isoformat() if row[3] else None,
                    "plan_expiry_date": row[4].isoformat() if row[4] else None,
                    "trial_start_date": row[5].isoformat() if row[5] else None,
                    "trial_end_date": row[6].isoformat() if row[6] else None,
                    "payment_status": row[7] or "none",
                    "resource_limits": {
                        "max_seats": row[8] or 5,
                        "max_jobs": row[9] or 5,
                        "max_resume_uploads": row[10] or 100,
                        "max_resume_searches": row[11] or 100,
                        "max_assessments": row[12] or 10,
                        "max_ai_interviews": row[13] or 10,
                        "storage_limit_gb": row[14] or 5,
                    },
                }
        except Exception as e:
            logger.error(f"Error getting billing visibility: {e}")

        return billing


async def validate_tenant_admin_deactivation(
    tenant_db: AsyncSession,
    main_db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    current_user_id: UUID,
    request=None,
) -> Tuple[bool, str]:
    """
    Validate that deactivating a user won't leave the tenant without a Tenant Admin.
    Logs audit if blocked.
    """
    service = TenantAdminService(tenant_db, main_db)
    is_valid, error_message = await service.validate_admin_action(user_id, "deactivate")

    if not is_valid and main_db:
        # Log audit for blocked action
        try:
            await log_audit(
                db=main_db,
                tenant_id=tenant_id,
                user_id=current_user_id,
                action=AuditAction.LAST_ADMIN_REVOKE_BLOCKED,
                entity_type="user",
                entity_id=user_id,
                details={
                    "action_attempted": "deactivate",
                    "reason": error_message,
                },
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("user-agent") if request else None,
            )
        except Exception as e:
            logger.error(f"Failed to log LAST_ADMIN_REVOKE_BLOCKED audit: {e}")

    return is_valid, error_message


async def validate_tenant_admin_role_change(
    tenant_db: AsyncSession,
    main_db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    new_role: str,
    current_user_id: UUID,
    request=None,
) -> Tuple[bool, str]:
    """
    Validate that changing a user's role won't leave the tenant without a Tenant Admin.
    Logs audit if blocked.
    """
    service = TenantAdminService(tenant_db, main_db)
    is_valid, error_message = await service.validate_admin_action(user_id, "role_change", new_role)

    if not is_valid and main_db:
        # Log audit for blocked action
        try:
            await log_audit(
                db=main_db,
                tenant_id=tenant_id,
                user_id=current_user_id,
                action=AuditAction.LAST_ADMIN_REVOKE_BLOCKED,
                entity_type="user",
                entity_id=user_id,
                details={
                    "action_attempted": "role_change",
                    "new_role": new_role,
                    "reason": error_message,
                },
                ip_address=get_client_ip(request),
                user_agent=request.headers.get("user-agent") if request else None,
            )
        except Exception as e:
            logger.error(f"Failed to log LAST_ADMIN_REVOKE_BLOCKED audit: {e}")

    return is_valid, error_message
