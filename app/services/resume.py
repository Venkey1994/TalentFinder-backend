"""
Resume Service
"""
from datetime import datetime
from typing import Optional, List
from uuid import UUID, uuid4
import os
import aiofiles
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete, func, or_
from sqlalchemy.orm import selectinload

from app.config import settings
from app.models.resume import Resume, Folder, ResumeUploadBatch, ResumeUploadItem


class ResumeService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_resume_by_id(self, resume_id: UUID, tenant_id: UUID) -> Optional[Resume]:
        result = await self.db.execute(
            select(Resume).where(Resume.id == resume_id, Resume.tenant_id == tenant_id)
        )
        return result.scalar_one_or_none()

    async def list_resumes(
        self,
        tenant_id: UUID,
        user_id: Optional[UUID] = None,
        source: str = "my-resumes",
        folder_id: Optional[UUID] = None,
        search: Optional[str] = None,
        skills: Optional[List[str]] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[List[Resume], int]:
        query = select(Resume).where(Resume.tenant_id == tenant_id)

        if source == "my-resumes" and user_id:
            query = query.where(Resume.uploaded_by == user_id)

        if folder_id:
            query = query.where(Resume.folder_id == folder_id)

        if search:
            search_filter = f"%{search}%"
            query = query.where(
                or_(
                    Resume.candidate_name.ilike(search_filter),
                    Resume.candidate_email.ilike(search_filter),
                    Resume.file_name.ilike(search_filter),
                )
            )

        if skills:
            # Search in skills JSON array
            for skill in skills:
                query = query.where(Resume.skills.contains([skill]))

        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar()

        # Paginate
        query = query.order_by(Resume.created_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        resumes = result.scalars().all()

        return list(resumes), total

    async def upload_resume(
        self,
        tenant_id: UUID,
        user_id: UUID,
        file_name: str,
        file_content: bytes,
        folder_id: Optional[UUID] = None,
    ) -> Resume:
        # Generate unique file path
        file_ext = os.path.splitext(file_name)[1]
        unique_name = f"{uuid4()}{file_ext}"
        file_path = os.path.join(settings.UPLOAD_DIR, str(tenant_id), unique_name)

        # Ensure directory exists
        os.makedirs(os.path.dirname(file_path), exist_ok=True)

        # Save file
        async with aiofiles.open(file_path, "wb") as f:
            await f.write(file_content)

        # Create resume record
        resume = Resume(
            tenant_id=tenant_id,
            uploaded_by=user_id,
            folder_id=folder_id,
            file_name=file_name,
            file_path=file_path,
            file_size=len(file_content),
            file_type=file_ext.lstrip("."),
            status="processing",
        )
        self.db.add(resume)
        await self.db.commit()
        await self.db.refresh(resume)

        # TODO: Trigger async processing for text extraction and embedding

        return resume

    async def create_upload_batch(
        self, tenant_id: UUID, user_id: UUID, file_count: int
    ) -> ResumeUploadBatch:
        batch = ResumeUploadBatch(
            tenant_id=tenant_id,
            uploaded_by=user_id,
            total_files=file_count,
        )
        self.db.add(batch)
        await self.db.commit()
        await self.db.refresh(batch)
        return batch

    async def get_batch_status(
        self, batch_id: UUID, tenant_id: UUID
    ) -> Optional[ResumeUploadBatch]:
        result = await self.db.execute(
            select(ResumeUploadBatch)
            .options(selectinload(ResumeUploadBatch.items))
            .where(
                ResumeUploadBatch.id == batch_id,
                ResumeUploadBatch.tenant_id == tenant_id,
            )
        )
        return result.scalar_one_or_none()

    async def check_duplicate(
        self, tenant_id: UUID, file_hash: str
    ) -> Optional[Resume]:
        result = await self.db.execute(
            select(Resume).where(
                Resume.tenant_id == tenant_id,
                Resume.file_hash == file_hash,
            )
        )
        return result.scalar_one_or_none()

    async def resolve_duplicate(
        self, batch_item_id: UUID, action: str
    ) -> Optional[Resume]:
        result = await self.db.execute(
            select(ResumeUploadItem).where(ResumeUploadItem.id == batch_item_id)
        )
        item = result.scalar_one_or_none()
        if not item:
            return None

        if action == "discard":
            item.status = "discarded"
            await self.db.commit()
            return None
        elif action == "overwrite":
            # Replace existing resume
            item.status = "completed"
            await self.db.commit()
            return item.resume
        elif action == "version":
            # Create new version
            item.status = "completed"
            await self.db.commit()
            return item.resume

        return None

    async def move_resume(
        self, resume_id: UUID, tenant_id: UUID, folder_id: Optional[UUID]
    ) -> Optional[Resume]:
        resume = await self.get_resume_by_id(resume_id, tenant_id)
        if not resume:
            return None

        resume.folder_id = folder_id
        await self.db.commit()
        await self.db.refresh(resume)
        return resume

    async def get_resume_versions(
        self, resume_id: UUID, tenant_id: UUID
    ) -> List[Resume]:
        resume = await self.get_resume_by_id(resume_id, tenant_id)
        if not resume:
            return []

        # Find all versions by candidate email
        result = await self.db.execute(
            select(Resume)
            .where(
                Resume.tenant_id == tenant_id,
                Resume.candidate_email == resume.candidate_email,
            )
            .order_by(Resume.version.desc())
        )
        return list(result.scalars().all())

    async def delete_resume(self, resume_id: UUID, tenant_id: UUID) -> bool:
        resume = await self.get_resume_by_id(resume_id, tenant_id)
        if not resume:
            return False

        # Delete file
        if resume.file_path and os.path.exists(resume.file_path):
            os.remove(resume.file_path)

        await self.db.delete(resume)
        await self.db.commit()
        return True
