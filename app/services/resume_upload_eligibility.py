"""
Resume Upload Module Access Validation Service

Validates user eligibility before accessing Resume Upload module or AI Talent Match.

Acceptance Criteria:
- AC1: Tenant Subscription Validation
- AC2: User Authentication Validation (handled by dependencies)
- AC3: Permission Validation
- AC4: Storage Capacity Validation
- AC5: Published JD Validation for AI Talent Match
- AC6: Access Control
"""
from typing import Dict, List, Optional, Any
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from app.models.job_description import JobDescription, JDStatus
from app.models.tenant import TenantStatus
from app.services.usage_tracking import check_quota_external
from app.dependencies import CurrentUser


class EligibilityValidationResult:
    """Result of eligibility validation check"""

    def __init__(self):
        self.eligible = True
        self.validation_results = {}
        self.blocking_issues = []

    def add_validation(
        self,
        check_name: str,
        is_valid: bool,
        message: str,
        details: Optional[Dict] = None,
        is_blocking: bool = True,
    ):
        """Add a validation result"""
        self.validation_results[check_name] = {
            "valid": is_valid,
            "message": message,
            "details": details or {},
        }

        if not is_valid and is_blocking:
            self.eligible = False
            self.blocking_issues.append({
                "check": check_name,
                "message": message,
                "details": details or {},
            })

    def to_dict(self) -> Dict:
        """Convert to dictionary for API response"""
        return {
            "eligible": self.eligible,
            "validation_results": self.validation_results,
            "blocking_issues": self.blocking_issues,
        }


class ResumeUploadEligibilityService:
    """Service for validating Resume Upload module access eligibility"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def check_tenant_subscription(
        self,
        tenant_id: UUID,
        tenant_status: str,
    ) -> Dict[str, Any]:
        """
        AC1: Tenant Subscription Validation

        Tenant must be registered and subscribed to a plan.

        Args:
            tenant_id: Tenant ID
            tenant_status: Tenant status (ACTIVE, SUSPENDED, EXPIRED, etc.)

        Returns:
            Dict with validation result
        """
        # Check if tenant is ACTIVE
        if tenant_status == TenantStatus.ACTIVE.value or tenant_status == "ACTIVE":
            return {
                "valid": True,
                "message": "Tenant is registered and subscribed to an active plan",
                "details": {
                    "tenant_id": str(tenant_id),
                    "status": tenant_status,
                },
            }
        elif tenant_status == TenantStatus.SUSPENDED.value or tenant_status == "SUSPENDED":
            return {
                "valid": False,
                "message": "Tenant account is suspended. Contact support to restore access.",
                "details": {
                    "tenant_id": str(tenant_id),
                    "status": tenant_status,
                    "action_required": "Contact support to resolve suspension",
                },
            }
        elif tenant_status == TenantStatus.EXPIRED.value or tenant_status == "EXPIRED":
            return {
                "valid": False,
                "message": "Tenant subscription has expired. Please renew your plan to continue.",
                "details": {
                    "tenant_id": str(tenant_id),
                    "status": tenant_status,
                    "action_required": "Renew subscription to restore access",
                },
            }
        else:
            return {
                "valid": False,
                "message": f"Tenant status is '{tenant_status}'. Active subscription required.",
                "details": {
                    "tenant_id": str(tenant_id),
                    "status": tenant_status,
                },
            }

    def check_user_authentication(
        self,
        current_user: CurrentUser,
    ) -> Dict[str, Any]:
        """
        AC2: User Authentication Validation

        User must be logged in (already enforced by FastAPI dependencies).

        Args:
            current_user: Current authenticated user

        Returns:
            Dict with validation result
        """
        # If we reach here, user is already authenticated via JWT
        return {
            "valid": True,
            "message": "User is authenticated",
            "details": {
                "user_id": str(current_user.id),
                "email": current_user.email,
                "role": current_user.role,
            },
        }

    def check_user_permissions(
        self,
        current_user: CurrentUser,
        require_internal_db_access: bool = False,
    ) -> Dict[str, Any]:
        """
        AC3: Permission Validation

        User must have:
        - Resume Upload permission, and/or
        - Internal Resume Database Access (role-based)

        Args:
            current_user: Current authenticated user
            require_internal_db_access: If True, require internal DB access

        Returns:
            Dict with validation result
        """
        has_upload_permission = current_user.can_upload_resumes
        has_internal_db_access = current_user.can_access_internal_db

        # Check requirements
        if require_internal_db_access:
            # Require BOTH upload permission AND internal DB access
            if has_upload_permission and has_internal_db_access:
                return {
                    "valid": True,
                    "message": "User has Resume Upload permission and Internal Database Access",
                    "details": {
                        "can_upload_resumes": True,
                        "can_access_internal_db": True,
                    },
                }
            elif not has_upload_permission:
                return {
                    "valid": False,
                    "message": "User does not have Resume Upload permission. Contact your administrator.",
                    "details": {
                        "can_upload_resumes": False,
                        "can_access_internal_db": has_internal_db_access,
                        "action_required": "Request Resume Upload permission from tenant admin",
                    },
                }
            else:  # has upload but not internal DB
                return {
                    "valid": False,
                    "message": "User does not have Internal Database Access. Contact your administrator.",
                    "details": {
                        "can_upload_resumes": True,
                        "can_access_internal_db": False,
                        "action_required": "Request Internal Database Access permission from tenant admin",
                    },
                }
        else:
            # Require EITHER upload permission OR internal DB access
            if has_upload_permission or has_internal_db_access:
                permissions = []
                if has_upload_permission:
                    permissions.append("Resume Upload")
                if has_internal_db_access:
                    permissions.append("Internal Database Access")

                return {
                    "valid": True,
                    "message": f"User has required permissions: {', '.join(permissions)}",
                    "details": {
                        "can_upload_resumes": has_upload_permission,
                        "can_access_internal_db": has_internal_db_access,
                        "permissions": permissions,
                    },
                }
            else:
                return {
                    "valid": False,
                    "message": "User does not have Resume Upload permission or Internal Database Access. Contact your administrator.",
                    "details": {
                        "can_upload_resumes": False,
                        "can_access_internal_db": False,
                        "action_required": "Request Resume Upload or Internal DB Access permission from tenant admin",
                    },
                }

    async def check_storage_capacity(
        self,
        tenant_id: UUID,
    ) -> Dict[str, Any]:
        """
        AC4: Storage Capacity Validation

        Sufficient resume storage capacity must be available.

        Uses RU (Resume Upload) quota from the control plane.

        Args:
            tenant_id: Tenant ID

        Returns:
            Dict with validation result
        """
        try:
            # Check RU (Resume Upload) quota
            quota_check = await check_quota_external(
                tenant_id=str(tenant_id),
                quota_type="RU",
                amount=1,  # Check if at least 1 resume can be uploaded
            )

            if quota_check.get("allowed") is True:
                used = quota_check.get("used", 0)
                limit = quota_check.get("limit", 0)
                remaining = quota_check.get("remaining", 0)

                return {
                    "valid": True,
                    "message": f"Storage capacity available: {remaining} resumes remaining out of {limit}",
                    "details": {
                        "quota_type": "RU",
                        "used": used,
                        "limit": limit,
                        "remaining": remaining,
                        "usage_percentage": round((used / limit) * 100, 2) if limit > 0 else 0,
                    },
                }
            else:
                used = quota_check.get("used", 0)
                limit = quota_check.get("limit", 0)

                return {
                    "valid": False,
                    "message": f"Resume storage capacity exhausted. Used: {used}/{limit}. Please upgrade your plan.",
                    "details": {
                        "quota_type": "RU",
                        "used": used,
                        "limit": limit,
                        "remaining": 0,
                        "usage_percentage": 100.0,
                        "action_required": "Upgrade plan or delete old resumes to free up storage",
                    },
                }

        except Exception as e:
            # If quota check fails, assume capacity is available (fail-open)
            return {
                "valid": True,
                "message": "Storage capacity check unavailable - access granted",
                "details": {
                    "error": str(e),
                    "fallback": True,
                },
            }

    async def check_published_jds(
        self,
        tenant_id: UUID,
    ) -> Dict[str, Any]:
        """
        AC5: Published JD Validation for AI Talent Match

        At least one published JD must exist.

        Args:
            tenant_id: Tenant ID

        Returns:
            Dict with validation result
        """
        # Count published JDs
        query = select(func.count(JobDescription.id)).where(
            JobDescription.tenant_id == tenant_id,
            JobDescription.status == JDStatus.PUBLISHED.value,
        )

        result = await self.db.execute(query)
        published_count = result.scalar() or 0

        if published_count > 0:
            return {
                "valid": True,
                "message": f"Found {published_count} published job description(s)",
                "details": {
                    "published_jd_count": published_count,
                },
            }
        else:
            return {
                "valid": False,
                "message": "No published job descriptions found. Please create and publish at least one JD to use AI Talent Match.",
                "details": {
                    "published_jd_count": 0,
                    "action_required": "Create and publish a job description",
                },
            }

    async def check_eligibility(
        self,
        tenant_id: UUID,
        current_user: CurrentUser,
        tenant_status: str,
        for_ai_match: bool = False,
        require_internal_db_access: bool = False,
    ) -> EligibilityValidationResult:
        """
        Comprehensive eligibility check for Resume Upload module access.

        AC1-AC6: All acceptance criteria.

        Args:
            tenant_id: Tenant ID
            current_user: Current authenticated user
            tenant_status: Tenant status (ACTIVE, SUSPENDED, etc.)
            for_ai_match: If True, also check for published JDs (AC5)
            require_internal_db_access: If True, require internal DB access

        Returns:
            EligibilityValidationResult
        """
        result = EligibilityValidationResult()

        # AC1: Tenant Subscription Validation
        tenant_check = await self.check_tenant_subscription(tenant_id, tenant_status)
        result.add_validation(
            "tenant_subscription",
            tenant_check["valid"],
            tenant_check["message"],
            tenant_check["details"],
            is_blocking=True,
        )

        # AC2: User Authentication Validation (always passes if we reach here)
        auth_check = self.check_user_authentication(current_user)
        result.add_validation(
            "user_authentication",
            auth_check["valid"],
            auth_check["message"],
            auth_check["details"],
            is_blocking=True,
        )

        # AC3: Permission Validation
        permission_check = self.check_user_permissions(current_user, require_internal_db_access)
        result.add_validation(
            "user_permissions",
            permission_check["valid"],
            permission_check["message"],
            permission_check["details"],
            is_blocking=True,
        )

        # AC4: Storage Capacity Validation
        storage_check = await self.check_storage_capacity(tenant_id)
        result.add_validation(
            "storage_capacity",
            storage_check["valid"],
            storage_check["message"],
            storage_check["details"],
            is_blocking=True,
        )

        # AC5: Published JD Validation (only for AI Talent Match)
        if for_ai_match:
            jd_check = await self.check_published_jds(tenant_id)
            result.add_validation(
                "published_jds",
                jd_check["valid"],
                jd_check["message"],
                jd_check["details"],
                is_blocking=True,
            )

        return result

    async def check_resume_upload_eligibility(
        self,
        tenant_id: UUID,
        current_user: CurrentUser,
        tenant_status: str,
    ) -> EligibilityValidationResult:
        """
        Check eligibility for Resume Upload module.

        Validates:
        - Tenant subscription (AC1)
        - User authentication (AC2)
        - User permissions (AC3)
        - Storage capacity (AC4)

        Args:
            tenant_id: Tenant ID
            current_user: Current authenticated user
            tenant_status: Tenant status

        Returns:
            EligibilityValidationResult
        """
        return await self.check_eligibility(
            tenant_id=tenant_id,
            current_user=current_user,
            tenant_status=tenant_status,
            for_ai_match=False,
            require_internal_db_access=False,
        )

    async def check_ai_match_eligibility(
        self,
        tenant_id: UUID,
        current_user: CurrentUser,
        tenant_status: str,
    ) -> EligibilityValidationResult:
        """
        Check eligibility for AI Talent Match feature.

        Validates:
        - Tenant subscription (AC1)
        - User authentication (AC2)
        - User permissions (AC3)
        - Storage capacity (AC4)
        - Published JDs (AC5)

        Args:
            tenant_id: Tenant ID
            current_user: Current authenticated user
            tenant_status: Tenant status

        Returns:
            EligibilityValidationResult
        """
        return await self.check_eligibility(
            tenant_id=tenant_id,
            current_user=current_user,
            tenant_status=tenant_status,
            for_ai_match=True,
            require_internal_db_access=True,  # AI Match requires internal DB access
        )
