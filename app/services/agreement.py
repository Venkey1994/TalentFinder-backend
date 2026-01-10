"""
Tenant Agreement Acceptance Logging Service

Implements all agreement-related business logic:
- Agreement logging and tracking
- Agreement validation and enforcement
- Audit log generation
- Compliance reporting
"""
from typing import Optional, Dict, List, Tuple
from uuid import UUID
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, func, or_
from user_agents import parse as parse_user_agent

from app.models.agreement import (
    TenantAgreementLog,
    AgreementAuditLog,
    AgreementVersion,
    AgreementType,
    AgreementAction,
)


class AgreementError(Exception):
    """Base exception for agreement operations"""
    pass


class AgreementNotAcceptedError(AgreementError):
    """Raised when required agreement has not been accepted"""
    pass


class AgreementService:
    """
    Service for managing tenant agreement acceptance.

    Implements:
    - Agreement Logging Validation
    - Log Attribution
    - Immutability (no update/delete methods)
    - Tenant-Level Isolation
    - Audit Log Generation
    - Feature Access Enforcement
    - Compliance Reporting
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    # =========================================================================
    # AGREEMENT LOGGING
    # =========================================================================

    async def log_agreement_acceptance(
        self,
        user_email: str,
        agreement_type: str,
        agreement_version: str,
        agreement_status: str,
        ip_address: str,
        user_agent: str,
        tenant_id: Optional[UUID] = None,
        pending_registration_id: Optional[UUID] = None,
        user_id: Optional[UUID] = None,
        user_name: Optional[str] = None,
        agreement_document_id: Optional[UUID] = None,
        agreement_document_url: Optional[str] = None,
        agreement_hash: Optional[str] = None,
        context_type: Optional[str] = None,
        context_reference_id: Optional[UUID] = None,
        context_reference_type: Optional[str] = None,
        screen_resolution: Optional[str] = None,
        device_fingerprint: Optional[str] = None,
        session_id: Optional[str] = None,
        request_id: Optional[str] = None,
        agreement_text_snapshot: Optional[str] = None,
    ) -> Dict:
        """
        Log a tenant agreement acceptance action.

        This creates an immutable agreement record with all required attributes.

        Requirements fulfilled:
        - Log Attribution: All required attributes captured
        - Immutability: Records cannot be modified
        - Audit Log Generation: Creates audit entry

        Args:
            user_email: Email of user accepting (required)
            agreement_type: TERMS_OF_SERVICE, PRIVACY_POLICY, etc.
            agreement_version: Version string (e.g., "v2.1", "2024-01-15")
            agreement_status: ACCEPT, DECLINE, or REVOKE
            ip_address: Client IP address (required)
            user_agent: Client user agent string (required)
            tenant_id: Tenant UUID (nullable for pre-signup)
            pending_registration_id: For pre-signup tracking
            ... (other optional context)

        Returns:
            Dict with agreement log details
        """
        if agreement_type not in [t.value for t in AgreementType]:
            raise AgreementError(f"Invalid agreement type: {agreement_type}")

        if agreement_status not in [a.value for a in AgreementAction]:
            raise AgreementError(f"Invalid agreement status: {agreement_status}")

        # Parse user agent for device/browser info
        parsed_ua = parse_user_agent(user_agent) if user_agent else None

        device_type = "unknown"
        browser_name = None
        browser_version = None
        os_name = None
        os_version = None

        if parsed_ua:
            if parsed_ua.is_mobile:
                device_type = "mobile"
            elif parsed_ua.is_tablet:
                device_type = "tablet"
            elif parsed_ua.is_pc:
                device_type = "desktop"

            browser_name = parsed_ua.browser.family
            browser_version = parsed_ua.browser.version_string
            os_name = parsed_ua.os.family
            os_version = parsed_ua.os.version_string

        # Create immutable agreement log
        agreement_log = TenantAgreementLog(
            tenant_id=tenant_id,
            pending_registration_id=pending_registration_id,
            user_id=user_id,
            user_email=user_email,
            user_name=user_name,
            agreement_type=agreement_type,
            agreement_version=agreement_version,
            agreement_status=agreement_status,
            agreement_action=agreement_status,  # Same as status for now
            agreement_document_id=agreement_document_id,
            agreement_document_url=agreement_document_url,
            agreement_hash=agreement_hash,
            context_type=context_type,
            context_reference_id=context_reference_id,
            context_reference_type=context_reference_type,
            ip_address=ip_address,
            user_agent=user_agent,
            device_type=device_type,
            browser_name=browser_name,
            browser_version=browser_version,
            os_name=os_name,
            os_version=os_version,
            screen_resolution=screen_resolution,
            device_fingerprint=device_fingerprint,
            session_id=session_id,
            request_id=request_id,
            agreement_text_snapshot=agreement_text_snapshot,
        )
        self.db.add(agreement_log)
        await self.db.flush()  # Get the ID

        # Create audit log entry
        audit_action = f"AGREEMENT_{agreement_status}"
        audit_log = AgreementAuditLog(
            tenant_id=tenant_id,
            action=audit_action,
            agreement_log_id=agreement_log.id,
            actor_type="TENANT_USER",
            actor_id=user_id,
            actor_email=user_email,
            actor_name=user_name,
            agreement_type=agreement_type,
            agreement_version=agreement_version,
            ip_address=ip_address,
            user_agent=user_agent,
            details={
                "pending_registration_id": str(pending_registration_id) if pending_registration_id else None,
                "context_type": context_type,
                "context_reference_id": str(context_reference_id) if context_reference_id else None,
            }
        )
        self.db.add(audit_log)

        # Update agreement_log with audit reference
        agreement_log.audit_log_id = audit_log.id

        await self.db.commit()
        await self.db.refresh(agreement_log)

        return self._agreement_log_to_dict(agreement_log)

    async def log_multiple_agreements(
        self,
        user_email: str,
        agreements: List[Dict],  # [{"type": "TERMS_OF_SERVICE", "version": "v2.1"}, ...]
        ip_address: str,
        user_agent: str,
        tenant_id: Optional[UUID] = None,
        pending_registration_id: Optional[UUID] = None,
        user_id: Optional[UUID] = None,
        user_name: Optional[str] = None,
        context_type: Optional[str] = None,
    ) -> List[Dict]:
        """
        Log multiple agreement acceptances at once (e.g., during signup).

        Args:
            user_email: Email of user accepting
            agreements: List of {"type": ..., "version": ...} dicts
            ip_address: Client IP
            user_agent: Client user agent
            tenant_id: Tenant UUID (nullable for pre-signup)
            pending_registration_id: For pre-signup
            user_id: User UUID
            user_name: User name
            context_type: Context (signup, plan_activation, etc.)

        Returns:
            List of agreement log details
        """
        results = []
        for agreement in agreements:
            result = await self.log_agreement_acceptance(
                user_email=user_email,
                agreement_type=agreement.get("type"),
                agreement_version=agreement.get("version", "v1.0"),
                agreement_status=AgreementAction.ACCEPT.value,
                ip_address=ip_address,
                user_agent=user_agent,
                tenant_id=tenant_id,
                pending_registration_id=pending_registration_id,
                user_id=user_id,
                user_name=user_name,
                context_type=context_type,
            )
            results.append(result)
        return results

    # =========================================================================
    # AGREEMENT VALIDATION & ENFORCEMENT
    # =========================================================================

    async def check_agreement(
        self,
        agreement_type: str,
        tenant_id: Optional[UUID] = None,
        user_email: Optional[str] = None,
        pending_registration_id: Optional[UUID] = None,
    ) -> Dict:
        """
        Check if a specific agreement has been accepted.

        Feature Access Enforcement: Returns status for feature access decisions.

        Args:
            agreement_type: Type of agreement to check
            tenant_id: Tenant UUID
            user_email: User email
            pending_registration_id: For pre-signup checks

        Returns:
            Dict with acceptance status and details
        """
        query = select(TenantAgreementLog).where(
            and_(
                TenantAgreementLog.agreement_type == agreement_type,
                TenantAgreementLog.agreement_status == AgreementAction.ACCEPT.value,
            )
        )

        # Apply filters
        if tenant_id:
            query = query.where(TenantAgreementLog.tenant_id == tenant_id)
        if user_email:
            query = query.where(TenantAgreementLog.user_email == user_email)
        if pending_registration_id:
            query = query.where(TenantAgreementLog.pending_registration_id == pending_registration_id)

        # Get most recent acceptance
        query = query.order_by(TenantAgreementLog.created_at.desc()).limit(1)

        result = await self.db.execute(query)
        agreement_log = result.scalar_one_or_none()

        if agreement_log:
            return {
                "has_accepted": True,
                "agreement_log_id": str(agreement_log.id),
                "agreement_version": agreement_log.agreement_version,
                "accepted_at": agreement_log.created_at.isoformat(),
                "accepted_by": agreement_log.user_email,
            }
        else:
            return {
                "has_accepted": False,
                "agreement_log_id": None,
                "message": f"Agreement '{agreement_type}' has not been accepted",
            }

    async def check_required_agreements(
        self,
        required_types: List[str],
        tenant_id: Optional[UUID] = None,
        user_email: Optional[str] = None,
        pending_registration_id: Optional[UUID] = None,
    ) -> Dict:
        """
        Check if all required agreements have been accepted.

        Args:
            required_types: List of agreement types to check
            tenant_id: Tenant UUID
            user_email: User email
            pending_registration_id: For pre-signup

        Returns:
            Dict with overall status and per-agreement details
        """
        results = {}
        all_accepted = True

        for agreement_type in required_types:
            check = await self.check_agreement(
                agreement_type=agreement_type,
                tenant_id=tenant_id,
                user_email=user_email,
                pending_registration_id=pending_registration_id,
            )
            results[agreement_type] = check
            if not check["has_accepted"]:
                all_accepted = False

        return {
            "all_accepted": all_accepted,
            "agreements": results,
            "missing": [t for t in required_types if not results[t]["has_accepted"]],
        }

    async def require_agreements(
        self,
        required_types: List[str],
        tenant_id: Optional[UUID] = None,
        user_email: Optional[str] = None,
    ) -> None:
        """
        Require all specified agreements - raises exception if any missing.

        Feature Access Enforcement: Blocks access with clear error if missing.

        Args:
            required_types: List of required agreement types
            tenant_id: Tenant UUID
            user_email: User email

        Raises:
            AgreementNotAcceptedError: If any required agreement is missing
        """
        check = await self.check_required_agreements(
            required_types=required_types,
            tenant_id=tenant_id,
            user_email=user_email,
        )

        if not check["all_accepted"]:
            missing = check["missing"]
            raise AgreementNotAcceptedError(
                f"The following agreements must be accepted before accessing platform features: {', '.join(missing)}. "
                "Please review and accept the required agreements to proceed."
            )

    # =========================================================================
    # COMPLIANCE REPORTING
    # =========================================================================

    async def get_agreement_logs(
        self,
        tenant_id: Optional[UUID] = None,
        agreement_type: Optional[str] = None,
        agreement_status: Optional[str] = None,
        user_email: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[Dict], int]:
        """
        Get agreement logs for compliance reporting.

        Compliance Reporting: Logs available for regulatory audits,
        subscription validation, and dispute resolution.

        Args:
            tenant_id: Filter by tenant (required for tenant-level isolation)
            agreement_type: Filter by type
            agreement_status: Filter by status
            user_email: Filter by user
            start_date: Filter from date
            end_date: Filter to date
            limit: Max records
            offset: Pagination offset

        Returns:
            Tuple of (list of agreement logs, total count)
        """
        # Build query
        query = select(TenantAgreementLog)
        count_query = select(func.count(TenantAgreementLog.id))

        # Apply tenant filter
        if tenant_id:
            query = query.where(TenantAgreementLog.tenant_id == tenant_id)
            count_query = count_query.where(TenantAgreementLog.tenant_id == tenant_id)

        if agreement_type:
            query = query.where(TenantAgreementLog.agreement_type == agreement_type)
            count_query = count_query.where(TenantAgreementLog.agreement_type == agreement_type)

        if agreement_status:
            query = query.where(TenantAgreementLog.agreement_status == agreement_status)
            count_query = count_query.where(TenantAgreementLog.agreement_status == agreement_status)

        if user_email:
            query = query.where(TenantAgreementLog.user_email == user_email)
            count_query = count_query.where(TenantAgreementLog.user_email == user_email)

        if start_date:
            query = query.where(TenantAgreementLog.created_at >= start_date)
            count_query = count_query.where(TenantAgreementLog.created_at >= start_date)

        if end_date:
            query = query.where(TenantAgreementLog.created_at <= end_date)
            count_query = count_query.where(TenantAgreementLog.created_at <= end_date)

        # Get total count
        count_result = await self.db.execute(count_query)
        total = count_result.scalar() or 0

        # Get paginated results
        query = query.order_by(TenantAgreementLog.created_at.desc())
        query = query.limit(limit).offset(offset)

        result = await self.db.execute(query)
        logs = result.scalars().all()

        return [self._agreement_log_to_dict(log) for log in logs], total

    async def get_agreement_audit_trail(
        self,
        tenant_id: Optional[UUID] = None,
        agreement_log_id: Optional[UUID] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[Dict], int]:
        """
        Get agreement audit trail for compliance.

        Args:
            tenant_id: Filter by tenant
            agreement_log_id: Filter by specific agreement log
            start_date: Filter from date
            end_date: Filter to date
            limit: Max records
            offset: Pagination offset

        Returns:
            Tuple of (list of audit logs, total count)
        """
        query = select(AgreementAuditLog)
        count_query = select(func.count(AgreementAuditLog.id))

        if tenant_id:
            query = query.where(AgreementAuditLog.tenant_id == tenant_id)
            count_query = count_query.where(AgreementAuditLog.tenant_id == tenant_id)

        if agreement_log_id:
            query = query.where(AgreementAuditLog.agreement_log_id == agreement_log_id)
            count_query = count_query.where(AgreementAuditLog.agreement_log_id == agreement_log_id)

        if start_date:
            query = query.where(AgreementAuditLog.created_at >= start_date)
            count_query = count_query.where(AgreementAuditLog.created_at >= start_date)

        if end_date:
            query = query.where(AgreementAuditLog.created_at <= end_date)
            count_query = count_query.where(AgreementAuditLog.created_at <= end_date)

        count_result = await self.db.execute(count_query)
        total = count_result.scalar() or 0

        query = query.order_by(AgreementAuditLog.created_at.desc())
        query = query.limit(limit).offset(offset)

        result = await self.db.execute(query)
        logs = result.scalars().all()

        return [self._audit_log_to_dict(log) for log in logs], total

    async def log_agreement_access(
        self,
        action: str,
        actor_type: str,
        tenant_id: Optional[UUID] = None,
        actor_id: Optional[UUID] = None,
        actor_email: Optional[str] = None,
        actor_name: Optional[str] = None,
        actor_role: Optional[str] = None,
        agreement_log_id: Optional[UUID] = None,
        agreement_type: Optional[str] = None,
        agreement_version: Optional[str] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        details: Optional[Dict] = None,
    ) -> UUID:
        """
        Log access to agreement data for audit purposes.

        Args:
            action: AGREEMENT_LOGS_VIEWED, AGREEMENT_EXPORTED, etc.
            actor_type: TENANT_USER, BI_STAFF, SYSTEM
            ... (other context)

        Returns:
            Audit log ID
        """
        audit_log = AgreementAuditLog(
            tenant_id=tenant_id,
            action=action,
            agreement_log_id=agreement_log_id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_email=actor_email,
            actor_name=actor_name,
            actor_role=actor_role,
            agreement_type=agreement_type,
            agreement_version=agreement_version,
            ip_address=ip_address,
            user_agent=user_agent,
            details=details or {},
        )
        self.db.add(audit_log)
        await self.db.commit()
        await self.db.refresh(audit_log)

        return audit_log.id

    # =========================================================================
    # AGREEMENT VERSION MANAGEMENT
    # =========================================================================

    async def get_current_agreement_version(
        self,
        agreement_type: str,
    ) -> Optional[Dict]:
        """
        Get the current active version of an agreement.

        Args:
            agreement_type: Type of agreement

        Returns:
            Agreement version details or None
        """
        result = await self.db.execute(
            select(AgreementVersion).where(
                and_(
                    AgreementVersion.agreement_type == agreement_type,
                    AgreementVersion.is_active == True,
                )
            ).order_by(AgreementVersion.effective_date.desc()).limit(1)
        )
        version = result.scalar_one_or_none()

        if version:
            return {
                "id": str(version.id),
                "agreement_type": version.agreement_type,
                "version": version.version,
                "title": version.title,
                "summary": version.summary,
                "content": version.content,
                "document_url": version.document_url,
                "effective_date": version.effective_date.isoformat() if version.effective_date else None,
            }
        return None

    async def check_version_update_required(
        self,
        agreement_type: str,
        tenant_id: Optional[UUID] = None,
        user_email: Optional[str] = None,
    ) -> Dict:
        """
        Check if user needs to accept a newer version of an agreement.

        Args:
            agreement_type: Type of agreement
            tenant_id: Tenant UUID
            user_email: User email

        Returns:
            Dict with update required status and version info
        """
        # Get current version
        current = await self.get_current_agreement_version(agreement_type)
        if not current:
            return {"update_required": False, "message": "No active version found"}

        # Get user's last accepted version
        check = await self.check_agreement(
            agreement_type=agreement_type,
            tenant_id=tenant_id,
            user_email=user_email,
        )

        if not check["has_accepted"]:
            return {
                "update_required": True,
                "current_version": current["version"],
                "accepted_version": None,
                "message": f"Agreement '{agreement_type}' has never been accepted",
            }

        # Compare versions
        if check["agreement_version"] != current["version"]:
            return {
                "update_required": True,
                "current_version": current["version"],
                "accepted_version": check["agreement_version"],
                "message": f"New version {current['version']} available (you accepted {check['agreement_version']})",
            }

        return {
            "update_required": False,
            "current_version": current["version"],
            "accepted_version": check["agreement_version"],
        }

    # =========================================================================
    # HELPER METHODS
    # =========================================================================

    def _agreement_log_to_dict(self, log: TenantAgreementLog) -> Dict:
        """Convert TenantAgreementLog to dictionary."""
        return {
            "id": str(log.id),
            "tenant_id": str(log.tenant_id) if log.tenant_id else None,
            "pending_registration_id": str(log.pending_registration_id) if log.pending_registration_id else None,
            "user_id": str(log.user_id) if log.user_id else None,
            "user_email": log.user_email,
            "user_name": log.user_name,
            "agreement_type": log.agreement_type,
            "agreement_version": log.agreement_version,
            "agreement_status": log.agreement_status,
            "agreement_action": log.agreement_action,
            "agreement_document_url": log.agreement_document_url,
            "context_type": log.context_type,
            "context_reference_id": str(log.context_reference_id) if log.context_reference_id else None,
            "context_reference_type": log.context_reference_type,
            "ip_address": log.ip_address,
            "device_type": log.device_type,
            "browser_name": log.browser_name,
            "browser_version": log.browser_version,
            "os_name": log.os_name,
            "os_version": log.os_version,
            "audit_log_id": str(log.audit_log_id) if log.audit_log_id else None,
            "created_at": log.created_at.isoformat() if log.created_at else None,
        }

    def _audit_log_to_dict(self, log: AgreementAuditLog) -> Dict:
        """Convert AgreementAuditLog to dictionary."""
        return {
            "id": str(log.id),
            "tenant_id": str(log.tenant_id) if log.tenant_id else None,
            "action": log.action,
            "agreement_log_id": str(log.agreement_log_id) if log.agreement_log_id else None,
            "actor_type": log.actor_type,
            "actor_id": str(log.actor_id) if log.actor_id else None,
            "actor_email": log.actor_email,
            "actor_name": log.actor_name,
            "actor_role": log.actor_role,
            "agreement_type": log.agreement_type,
            "agreement_version": log.agreement_version,
            "ip_address": log.ip_address,
            "details": log.details,
            "created_at": log.created_at.isoformat() if log.created_at else None,
        }
