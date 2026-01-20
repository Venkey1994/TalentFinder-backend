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

# Maximum folder nesting depth (root → level1 → level2 → level3)
MAX_FOLDER_DEPTH = 3


class FolderService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_folder_by_id(
        self, folder_id: UUID, tenant_id: UUID, user_id: Optional[UUID] = None
    ) -> Optional[Folder]:
        """Get folder by ID with optional user isolation"""
        query = select(Folder).where(
            Folder.id == folder_id,
            Folder.tenant_id == tenant_id
        )
        if user_id:
            query = query.where(Folder.created_by == user_id)

        result = await self.db.execute(query)
        return result.scalar_one_or_none()

    async def list_folders(
        self, tenant_id: UUID, user_id: UUID
    ) -> List[dict]:
        result = await self.db.execute(
            select(Folder)
            .where(Folder.tenant_id == tenant_id, Folder.created_by == user_id)
            .order_by(Folder.name)
        )
        folders = result.scalars().all()

        # Convert to dicts to avoid lazy loading issues
        folder_dicts = []
        for f in folders:
            folder_dicts.append({
                "id": f.id,
                "name": f.name,
                "parent_id": f.parent_id,
                "resume_count": f.resume_count or 0,
                "children": [],
                "created_at": f.created_at,
            })

        # Build tree structure by assigning children
        folder_map = {f["id"]: f for f in folder_dicts}
        root_folders = []
        for f in folder_dicts:
            if f["parent_id"] and f["parent_id"] in folder_map:
                folder_map[f["parent_id"]]["children"].append(f)
            else:
                root_folders.append(f)

        return root_folders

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

    async def _get_folder_depth(
        self, folder_id: UUID, tenant_id: UUID
    ) -> int:
        """
        Calculate the depth of a folder in the hierarchy.
        Root level = 0, first level subfolder = 1, etc.
        """
        depth = 0
        current_id = folder_id

        while current_id:
            folder = await self.get_folder_by_id(current_id, tenant_id)
            if not folder or not folder.parent_id:
                break
            current_id = folder.parent_id
            depth += 1

        return depth

    async def create_folder(
        self,
        tenant_id: UUID,
        user_id: UUID,
        name: str,
        parent_id: Optional[UUID] = None,
    ) -> dict:
        from datetime import datetime
        import uuid as uuid_module

        # Validate folder depth if creating a subfolder
        if parent_id:
            parent_depth = await self._get_folder_depth(parent_id, tenant_id)
            # Parent at depth (MAX_FOLDER_DEPTH - 2) means child would be at max depth
            if parent_depth >= MAX_FOLDER_DEPTH - 1:
                raise ValueError(
                    f"Maximum folder depth reached ({MAX_FOLDER_DEPTH} levels). "
                    "Cannot create more nested subfolders."
                )

        # Generate ID in Python to avoid refresh issues
        folder_id = uuid_module.uuid4()
        now = datetime.utcnow()
        folder = Folder(
            id=folder_id,
            tenant_id=tenant_id,
            created_by=user_id,
            name=name,
            parent_id=parent_id,
            resume_count=0,
            created_at=now,
            updated_at=now,
        )
        self.db.add(folder)
        await self.db.commit()
        # Return as dict to avoid lazy loading issues with relationships
        return {
            "id": folder_id,
            "name": name,
            "parent_id": parent_id,
            "resume_count": 0,
            "children": [],
            "created_at": now,
        }

    async def update_folder(
        self, folder_id: UUID, tenant_id: UUID, user_id: UUID, name: str
    ) -> Optional[dict]:
        """Update folder - user can only update their own folders"""
        folder = await self.get_folder_by_id(folder_id, tenant_id, user_id)
        if not folder:
            return None

        folder.name = name
        await self.db.commit()
        # Return as dict to avoid lazy loading issues
        return {
            "id": folder.id,
            "name": name,
            "parent_id": folder.parent_id,
            "resume_count": folder.resume_count or 0,
            "children": [],
            "created_at": folder.created_at,
        }

    async def delete_folder(
        self,
        folder_id: UUID,
        tenant_id: UUID,
        user_id: UUID,
        move_resumes_to: Optional[UUID] = None,
    ) -> bool:
        """Delete folder - user can only delete their own folders"""
        folder = await self.get_folder_by_id(folder_id, tenant_id, user_id)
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

    async def get_folder_by_id(
        self, folder_id: UUID, tenant_id: UUID, user_id: Optional[UUID] = None
    ) -> Optional[Folder]:
        """Get folder by ID with optional user isolation"""
        query = select(Folder).where(
            Folder.id == folder_id,
            Folder.tenant_id == tenant_id
        )
        if user_id:
            query = query.where(Folder.created_by == user_id)

        result = await self.db.execute(query)
        return result.scalar_one_or_none()

    async def list_folders(
        self, tenant_id: UUID, user_id: UUID
    ) -> List[dict]:
        result = await self.db.execute(
            select(Folder)
            .where(Folder.tenant_id == tenant_id, Folder.created_by == user_id)
            .order_by(Folder.name)
        )
        folders = result.scalars().all()

        # Convert to dicts to avoid lazy loading issues
        folder_dicts = []
        for f in folders:
            folder_dicts.append({
                "id": f.id,
                "name": f.name,
                "parent_id": f.parent_id,
                "resume_count": f.resume_count or 0,
                "children": [],
                "created_at": f.created_at,
            })

        # Build tree structure by assigning children
        folder_map = {f["id"]: f for f in folder_dicts}
        root_folders = []
        for f in folder_dicts:
            if f["parent_id"] and f["parent_id"] in folder_map:
                folder_map[f["parent_id"]]["children"].append(f)
            else:
                root_folders.append(f)

        return root_folders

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
    ) -> dict:
        from datetime import datetime
        import uuid as uuid_module

        # Generate ID in Python to avoid refresh issues
        folder_id = uuid_module.uuid4()
        now = datetime.utcnow()
        folder = Folder(
            id=folder_id,
            tenant_id=tenant_id,
            created_by=user_id,
            name=name,
            parent_id=parent_id,
            resume_count=0,
            created_at=now,
            updated_at=now,
        )
        self.db.add(folder)
        await self.db.commit()
        # Return as dict to avoid lazy loading issues with relationships
        return {
            "id": folder_id,
            "name": name,
            "parent_id": parent_id,
            "resume_count": 0,
            "children": [],
            "created_at": now,
        }

    async def update_folder(
        self, folder_id: UUID, tenant_id: UUID, user_id: UUID, name: str
    ) -> Optional[dict]:
        """Update folder - user can only update their own folders"""
        folder = await self.get_folder_by_id(folder_id, tenant_id, user_id)
        if not folder:
            return None

        folder.name = name
        await self.db.commit()
        # Return as dict to avoid lazy loading issues
        return {
            "id": folder.id,
            "name": name,
            "parent_id": folder.parent_id,
            "resume_count": folder.resume_count or 0,
            "children": [],
            "created_at": folder.created_at,
        }

    async def delete_folder(
        self,
        folder_id: UUID,
        tenant_id: UUID,
        user_id: UUID,
        move_resumes_to: Optional[UUID] = None,
    ) -> bool:
        """Delete folder - user can only delete their own folders"""
        folder = await self.get_folder_by_id(folder_id, tenant_id, user_id)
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
