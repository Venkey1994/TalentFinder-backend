"""
Folder Service
"""
from datetime import datetime
from app.utils.tz import tz_now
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

    async def _get_descendant_folder_ids(
        self, folder_id: UUID, tenant_id: UUID
    ) -> List[UUID]:
        """
        Recursively collect all descendant folder IDs (children, grandchildren, etc.).
        Bounded by MAX_FOLDER_DEPTH to prevent infinite loops.
        """
        all_ids = []
        current_level = [folder_id]

        for _ in range(MAX_FOLDER_DEPTH):
            if not current_level:
                break
            # Get all children of current level folders
            result = await self.db.execute(
                select(Folder.id).where(
                    Folder.parent_id.in_(current_level),
                    Folder.tenant_id == tenant_id,
                )
            )
            child_ids = [row[0] for row in result.all()]
            all_ids.extend(child_ids)
            current_level = child_ids

        return all_ids

    async def get_folder_deletion_info(
        self, folder_id: UUID, tenant_id: UUID, user_id: UUID
    ) -> Optional[dict]:
        """
        Get detailed info needed for folder deletion confirmation dialog.
        Returns subfolder count, subfolder details (name + resume_count),
        total resume count across folder + all descendants, and direct resume count.
        """
        folder = await self.get_folder_by_id(folder_id, tenant_id, user_id)
        if not folder:
            return None

        # Get direct resume count (active resumes only)
        direct_result = await self.db.execute(
            select(func.count())
            .select_from(Resume)
            .where(
                Resume.folder_id == folder_id,
                Resume.tenant_id == tenant_id,
                Resume.is_active == True,
            )
        )
        direct_resume_count = direct_result.scalar() or 0

        # Get descendant folder IDs
        descendant_ids = await self._get_descendant_folder_ids(folder_id, tenant_id)

        # Get subfolder details (direct children only for display)
        subfolder_details = []
        if descendant_ids:
            # Get direct children with their names
            children_result = await self.db.execute(
                select(Folder).where(
                    Folder.parent_id == folder_id,
                    Folder.tenant_id == tenant_id,
                )
            )
            children = children_result.scalars().all()

            for child in children:
                # Count active resumes in this child folder
                child_count_result = await self.db.execute(
                    select(func.count())
                    .select_from(Resume)
                    .where(
                        Resume.folder_id == child.id,
                        Resume.tenant_id == tenant_id,
                        Resume.is_active == True,
                    )
                )
                child_resume_count = child_count_result.scalar() or 0
                subfolder_details.append({
                    "id": str(child.id),
                    "name": child.name,
                    "resume_count": child_resume_count,
                })

        # Count resumes in all descendant folders
        subfolder_resume_count = 0
        if descendant_ids:
            desc_result = await self.db.execute(
                select(func.count())
                .select_from(Resume)
                .where(
                    Resume.folder_id.in_(descendant_ids),
                    Resume.tenant_id == tenant_id,
                    Resume.is_active == True,
                )
            )
            subfolder_resume_count = desc_result.scalar() or 0

        total_resume_count = direct_resume_count + subfolder_resume_count

        return {
            "folder_id": str(folder_id),
            "folder_name": folder.name,
            "parent_id": str(folder.parent_id) if folder.parent_id else None,
            "direct_resume_count": direct_resume_count,
            "subfolder_count": len(descendant_ids),
            "subfolder_details": subfolder_details,
            "subfolder_resume_count": subfolder_resume_count,
            "total_resume_count": total_resume_count,
        }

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
        now = tz_now()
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
        delete_subfolders: bool = False,
        delete_resumes: bool = False,
    ) -> dict:
        """
        Delete folder with enhanced subfolder handling.

        - delete_subfolders=True + move_resumes_to: Move ALL resumes (from folder + descendants)
          to target, then delete all descendant folders + parent.
        - delete_subfolders=True + delete_resumes=True: Soft-delete all resumes, delete all folders.
        - Legacy (no delete_subfolders): Move direct resumes, promote children to parent.

        Returns dict with { deleted_folders, moved_resumes, deleted_resumes }.
        """
        folder = await self.get_folder_by_id(folder_id, tenant_id, user_id)
        if not folder:
            return None

        result = {"deleted_folders": 0, "moved_resumes": 0, "deleted_resumes": 0}

        if delete_subfolders:
            # Get all descendant folder IDs
            descendant_ids = await self._get_descendant_folder_ids(folder_id, tenant_id)
            all_folder_ids = [folder_id] + descendant_ids

            if delete_resumes:
                # Soft-delete all resumes in folder + descendants
                for fid in all_folder_ids:
                    count_result = await self.db.execute(
                        select(func.count())
                        .select_from(Resume)
                        .where(
                            Resume.folder_id == fid,
                            Resume.tenant_id == tenant_id,
                            Resume.is_active == True,
                        )
                    )
                    count = count_result.scalar() or 0
                    result["deleted_resumes"] += count

                    await self.db.execute(
                        update(Resume)
                        .where(
                            Resume.folder_id == fid,
                            Resume.tenant_id == tenant_id,
                            Resume.is_active == True,
                        )
                        .values(is_active=False, folder_id=None)
                    )

            elif move_resumes_to:
                # Move all resumes from folder + descendants to target
                for fid in all_folder_ids:
                    count_result = await self.db.execute(
                        select(func.count())
                        .select_from(Resume)
                        .where(
                            Resume.folder_id == fid,
                            Resume.tenant_id == tenant_id,
                            Resume.is_active == True,
                        )
                    )
                    count = count_result.scalar() or 0
                    result["moved_resumes"] += count

                    await self.db.execute(
                        update(Resume)
                        .where(Resume.folder_id == fid)
                        .values(folder_id=move_resumes_to)
                    )

                # Update resume_count on target folder
                if result["moved_resumes"] > 0:
                    target_folder = await self.get_folder_by_id(move_resumes_to, tenant_id)
                    if target_folder:
                        new_count = (target_folder.resume_count or 0) + result["moved_resumes"]
                        await self.db.execute(
                            update(Folder)
                            .where(Folder.id == move_resumes_to)
                            .values(resume_count=new_count)
                        )

            else:
                # No target and not deleting — remove folder reference from resumes
                for fid in all_folder_ids:
                    await self.db.execute(
                        update(Resume)
                        .where(Resume.folder_id == fid)
                        .values(folder_id=None)
                    )

            # Delete all descendant folders (children first to avoid FK issues)
            for fid in reversed(descendant_ids):
                desc_folder = await self.get_folder_by_id(fid, tenant_id)
                if desc_folder:
                    await self.db.delete(desc_folder)
                    result["deleted_folders"] += 1

            # Delete the parent folder itself
            await self.db.delete(folder)
            result["deleted_folders"] += 1

        else:
            # Legacy behavior: move direct resumes, promote children
            if move_resumes_to:
                count_result = await self.db.execute(
                    select(func.count())
                    .select_from(Resume)
                    .where(Resume.folder_id == folder_id)
                )
                result["moved_resumes"] = count_result.scalar() or 0

                await self.db.execute(
                    update(Resume)
                    .where(Resume.folder_id == folder_id)
                    .values(folder_id=move_resumes_to)
                )

                # Update resume_count on target folder
                if result["moved_resumes"] > 0:
                    target_folder = await self.get_folder_by_id(move_resumes_to, tenant_id)
                    if target_folder:
                        new_count = (target_folder.resume_count or 0) + result["moved_resumes"]
                        await self.db.execute(
                            update(Folder)
                            .where(Folder.id == move_resumes_to)
                            .values(resume_count=new_count)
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
            result["deleted_folders"] = 1

        await self.db.commit()
        return result

    async def get_resume_count(self, folder_id: UUID, tenant_id: UUID) -> int:
        result = await self.db.execute(
            select(func.count())
            .select_from(Resume)
            .where(Resume.folder_id == folder_id, Resume.tenant_id == tenant_id)
        )
        return result.scalar() or 0
