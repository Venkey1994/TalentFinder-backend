"""
Resume Upload Audit Logging Service

AC7: Audit logging for all resume upload attempts
"""
from typing import Optional, Dict, List
from uuid import UUID
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, func
from fastapi import Request

from app.models.resume import ResumeUploadAttempt, UploadValidationStatus
from app.utils.file_validation import FileValidationResult


class UploadAuditService:
    """Service for logging resume upload attempts"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def log_upload_attempt(
        self,
        tenant_id: UUID,
        user_id: UUID,
        user_email: str,
        user_name: str,
        upload_type: str,  # SINGLE or BULK
        file_name: str,
        file_size: int,
        file_type: str,
        content_type: str,
        validation_status: str,
        rejection_reason: Optional[str] = None,
        resume_id: Optional[UUID] = None,
        batch_id: Optional[UUID] = None,
        tenant_status: Optional[str] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        validation_details: Optional[Dict] = None,
    ) -> ResumeUploadAttempt:
        """
        Log a resume upload attempt.

        Args:
            tenant_id: Tenant ID
            user_id: User ID who initiated upload
            user_email: User email (denormalized)
            user_name: User name (denormalized)
            upload_type: SINGLE or BULK
            file_name: Name of uploaded file
            file_size: File size in bytes
            file_type: File extension (.pdf, .doc, etc.)
            content_type: MIME type
            validation_status: ACCEPTED or REJECTED_*
            rejection_reason: Reason for rejection (if rejected)
            resume_id: ID of created resume (if accepted)
            batch_id: Batch ID (if bulk upload)
            tenant_status: Tenant status at time of upload
            ip_address: Client IP address
            user_agent: Client user agent
            validation_details: Additional validation metadata

        Returns:
            Created ResumeUploadAttempt record
        """
        attempt = ResumeUploadAttempt(
            tenant_id=tenant_id,
            user_id=user_id,
            user_email=user_email,
            user_name=user_name,
            upload_type=upload_type,
            batch_id=batch_id,
            file_name=file_name,
            file_size=file_size,
            file_type=file_type,
            content_type=content_type,
            validation_status=validation_status,
            rejection_reason=rejection_reason,
            validation_details=validation_details,
            resume_id=resume_id,
            ip_address=ip_address,
            user_agent=user_agent,
            tenant_status=tenant_status,
        )
        self.db.add(attempt)
        await self.db.flush()
        return attempt

    async def log_validation_result(
        self,
        tenant_id: UUID,
        user_id: UUID,
        user_email: str,
        user_name: str,
        upload_type: str,
        validation_result: FileValidationResult,
        resume_id: Optional[UUID] = None,
        batch_id: Optional[UUID] = None,
        tenant_status: Optional[str] = None,
        request: Optional[Request] = None,
    ) -> ResumeUploadAttempt:
        """
        Log upload attempt from FileValidationResult.

        Convenience method that extracts info from FileValidationResult.

        Args:
            tenant_id: Tenant ID
            user_id: User ID
            user_email: User email
            user_name: User name
            upload_type: SINGLE or BULK
            validation_result: FileValidationResult object
            resume_id: ID of created resume (if accepted)
            batch_id: Batch ID (if bulk upload)
            tenant_status: Tenant status
            request: FastAPI Request object (for IP/user agent)

        Returns:
            Created ResumeUploadAttempt record
        """
        # Determine validation status
        if validation_result.is_valid:
            validation_status = UploadValidationStatus.ACCEPTED.value
            rejection_reason = None
        elif validation_result.error and validation_result.error.error_type == "size":
            validation_status = UploadValidationStatus.REJECTED_SIZE.value
            rejection_reason = validation_result.error.error_message
        elif validation_result.error and validation_result.error.error_type == "format":
            validation_status = UploadValidationStatus.REJECTED_FORMAT.value
            rejection_reason = validation_result.error.error_message
        else:
            validation_status = UploadValidationStatus.REJECTED_FORMAT.value
            rejection_reason = validation_result.error.error_message if validation_result.error else "Unknown error"

        # Extract IP address and user agent from request
        ip_address = None
        user_agent = None
        if request:
            ip_address = request.client.host if request.client else None
            user_agent = request.headers.get("user-agent")

        # Build validation details
        validation_details = validation_result.to_dict()

        return await self.log_upload_attempt(
            tenant_id=tenant_id,
            user_id=user_id,
            user_email=user_email,
            user_name=user_name,
            upload_type=upload_type,
            file_name=validation_result.file_name,
            file_size=validation_result.file_size,
            file_type=validation_result.file_type,
            content_type=validation_result.content_type,
            validation_status=validation_status,
            rejection_reason=rejection_reason,
            resume_id=resume_id,
            batch_id=batch_id,
            tenant_status=tenant_status,
            ip_address=ip_address,
            user_agent=user_agent,
            validation_details=validation_details,
        )

    async def log_tenant_blocked_upload(
        self,
        tenant_id: UUID,
        user_id: UUID,
        user_email: str,
        user_name: str,
        upload_type: str,
        file_name: str,
        file_size: int,
        file_type: str,
        content_type: str,
        tenant_status: str,
        reason: str,
        request: Optional[Request] = None,
        batch_id: Optional[UUID] = None,
    ) -> ResumeUploadAttempt:
        """
        Log upload attempt blocked due to tenant status (AC8).

        Args:
            tenant_id: Tenant ID
            user_id: User ID
            user_email: User email
            user_name: User name
            upload_type: SINGLE or BULK
            file_name: File name
            file_size: File size in bytes
            file_type: File extension
            content_type: MIME type
            tenant_status: Tenant status (SUSPENDED, EXPIRED, etc.)
            reason: Reason for blocking
            request: FastAPI Request object
            batch_id: Batch ID (if bulk upload)

        Returns:
            Created ResumeUploadAttempt record
        """
        # Extract IP address and user agent from request
        ip_address = None
        user_agent = None
        if request:
            ip_address = request.client.host if request.client else None
            user_agent = request.headers.get("user-agent")

        return await self.log_upload_attempt(
            tenant_id=tenant_id,
            user_id=user_id,
            user_email=user_email,
            user_name=user_name,
            upload_type=upload_type,
            file_name=file_name,
            file_size=file_size,
            file_type=file_type,
            content_type=content_type,
            validation_status=UploadValidationStatus.REJECTED_TENANT.value,
            rejection_reason=reason,
            tenant_status=tenant_status,
            ip_address=ip_address,
            user_agent=user_agent,
            validation_details={"tenant_status": tenant_status, "blocking_reason": reason},
        )

    async def log_permission_denied_upload(
        self,
        tenant_id: UUID,
        user_id: UUID,
        user_email: str,
        user_name: str,
        upload_type: str,
        file_name: str,
        file_size: int,
        file_type: str,
        content_type: str,
        reason: str,
        request: Optional[Request] = None,
        batch_id: Optional[UUID] = None,
    ) -> ResumeUploadAttempt:
        """
        Log upload attempt blocked due to lack of permissions.

        Args:
            tenant_id: Tenant ID
            user_id: User ID
            user_email: User email
            user_name: User name
            upload_type: SINGLE or BULK
            file_name: File name
            file_size: File size in bytes
            file_type: File extension
            content_type: MIME type
            reason: Reason for permission denial
            request: FastAPI Request object
            batch_id: Batch ID (if bulk upload)

        Returns:
            Created ResumeUploadAttempt record
        """
        # Extract IP address and user agent from request
        ip_address = None
        user_agent = None
        if request:
            ip_address = request.client.host if request.client else None
            user_agent = request.headers.get("user-agent")

        return await self.log_upload_attempt(
            tenant_id=tenant_id,
            user_id=user_id,
            user_email=user_email,
            user_name=user_name,
            upload_type=upload_type,
            file_name=file_name,
            file_size=file_size,
            file_type=file_type,
            content_type=content_type,
            validation_status=UploadValidationStatus.REJECTED_PERMISSION.value,
            rejection_reason=reason,
            ip_address=ip_address,
            user_agent=user_agent,
            validation_details={"permission_denied": True, "reason": reason},
        )

    async def get_upload_attempts(
        self,
        tenant_id: UUID,
        user_id: Optional[UUID] = None,
        validation_status: Optional[str] = None,
        upload_type: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[ResumeUploadAttempt]:
        """
        Query upload attempts with filters.

        Args:
            tenant_id: Tenant ID
            user_id: Filter by user ID (optional)
            validation_status: Filter by status (ACCEPTED, REJECTED_*, etc.)
            upload_type: Filter by type (SINGLE or BULK)
            start_date: Filter by created_at >= start_date
            end_date: Filter by created_at <= end_date
            limit: Max records to return
            offset: Pagination offset

        Returns:
            List of ResumeUploadAttempt records
        """
        query = select(ResumeUploadAttempt).where(
            ResumeUploadAttempt.tenant_id == tenant_id
        )

        if user_id:
            query = query.where(ResumeUploadAttempt.user_id == user_id)

        if validation_status:
            query = query.where(ResumeUploadAttempt.validation_status == validation_status)

        if upload_type:
            query = query.where(ResumeUploadAttempt.upload_type == upload_type)

        if start_date:
            query = query.where(ResumeUploadAttempt.created_at >= start_date)

        if end_date:
            query = query.where(ResumeUploadAttempt.created_at <= end_date)

        query = query.order_by(ResumeUploadAttempt.created_at.desc())
        query = query.offset(offset).limit(limit)

        result = await self.db.execute(query)
        return list(result.scalars().all())

    async def get_upload_statistics(
        self,
        tenant_id: UUID,
        user_id: Optional[UUID] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
    ) -> Dict:
        """
        Get upload statistics for a tenant.

        Args:
            tenant_id: Tenant ID
            user_id: Filter by user ID (optional)
            start_date: Filter by created_at >= start_date
            end_date: Filter by created_at <= end_date

        Returns:
            Dictionary with upload statistics
        """
        query = select(
            ResumeUploadAttempt.validation_status,
            func.count(ResumeUploadAttempt.id).label("count"),
            func.sum(ResumeUploadAttempt.file_size).label("total_size"),
        ).where(ResumeUploadAttempt.tenant_id == tenant_id)

        if user_id:
            query = query.where(ResumeUploadAttempt.user_id == user_id)

        if start_date:
            query = query.where(ResumeUploadAttempt.created_at >= start_date)

        if end_date:
            query = query.where(ResumeUploadAttempt.created_at <= end_date)

        query = query.group_by(ResumeUploadAttempt.validation_status)

        result = await self.db.execute(query)
        rows = result.all()

        # Build statistics
        stats = {
            "total_attempts": 0,
            "accepted": 0,
            "rejected_size": 0,
            "rejected_format": 0,
            "rejected_tenant": 0,
            "rejected_permission": 0,
            "total_bytes_uploaded": 0,
            "total_bytes_rejected": 0,
        }

        for row in rows:
            status = row.validation_status
            count = row.count
            total_size = row.total_size or 0

            stats["total_attempts"] += count

            if status == UploadValidationStatus.ACCEPTED.value:
                stats["accepted"] += count
                stats["total_bytes_uploaded"] += total_size
            elif status == UploadValidationStatus.REJECTED_SIZE.value:
                stats["rejected_size"] += count
                stats["total_bytes_rejected"] += total_size
            elif status == UploadValidationStatus.REJECTED_FORMAT.value:
                stats["rejected_format"] += count
                stats["total_bytes_rejected"] += total_size
            elif status == UploadValidationStatus.REJECTED_TENANT.value:
                stats["rejected_tenant"] += count
                stats["total_bytes_rejected"] += total_size
            elif status == UploadValidationStatus.REJECTED_PERMISSION.value:
                stats["rejected_permission"] += count
                stats["total_bytes_rejected"] += total_size

        # Add derived stats
        stats["total_rejected"] = (
            stats["rejected_size"]
            + stats["rejected_format"]
            + stats["rejected_tenant"]
            + stats["rejected_permission"]
        )
        stats["acceptance_rate"] = (
            round((stats["accepted"] / stats["total_attempts"]) * 100, 2)
            if stats["total_attempts"] > 0
            else 0.0
        )

        return stats
