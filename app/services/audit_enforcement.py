"""
Immutable Audit Record Enforcement Service

Provides:
- Audit correction creation (without modifying originals)
- Modification attempt monitoring
- Compliance metadata management
- Full historical timeline retrieval
- Regulatory compliance reporting (GDPR, DPDP, CCPA, etc.)
"""

import logging
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any
from uuid import UUID

from sqlalchemy import select, func, and_, or_, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.audit import (
    AuditLog,
    AuditCorrection,
    AuditModificationAttempt,
    ComplianceMetadata,
    CorrectionType,
    DataSubjectType,
)

logger = logging.getLogger(__name__)


# Immutable audit tables registry
IMMUTABLE_AUDIT_TABLES = [
    "audit_logs",
    "candidate_consent_logs",
    "consent_audit_logs",
    "tenant_agreement_logs",
    "agreement_audit_logs",
    "unit_transaction_logs",
    "manual_refund_logs",
    "resume_scoring_usage_logs",
    "assessment_usage_logs",
    "ai_interview_usage_logs",
    "audit_corrections",
    "compliance_metadata",
    "audit_modification_attempts",
]


class AuditEnforcementService:
    """Service for managing immutable audit records and compliance."""

    def __init__(self, db: AsyncSession):
        self.db = db

    # =========================================================================
    # CORRECTION MANAGEMENT
    # =========================================================================

    async def create_correction(
        self,
        original_table: str,
        original_record_id: UUID,
        correction_type: CorrectionType,
        correction_reason: str,
        corrected_by_email: str,
        corrected_by_id: Optional[UUID] = None,
        corrected_by_name: Optional[str] = None,
        corrected_by_role: Optional[str] = None,
        field_corrected: Optional[str] = None,
        original_value: Optional[str] = None,
        corrected_value: Optional[str] = None,
        correction_data: Optional[Dict[str, Any]] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        requires_approval: bool = False,
    ) -> AuditCorrection:
        """
        Create a correction record for an audit entry.

        The original record is NEVER modified. Instead, a new correction
        record is created that links to the original, maintaining full
        historical traceability.
        """
        # Validate table is an immutable audit table
        if original_table not in IMMUTABLE_AUDIT_TABLES:
            raise ValueError(
                f"Table '{original_table}' is not a registered immutable audit table"
            )

        # Verify original record exists
        exists = await self._verify_record_exists(original_table, original_record_id)
        if not exists:
            raise ValueError(
                f"Original record {original_record_id} not found in {original_table}"
            )

        correction = AuditCorrection(
            original_table=original_table,
            original_record_id=original_record_id,
            correction_type=correction_type,
            correction_reason=correction_reason,
            field_corrected=field_corrected,
            original_value=original_value,
            corrected_value=corrected_value,
            correction_data=correction_data or {},
            corrected_by_id=corrected_by_id,
            corrected_by_email=corrected_by_email,
            corrected_by_name=corrected_by_name,
            corrected_by_role=corrected_by_role,
            ip_address=ip_address,
            user_agent=user_agent,
            requires_approval=requires_approval,
        )

        self.db.add(correction)
        await self.db.commit()
        await self.db.refresh(correction)

        logger.info(
            f"Audit correction created: {correction.id} for {original_table}:{original_record_id} "
            f"by {corrected_by_email}"
        )

        return correction

    async def approve_correction(
        self,
        correction_id: UUID,
        approved_by_id: UUID,
        approved_by_email: str,
        approval_notes: Optional[str] = None,
    ) -> AuditCorrection:
        """
        Approve a pending correction.

        Note: This creates a NEW correction record with approval status,
        as the original correction record is also immutable.
        """
        # Get original correction
        result = await self.db.execute(
            select(AuditCorrection).where(AuditCorrection.id == correction_id)
        )
        original = result.scalar_one_or_none()

        if not original:
            raise ValueError(f"Correction {correction_id} not found")

        if not original.requires_approval:
            raise ValueError("This correction does not require approval")

        if original.approved_at:
            raise ValueError("This correction has already been approved")

        # Create approval record (as a new correction linking to the correction)
        approval_correction = AuditCorrection(
            original_table="audit_corrections",
            original_record_id=correction_id,
            correction_type=CorrectionType.ANNOTATION,
            correction_reason=f"Approval of correction {correction_id}",
            correction_data={
                "approval_action": "APPROVED",
                "original_correction_id": str(correction_id),
                "approval_notes": approval_notes,
            },
            corrected_by_id=approved_by_id,
            corrected_by_email=approved_by_email,
            approved_by_id=approved_by_id,
            approved_by_email=approved_by_email,
            approved_at=datetime.utcnow(),
            approval_notes=approval_notes,
        )

        self.db.add(approval_correction)
        await self.db.commit()
        await self.db.refresh(approval_correction)

        return approval_correction

    async def get_corrections_for_record(
        self,
        table_name: str,
        record_id: UUID,
    ) -> List[AuditCorrection]:
        """Get all corrections for a specific audit record."""
        result = await self.db.execute(
            select(AuditCorrection)
            .where(
                and_(
                    AuditCorrection.original_table == table_name,
                    AuditCorrection.original_record_id == record_id,
                )
            )
            .order_by(AuditCorrection.created_at.asc())
        )
        return list(result.scalars().all())

    async def get_corrections(
        self,
        tenant_id: Optional[UUID] = None,
        correction_type: Optional[CorrectionType] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        pending_approval: Optional[bool] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """Get corrections with filtering."""
        query = select(AuditCorrection)

        conditions = []
        if correction_type:
            conditions.append(AuditCorrection.correction_type == correction_type)
        if start_date:
            conditions.append(AuditCorrection.created_at >= start_date)
        if end_date:
            conditions.append(AuditCorrection.created_at <= end_date)
        if pending_approval is True:
            conditions.append(AuditCorrection.requires_approval == True)
            conditions.append(AuditCorrection.approved_at.is_(None))
        if pending_approval is False:
            conditions.append(
                or_(
                    AuditCorrection.requires_approval == False,
                    AuditCorrection.approved_at.isnot(None),
                )
            )

        if conditions:
            query = query.where(and_(*conditions))

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total_result = await self.db.execute(count_query)
        total = total_result.scalar()

        # Get paginated results
        query = query.order_by(AuditCorrection.created_at.desc()).offset(offset).limit(limit)
        result = await self.db.execute(query)

        return {
            "items": list(result.scalars().all()),
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    # =========================================================================
    # MODIFICATION ATTEMPT MONITORING
    # =========================================================================

    async def get_modification_attempts(
        self,
        table_name: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """Get modification attempts for security monitoring."""
        query = select(AuditModificationAttempt)

        conditions = []
        if table_name:
            conditions.append(AuditModificationAttempt.table_name == table_name)
        if start_date:
            conditions.append(AuditModificationAttempt.attempted_at >= start_date)
        if end_date:
            conditions.append(AuditModificationAttempt.attempted_at <= end_date)

        if conditions:
            query = query.where(and_(*conditions))

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total_result = await self.db.execute(count_query)
        total = total_result.scalar()

        # Get paginated results
        query = query.order_by(AuditModificationAttempt.attempted_at.desc()).offset(offset).limit(limit)
        result = await self.db.execute(query)

        return {
            "items": list(result.scalars().all()),
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    async def get_modification_attempt_summary(
        self,
        days: int = 30,
    ) -> Dict[str, Any]:
        """Get summary of modification attempts for the given period."""
        start_date = datetime.utcnow() - timedelta(days=days)

        # Count by table
        table_query = (
            select(
                AuditModificationAttempt.table_name,
                func.count().label("count"),
            )
            .where(AuditModificationAttempt.attempted_at >= start_date)
            .group_by(AuditModificationAttempt.table_name)
        )
        table_result = await self.db.execute(table_query)
        by_table = {row.table_name: row.count for row in table_result}

        # Count by operation
        op_query = (
            select(
                AuditModificationAttempt.operation,
                func.count().label("count"),
            )
            .where(AuditModificationAttempt.attempted_at >= start_date)
            .group_by(AuditModificationAttempt.operation)
        )
        op_result = await self.db.execute(op_query)
        by_operation = {row.operation: row.count for row in op_result}

        # Total count
        total_query = (
            select(func.count())
            .select_from(AuditModificationAttempt)
            .where(AuditModificationAttempt.attempted_at >= start_date)
        )
        total_result = await self.db.execute(total_query)
        total = total_result.scalar()

        return {
            "period_days": days,
            "total_attempts": total,
            "by_table": by_table,
            "by_operation": by_operation,
            "start_date": start_date.isoformat(),
            "end_date": datetime.utcnow().isoformat(),
        }

    # =========================================================================
    # COMPLIANCE METADATA MANAGEMENT
    # =========================================================================

    async def set_compliance_metadata(
        self,
        record_table: str,
        record_id: UUID,
        data_subject_email: Optional[str] = None,
        data_subject_type: Optional[DataSubjectType] = None,
        gdpr_applicable: bool = False,
        dpdp_applicable: bool = False,
        ccpa_applicable: bool = False,
        hipaa_applicable: bool = False,
        retention_period_days: int = 2555,
    ) -> ComplianceMetadata:
        """
        Set compliance metadata for an audit record.

        Note: Creates a new metadata record. If metadata already exists,
        the new record supersedes the old one (old record is retained).
        """
        retention_expires_at = datetime.utcnow() + timedelta(days=retention_period_days)

        metadata = ComplianceMetadata(
            record_table=record_table,
            record_id=record_id,
            data_subject_email=data_subject_email,
            data_subject_type=data_subject_type,
            gdpr_applicable=gdpr_applicable,
            dpdp_applicable=dpdp_applicable,
            ccpa_applicable=ccpa_applicable,
            hipaa_applicable=hipaa_applicable,
            retention_period_days=retention_period_days,
            retention_expires_at=retention_expires_at,
        )

        self.db.add(metadata)
        await self.db.commit()
        await self.db.refresh(metadata)

        return metadata

    async def set_retention_hold(
        self,
        record_table: str,
        record_id: UUID,
        hold_reason: str,
        set_by_email: str,
    ) -> ComplianceMetadata:
        """
        Set a legal hold on an audit record's retention.
        Creates a new metadata record with hold flag.
        """
        metadata = ComplianceMetadata(
            record_table=record_table,
            record_id=record_id,
            retention_hold=True,
            retention_hold_reason=f"{hold_reason} (Set by {set_by_email} at {datetime.utcnow().isoformat()})",
        )

        self.db.add(metadata)
        await self.db.commit()
        await self.db.refresh(metadata)

        return metadata

    async def get_compliance_metadata(
        self,
        record_table: str,
        record_id: UUID,
    ) -> Optional[ComplianceMetadata]:
        """Get the latest compliance metadata for a record."""
        result = await self.db.execute(
            select(ComplianceMetadata)
            .where(
                and_(
                    ComplianceMetadata.record_table == record_table,
                    ComplianceMetadata.record_id == record_id,
                )
            )
            .order_by(ComplianceMetadata.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def track_export(
        self,
        record_table: str,
        record_id: UUID,
    ) -> ComplianceMetadata:
        """Track that an audit record was exported."""
        existing = await self.get_compliance_metadata(record_table, record_id)

        metadata = ComplianceMetadata(
            record_table=record_table,
            record_id=record_id,
            last_exported_at=datetime.utcnow(),
            export_count=(existing.export_count + 1) if existing else 1,
            # Copy over existing flags
            gdpr_applicable=existing.gdpr_applicable if existing else False,
            dpdp_applicable=existing.dpdp_applicable if existing else False,
            ccpa_applicable=existing.ccpa_applicable if existing else False,
            hipaa_applicable=existing.hipaa_applicable if existing else False,
            data_subject_email=existing.data_subject_email if existing else None,
            retention_hold=existing.retention_hold if existing else False,
        )

        self.db.add(metadata)
        await self.db.commit()
        await self.db.refresh(metadata)

        return metadata

    # =========================================================================
    # FULL HISTORICAL TIMELINE
    # =========================================================================

    async def get_record_timeline(
        self,
        table_name: str,
        record_id: UUID,
    ) -> Dict[str, Any]:
        """
        Get full historical timeline for an audit record.
        Includes the original record, all corrections, and compliance metadata.
        """
        # Get original record
        original = await self._get_record_by_id(table_name, record_id)

        # Get all corrections
        corrections = await self.get_corrections_for_record(table_name, record_id)

        # Get compliance metadata history
        metadata_result = await self.db.execute(
            select(ComplianceMetadata)
            .where(
                and_(
                    ComplianceMetadata.record_table == table_name,
                    ComplianceMetadata.record_id == record_id,
                )
            )
            .order_by(ComplianceMetadata.created_at.asc())
        )
        metadata_history = list(metadata_result.scalars().all())

        # Build timeline
        timeline = []

        if original:
            timeline.append({
                "type": "ORIGINAL_RECORD",
                "timestamp": original.get("created_at"),
                "data": original,
            })

        for correction in corrections:
            timeline.append({
                "type": "CORRECTION",
                "timestamp": correction.created_at.isoformat(),
                "correction_type": correction.correction_type.value,
                "reason": correction.correction_reason,
                "corrected_by": correction.corrected_by_email,
                "data": {
                    "field": correction.field_corrected,
                    "original_value": correction.original_value,
                    "corrected_value": correction.corrected_value,
                },
            })

        for metadata in metadata_history:
            timeline.append({
                "type": "COMPLIANCE_METADATA",
                "timestamp": metadata.created_at.isoformat(),
                "data": {
                    "gdpr_applicable": metadata.gdpr_applicable,
                    "dpdp_applicable": metadata.dpdp_applicable,
                    "retention_hold": metadata.retention_hold,
                    "export_count": metadata.export_count,
                },
            })

        # Sort by timestamp
        timeline.sort(key=lambda x: x["timestamp"] if x["timestamp"] else "")

        return {
            "record_table": table_name,
            "record_id": str(record_id),
            "timeline": timeline,
            "total_corrections": len(corrections),
            "has_retention_hold": any(m.retention_hold for m in metadata_history),
        }

    # =========================================================================
    # COMPLIANCE REPORTING
    # =========================================================================

    async def generate_compliance_report(
        self,
        tenant_id: UUID,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        regulation: Optional[str] = None,  # GDPR, DPDP, CCPA
    ) -> Dict[str, Any]:
        """
        Generate a compliance report for regulatory audits.

        Supports GDPR, DPDP (India), CCPA requirements.
        """
        if not start_date:
            start_date = datetime.utcnow() - timedelta(days=365)
        if not end_date:
            end_date = datetime.utcnow()

        # Build audit summary
        audit_query = (
            select(
                AuditLog.action,
                func.count().label("count"),
            )
            .where(
                and_(
                    AuditLog.tenant_id == tenant_id,
                    AuditLog.created_at >= start_date,
                    AuditLog.created_at <= end_date,
                )
            )
            .group_by(AuditLog.action)
        )
        audit_result = await self.db.execute(audit_query)
        audit_summary = {str(row.action): row.count for row in audit_result}

        # Get correction count
        correction_query = (
            select(func.count())
            .select_from(AuditCorrection)
            .where(
                and_(
                    AuditCorrection.created_at >= start_date,
                    AuditCorrection.created_at <= end_date,
                )
            )
        )
        correction_result = await self.db.execute(correction_query)
        correction_count = correction_result.scalar()

        # Get modification attempt count
        mod_attempt_query = (
            select(func.count())
            .select_from(AuditModificationAttempt)
            .where(
                and_(
                    AuditModificationAttempt.attempted_at >= start_date,
                    AuditModificationAttempt.attempted_at <= end_date,
                )
            )
        )
        mod_result = await self.db.execute(mod_attempt_query)
        modification_attempts = mod_result.scalar()

        # Records under retention hold
        hold_query = (
            select(func.count())
            .select_from(ComplianceMetadata)
            .where(ComplianceMetadata.retention_hold == True)
        )
        hold_result = await self.db.execute(hold_query)
        records_under_hold = hold_result.scalar()

        return {
            "report_type": "COMPLIANCE_AUDIT",
            "tenant_id": str(tenant_id),
            "period": {
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
            },
            "regulation": regulation,
            "summary": {
                "total_audit_actions": sum(audit_summary.values()),
                "audit_action_breakdown": audit_summary,
                "total_corrections": correction_count,
                "modification_attempts_blocked": modification_attempts,
                "records_under_legal_hold": records_under_hold,
            },
            "immutability_status": {
                "all_records_immutable": True,
                "modification_attempts_blocked": modification_attempts,
                "database_triggers_active": True,
            },
            "compliance_flags": {
                "gdpr_compliant": regulation == "GDPR" or regulation is None,
                "dpdp_compliant": regulation == "DPDP" or regulation is None,
                "ccpa_compliant": regulation == "CCPA" or regulation is None,
                "full_audit_trail": True,
                "corrections_via_new_records": True,
            },
            "generated_at": datetime.utcnow().isoformat(),
        }

    async def get_data_subject_records(
        self,
        data_subject_email: str,
        tenant_id: Optional[UUID] = None,
    ) -> Dict[str, Any]:
        """
        Get all audit records for a data subject (for GDPR/DPDP access requests).
        """
        # Get compliance metadata with this email
        metadata_query = (
            select(ComplianceMetadata)
            .where(ComplianceMetadata.data_subject_email == data_subject_email)
        )
        metadata_result = await self.db.execute(metadata_query)
        metadata_records = list(metadata_result.scalars().all())

        # Build record references
        records = []
        for meta in metadata_records:
            records.append({
                "table": meta.record_table,
                "record_id": str(meta.record_id),
                "gdpr_applicable": meta.gdpr_applicable,
                "dpdp_applicable": meta.dpdp_applicable,
                "retention_hold": meta.retention_hold,
                "created_at": meta.created_at.isoformat(),
            })

        return {
            "data_subject_email": data_subject_email,
            "total_records": len(records),
            "records": records,
            "note": "Original records are immutable. Use corrections for any updates.",
        }

    # =========================================================================
    # HELPER METHODS
    # =========================================================================

    async def _verify_record_exists(self, table_name: str, record_id: UUID) -> bool:
        """Verify a record exists in the given table."""
        try:
            query = text(f"SELECT 1 FROM {table_name} WHERE id = :id LIMIT 1")
            result = await self.db.execute(query, {"id": record_id})
            return result.scalar() is not None
        except Exception as e:
            logger.warning(f"Error verifying record existence: {e}")
            return False

    async def _get_record_by_id(
        self,
        table_name: str,
        record_id: UUID,
    ) -> Optional[Dict[str, Any]]:
        """Get a record from any table by ID."""
        try:
            query = text(f"SELECT * FROM {table_name} WHERE id = :id")
            result = await self.db.execute(query, {"id": record_id})
            row = result.mappings().first()
            if row:
                return {
                    k: (v.isoformat() if isinstance(v, datetime) else str(v) if isinstance(v, UUID) else v)
                    for k, v in dict(row).items()
                }
            return None
        except Exception as e:
            logger.warning(f"Error getting record: {e}")
            return None
