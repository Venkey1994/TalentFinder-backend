"""
User Service
"""
from typing import Optional, List, Dict, Set
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from fastapi import HTTPException

from app.models.user import User
from app.services.auth import AuthService
from app.schemas.user import UserCreate, UserUpdate
import logging

logger = logging.getLogger(__name__)

# ✅ GRANULAR PERMISSIONS: 4 default minimum permissions for any role
# View-only access to JD, Resumes, Dashboard, and Support
DEFAULT_MINIMUM_PERMISSIONS: Set[str] = {
    'can_view_jd',          # View JD only (granular, not composite)
    'can_view_resumes',     # View resumes only (granular, not composite)
    'can_view_dashboard',   # View dashboard
    'can_view_support',     # View support
}

# For recruiters, enforce the same 4 minimum permissions
RECRUITER_REQUIRED_PERMISSIONS: Set[str] = DEFAULT_MINIMUM_PERMISSIONS

# ✅ GRANULAR PERMISSIONS: Permission dependencies (auto-enable related permissions)
PERMISSION_DEPENDENCIES: Dict[str, List[str]] = {
    # Resume dependencies
    'can_upload_resumes': ['can_view_resumes'],           # Upload requires view
    'can_create_resumes': ['can_view_resumes'],           # Create requires view
    'can_update_resumes': ['can_view_resumes'],           # Update requires view
    'can_delete_resumes': ['can_view_resumes'],           # Delete requires view
    'can_access_internal_db': ['can_view_resumes'],       # Internal DB requires resume view

    # Assessment dependencies
    'can_create_assessments': ['can_view_assessments'],   # Create requires view
    'can_update_assessments': ['can_view_assessments'],   # Update requires view
    'can_delete_assessments': ['can_view_assessments'],   # Delete requires view

    # JD dependencies
    'can_create_jd': ['can_view_jd'],                     # Create requires view
    'can_update_jd': ['can_view_jd'],                     # Update requires view
    'can_delete_jd': ['can_view_jd'],                     # Delete requires view

    # User management dependencies
    'can_create_users': ['can_view_users'],               # Create requires view
    'can_update_users': ['can_view_users'],               # Update requires view
    'can_delete_users': ['can_view_users'],               # Delete requires view

    # Role management dependencies
    'can_create_roles': ['can_view_roles'],               # Create requires view
    'can_update_roles': ['can_view_roles'],               # Update requires view
    'can_delete_roles': ['can_view_roles'],               # Delete requires view

    # Settings dependencies
    'can_update_settings': ['can_view_settings'],         # Update requires view

    # Internal DB dependencies
    'can_create_internal_db': ['can_view_internal_db'],   # Create requires view
    'can_update_internal_db': ['can_view_internal_db'],   # Update requires view
    'can_delete_internal_db': ['can_view_internal_db'],   # Delete requires view

    # Billing dependencies
    'can_update_billing': ['can_view_billing'],           # Update requires view
}


def validate_recruiter_permissions(role: str, permissions: Dict[str, bool]) -> None:
    """
    ✅ PERMISSION FIX: Validate that recruiters have required permissions.
    Raises HTTPException if trying to remove required permissions from a recruiter.
    """
    if role != 'recruiter':
        return

    for perm in RECRUITER_REQUIRED_PERMISSIONS:
        if not permissions.get(perm, False):
            raise HTTPException(
                status_code=400,
                detail=f"Permission '{perm}' is required for recruiters and cannot be removed"
            )


def validate_permission_dependencies(permissions: Dict[str, bool]) -> Dict[str, bool]:
    """
    ✅ PERMISSION FIX: Auto-enable dependent permissions.
    If a permission is enabled, ensure all its dependencies are also enabled.
    """
    updated_permissions = permissions.copy()

    for perm, deps in PERMISSION_DEPENDENCIES.items():
        if updated_permissions.get(perm, False):
            # If permission is enabled, ensure dependencies are too
            for dep in deps:
                if not updated_permissions.get(dep, False):
                    updated_permissions[dep] = True
                    logger.info(f"[PERMISSION FIX] Auto-enabled {dep} because {perm} is enabled")

    return updated_permissions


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
            select(User).where(func.lower(User.email) == email.lower(), User.tenant_id == tenant_id)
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

        # Generate sequential human-readable display ID (US-01, US-02, ...)
        from sqlalchemy import func, text as sa_text
        count_result = await self.db.execute(
            sa_text("SELECT COUNT(*) FROM users WHERE tenant_id = :tid"),
            {"tid": str(tenant_id)}
        )
        user_count = count_result.scalar() or 0
        user_display_id = f"US-{user_count + 1:02d}"

        # ✅ PERMISSION FIX: Validate and auto-enable permissions for new user
        permissions = {
            'can_create_jd': data.can_create_jd,
            'can_manage_jd': data.can_manage_jd,
            'can_upload_resumes': data.can_upload_resumes,
            'can_view_resumes': data.can_view_resumes,
            'can_access_internal_db': data.can_access_internal_db,
            'can_create_assessments': data.can_create_assessments,
            'can_view_analytics': data.can_view_analytics,
            'can_manage_settings': data.can_manage_settings,
            'can_manage_users': data.can_manage_users,
        }

        # Validate recruiter requirements
        validate_recruiter_permissions(role_value, permissions)

        # Auto-enable dependencies
        validated_permissions = validate_permission_dependencies(permissions)

        user = User(
            tenant_id=tenant_id,
            user_display_id=user_display_id,
            email=data.email.lower(),
            password_hash=auth_service.hash_password(data.password),
            name=data.name,
            role=role_value,
            phone=data.phone,
            can_create_jd=validated_permissions['can_create_jd'],
            can_manage_jd=validated_permissions['can_manage_jd'],
            can_upload_resumes=validated_permissions['can_upload_resumes'],
            can_view_resumes=validated_permissions['can_view_resumes'],
            can_access_internal_db=validated_permissions['can_access_internal_db'],
            can_create_assessments=validated_permissions['can_create_assessments'],
            can_view_analytics=validated_permissions['can_view_analytics'],
            can_manage_settings=validated_permissions['can_manage_settings'],
            can_manage_users=validated_permissions['can_manage_users'],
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

        # ✅ PERMISSION FIX: Validate and auto-enable permissions
        # Get the final role (either from update or existing user)
        final_role = update_data.get('role', user.role)

        # Collect all permission fields being updated or existing
        permission_fields = {
            'can_create_jd', 'can_manage_jd', 'can_upload_resumes', 'can_view_resumes',
            'can_access_internal_db', 'can_create_assessments', 'can_view_analytics',
            'can_manage_settings', 'can_manage_users'
        }

        # Build current permission state
        current_permissions = {}
        for perm in permission_fields:
            if perm in update_data:
                current_permissions[perm] = update_data[perm]
            else:
                current_permissions[perm] = getattr(user, perm, False)

        # Validate recruiter requirements
        validate_recruiter_permissions(final_role, current_permissions)

        # Auto-enable dependencies
        updated_permissions = validate_permission_dependencies(current_permissions)

        # Merge back the validated permissions into update_data
        for perm, value in updated_permissions.items():
            if perm in permission_fields:
                update_data[perm] = value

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
