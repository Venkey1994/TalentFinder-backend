"""
Folder Service
"""
from datetime import datetime
from typing import Optional, List
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete, func
from sqlalchemy.orm import selectinload

from app.models.resume import Folder, Resume


class FolderService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_folder_by_id(self, folder_id: UUID, tenant_id: UUID) -> Optional[Folder]:
        result = await self.db.execute(
            select(Folder).where(Folder.id == folder_id, Folder.tenant_id == tenant_id)
        )
        return result.scalar_one_or_none()

    async def list_folders(
        self, tenant_id: UUID, user_id: UUID
    ) -> List[Folder]:
        result = await self.db.execute(
            select(Folder)
            .where(Folder.tenant_id == tenant_id, Folder.created_by == user_id)
            .order_by(Folder.name)
        )
        folders = result.scalars().all()
        return list(folders)

    async def get_folder_tree(
        self, tenant_id: UUID, user_id: UUID
    ) -> List[dict]:
        """Get hierarchical folder structure"""
        folders = await self.list_folders(tenant_id, user_id)

        # Build tree
        folder_map = {f.id: {"folder": f, "children": []} for f in folders}
        root_folders = []

        for folder in folders:
            if folder.parent_id and folder.parent_id in folder_map:
                folder_map[folder.parent_id]["children"].append(folder_map[folder.id])
            else:
                root_folders.append(folder_map[folder.id])

        return root_folders

    async def create_folder(
        self,
        tenant_id: UUID,
        user_id: UUID,
        name: str,
        parent_id: Optional[UUID] = None,
    ) -> Folder:
        folder = Folder(
            tenant_id=tenant_id,
            created_by=user_id,
            name=name,
            parent_id=parent_id,
        )
        self.db.add(folder)
        await self.db.commit()
        await self.db.refresh(folder)
        return folder

    async def update_folder(
        self, folder_id: UUID, tenant_id: UUID, name: str
    ) -> Optional[Folder]:
        folder = await self.get_folder_by_id(folder_id, tenant_id)
        if not folder:
            return None

        folder.name = name
        await self.db.commit()
        await self.db.refresh(folder)
        return folder

    async def delete_folder(
        self,
        folder_id: UUID,
        tenant_id: UUID,
        move_resumes_to: Optional[UUID] = None,
    ) -> bool:
        folder = await self.get_folder_by_id(folder_id, tenant_id)
        if not folder:
            return False

        # Move resumes if target folder specified
        if move_resumes_to:
            await self.db.execute(
                update(Resume)
                .where(Resume.folder_id == folder_id)
                .values(folder_id=move_resumes_to)
            )
        else:
            # Remove folder reference from resumes
            await self.db.execute(
                update(Resume)
                .where(Resume.folder_id == folder_id)
                .values(folder_id=None)
            )

        # Move child folders to parent
        await self.db.execute(
            update(Folder)
            .where(Folder.parent_id == folder_id)
            .values(parent_id=folder.parent_id)
        )

        await self.db.delete(folder)
        await self.db.commit()
        return True

    async def get_resume_count(self, folder_id: UUID, tenant_id: UUID) -> int:
        result = await self.db.execute(
            select(func.count())
            .select_from(Resume)
            .where(Resume.folder_id == folder_id, Resume.tenant_id == tenant_id)
        )
        return result.scalar() or 0
