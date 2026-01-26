"""
User Service
"""
from typing import Optional, List
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.models.user import User
from app.services.auth import AuthService
from app.schemas.user import UserCreate, UserUpdate


class UserService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_user_by_id(self, user_id: UUID, tenant_id: UUID) -> Optional[User]:
        result = await self.db.execute(
            select(User).where(User.id == user_id, User.tenant_id == tenant_id)
        )
        return result.scalar_one_or_none()

    async def get_user_by_email(self, email: str, tenant_id: UUID) -> Optional[User]:
        result = await self.db.execute(
            select(User).where(User.email == email, User.tenant_id == tenant_id)
        )
        return result.scalar_one_or_none()

    async def list_users(
        self,
        tenant_id: UUID,
        role: Optional[str] = None,
        search: Optional[str] = None,
        is_active: Optional[bool] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> List[User]:
        query = select(User).where(User.tenant_id == tenant_id)

        if role:
            query = query.where(User.role == role)

        if is_active is not None:
            query = query.where(User.is_active == is_active)

        if search:
            search_filter = f"%{search}%"
            query = query.where(
                (User.full_name.ilike(search_filter)) | (User.email.ilike(search_filter))
            )

        # Paginate
        query = query.order_by(User.created_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await self.db.execute(query)
        users = result.scalars().all()

        return list(users)

    async def create_user(self, tenant_id: UUID, data: UserCreate) -> User:
        auth_service = AuthService(self.db)

        # Convert enum to string value for PostgreSQL enum column
        role_value = data.role.value if hasattr(data.role, 'value') else str(data.role)

        user = User(
            tenant_id=tenant_id,
            email=data.email,
            password_hash=auth_service.hash_password(data.password),
            name=data.name,
            role=role_value,
            phone=data.phone,
            can_create_jd=data.can_create_jd,
            can_manage_jd=data.can_manage_jd,
            can_upload_resumes=data.can_upload_resumes,
            can_view_resumes=data.can_view_resumes,
            can_access_internal_db=data.can_access_internal_db,
            can_create_assessments=data.can_create_assessments,
            can_view_analytics=data.can_view_analytics,
            can_manage_settings=data.can_manage_settings,
            can_manage_users=data.can_manage_users,
        )
        self.db.add(user)
        await self.db.commit()
        await self.db.refresh(user)
        return user

    async def update_user(
        self, user_id: UUID, tenant_id: UUID, data: UserUpdate
    ) -> Optional[User]:
        user = await self.get_user_by_id(user_id, tenant_id)
        if not user:
            return None

        update_data = data.model_dump(exclude_unset=True)

        if "password" in update_data:
            auth_service = AuthService(self.db)
            update_data["password_hash"] = auth_service.hash_password(
                update_data.pop("password")
            )

        # Convert role enum to string value for PostgreSQL
        if "role" in update_data and update_data["role"] is not None:
            role_val = update_data["role"]
            update_data["role"] = role_val.value if hasattr(role_val, 'value') else str(role_val)

        for key, value in update_data.items():
            if hasattr(user, key):
                setattr(user, key, value)

        await self.db.commit()
        await self.db.refresh(user)
        return user

    async def delete_user(self, user_id: UUID, tenant_id: UUID) -> bool:
        user = await self.get_user_by_id(user_id, tenant_id)
        if not user:
            return False

        # Soft delete
        user.is_active = False
        await self.db.commit()
        return True

    async def activate_user(self, user_id: UUID, tenant_id: UUID) -> bool:
        user = await self.get_user_by_id(user_id, tenant_id)
        if not user:
            return False

        user.is_active = True
        await self.db.commit()
        return True
