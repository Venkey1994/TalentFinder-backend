"""
RBAC Service - Business logic for Role-Based Access Control
Uses tenant database for all operations
"""
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, delete, and_
from sqlalchemy.orm import selectinload
from typing import List, Optional, Set
from uuid import UUID
from datetime import datetime

from app.models.rbac import (
    Permission, Role, RolePermission, UserRole, RBACAuditLog,
    PermissionCodes
)
from app.schemas.rbac import (
    RoleCreate, RoleUpdate, RoleResponse, RoleListItem,
    PermissionResponse, UserRoleAssignment, UserRoleResponse,
    AuditLogEntry
)


class RBACService:
    """Service class for RBAC operations - all data stored in tenant database"""

    # ============================================
    # Permission Operations
    # ============================================

    @staticmethod
    async def get_all_permissions(db: AsyncSession) -> List[Permission]:
        """Get all available permissions"""
        result = await db.execute(
            select(Permission).order_by(Permission.module, Permission.action)
        )
        return result.scalars().all()

    @staticmethod
    async def get_permissions_by_module(db: AsyncSession, module: str) -> List[Permission]:
        """Get permissions for a specific module"""
        result = await db.execute(
            select(Permission)
            .where(Permission.module == module)
            .order_by(Permission.action)
        )
        return result.scalars().all()

    # ============================================
    # Role Operations
    # ============================================

    @staticmethod
    async def get_roles(
        db: AsyncSession,
        include_counts: bool = True
    ) -> List[RoleListItem]:
        """Get all roles for the tenant with optional user/permission counts"""
        result = await db.execute(
            select(Role)
            .options(selectinload(Role.role_permissions), selectinload(Role.user_roles))
            .order_by(Role.priority.desc(), Role.name)
        )
        roles = result.scalars().all()

        role_items = []
        for role in roles:
            parent_name = None
            if role.parent_role_id:
                parent_result = await db.execute(
                    select(Role.name).where(Role.id == role.parent_role_id)
                )
                parent_name = parent_result.scalar_one_or_none()

            role_items.append(RoleListItem(
                id=role.id,
                code=role.code,
                name=role.name,
                description=role.description,
                is_system=role.is_system,
                is_default=role.is_default,
                priority=role.priority,
                parent_role_id=role.parent_role_id,
                parent_role_name=parent_name,
                permission_count=len(role.role_permissions) if include_counts else 0,
                user_count=len([ur for ur in role.user_roles if ur.is_active]) if include_counts else 0,
            ))

        return role_items

    @staticmethod
    async def get_role_by_id(
        db: AsyncSession,
        role_id: int
    ) -> Optional[Role]:
        """Get a role by ID with permissions loaded"""
        result = await db.execute(
            select(Role)
            .where(Role.id == role_id)
            .options(
                selectinload(Role.role_permissions).selectinload(RolePermission.permission),
                selectinload(Role.user_roles)
            )
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def get_role_by_code(
        db: AsyncSession,
        code: str
    ) -> Optional[Role]:
        """Get a role by code"""
        result = await db.execute(
            select(Role).where(Role.code == code)
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def create_role(
        db: AsyncSession,
        role_data: RoleCreate,
        created_by: UUID,
        created_by_name: str = None
    ) -> Role:
        """Create a new role"""
        # Check if role code already exists
        existing = await RBACService.get_role_by_code(db, role_data.code)
        if existing:
            raise ValueError(f"Role with code '{role_data.code}' already exists")

        # Create role
        role = Role(
            code=role_data.code,
            name=role_data.name,
            description=role_data.description,
            priority=role_data.priority,
            parent_role_id=role_data.parent_role_id,
            is_system=False,
            is_default=False,
        )
        db.add(role)
        await db.flush()

        # Assign permissions
        if role_data.permission_ids:
            for perm_id in role_data.permission_ids:
                role_perm = RolePermission(
                    role_id=role.id,
                    permission_id=perm_id,
                    granted_by=created_by,
                )
                db.add(role_perm)

        # Create audit log
        audit = RBACAuditLog(
            action="role_created",
            entity_type="role",
            entity_id=str(role.id),
            entity_name=role.name,
            changes={"name": role.name, "code": role.code, "permissions": role_data.permission_ids},
            performed_by=created_by,
            performed_by_name=created_by_name,
        )
        db.add(audit)

        await db.commit()
        await db.refresh(role)
        return role

    @staticmethod
    async def update_role(
        db: AsyncSession,
        role_id: int,
        role_data: RoleUpdate,
        updated_by: UUID,
        updated_by_name: str = None
    ) -> Optional[Role]:
        """Update an existing role"""
        role = await RBACService.get_role_by_id(db, role_id)
        if not role:
            return None

        changes = {}

        # Update basic fields
        if role_data.name is not None:
            changes["name"] = {"from": role.name, "to": role_data.name}
            role.name = role_data.name
        if role_data.description is not None:
            changes["description"] = {"from": role.description, "to": role_data.description}
            role.description = role_data.description
        if role_data.priority is not None:
            changes["priority"] = {"from": role.priority, "to": role_data.priority}
            role.priority = role_data.priority
        if role_data.parent_role_id is not None:
            changes["parent_role_id"] = {"from": role.parent_role_id, "to": role_data.parent_role_id}
            role.parent_role_id = role_data.parent_role_id

        # Update permissions if provided
        if role_data.permission_ids is not None:
            old_perm_ids = [rp.permission_id for rp in role.role_permissions]
            changes["permissions"] = {"from": old_perm_ids, "to": role_data.permission_ids}

            # Remove existing permissions
            await db.execute(
                delete(RolePermission).where(RolePermission.role_id == role_id)
            )

            # Add new permissions
            for perm_id in role_data.permission_ids:
                role_perm = RolePermission(
                    role_id=role_id,
                    permission_id=perm_id,
                    granted_by=updated_by,
                )
                db.add(role_perm)

        role.updated_at = datetime.utcnow()

        # Create audit log
        audit = RBACAuditLog(
            action="role_updated",
            entity_type="role",
            entity_id=str(role.id),
            entity_name=role.name,
            changes=changes,
            performed_by=updated_by,
            performed_by_name=updated_by_name,
        )
        db.add(audit)

        await db.commit()
        await db.refresh(role)
        return role

    @staticmethod
    async def delete_role(
        db: AsyncSession,
        role_id: int,
        deleted_by: UUID,
        deleted_by_name: str = None
    ) -> bool:
        """Delete a role (only non-system roles)"""
        role = await RBACService.get_role_by_id(db, role_id)
        if not role:
            return False

        if role.is_system:
            raise ValueError("Cannot delete system roles")

        # Create audit log before deletion
        audit = RBACAuditLog(
            action="role_deleted",
            entity_type="role",
            entity_id=str(role.id),
            entity_name=role.name,
            changes={"deleted": True},
            performed_by=deleted_by,
            performed_by_name=deleted_by_name,
        )
        db.add(audit)

        await db.delete(role)
        await db.commit()
        return True

    # ============================================
    # User Role Operations
    # ============================================

    @staticmethod
    async def get_user_roles(
        db: AsyncSession,
        user_id: UUID
    ) -> List[UserRole]:
        """Get all roles assigned to a user"""
        result = await db.execute(
            select(UserRole)
            .where(and_(
                UserRole.user_id == user_id,
                UserRole.is_active == True
            ))
            .options(selectinload(UserRole.role).selectinload(Role.role_permissions).selectinload(RolePermission.permission))
        )
        return result.scalars().all()

    @staticmethod
    async def assign_roles_to_user(
        db: AsyncSession,
        user_id: UUID,
        role_ids: List[int],
        assigned_by: UUID,
        assigned_by_name: str = None,
        expires_at: datetime = None
    ) -> List[UserRole]:
        """Assign roles to a user (replaces existing roles)"""
        # Get current roles for audit log
        current_roles = await RBACService.get_user_roles(db, user_id)
        old_role_ids = [ur.role_id for ur in current_roles]

        # Deactivate existing role assignments
        existing_result = await db.execute(
            select(UserRole).where(UserRole.user_id == user_id)
        )
        for ur in existing_result.scalars().all():
            ur.is_active = False

        # Create new role assignments
        new_user_roles = []
        for role_id in role_ids:
            # Verify role exists
            role = await RBACService.get_role_by_id(db, role_id)
            if not role:
                continue

            user_role = UserRole(
                user_id=user_id,
                role_id=role_id,
                assigned_by=assigned_by,
                expires_at=expires_at,
                is_active=True,
            )
            db.add(user_role)
            new_user_roles.append(user_role)

        # Create audit log
        audit = RBACAuditLog(
            action="user_roles_updated",
            entity_type="user_role",
            entity_id=str(user_id),
            changes={"from": old_role_ids, "to": role_ids},
            performed_by=assigned_by,
            performed_by_name=assigned_by_name,
        )
        db.add(audit)

        await db.commit()
        return new_user_roles

    @staticmethod
    async def sync_user_permissions_to_columns(
        db: AsyncSession,
        user_id: UUID
    ) -> None:
        """
        Sync user's role-based permissions to boolean columns in users table.
        This ensures legacy permission checks work with RBAC system.
        Called automatically after role assignment.
        """
        from sqlalchemy import text

        # Get user's roles
        user_roles = await RBACService.get_user_roles(db, user_id)

        # Update users.role column with primary role name
        if user_roles and len(user_roles) > 0:
            primary_role_name = user_roles[0].role.name
            print(f"\n[SYNC PERMISSIONS] Updating role column to: {primary_role_name}")
            await db.execute(
                text("UPDATE users SET role = :role WHERE id = :user_id"),
                {"role": primary_role_name.lower(), "user_id": user_id}
            )
            await db.commit()

        # Get all effective permissions for the user
        permissions = await RBACService.get_user_permissions(db, user_id)

        print(f"[SYNC PERMISSIONS] Syncing {len(permissions)} permissions to boolean columns for user {user_id}")
        print(f"[SYNC PERMISSIONS] Permission codes: {sorted(permissions)}")

        # Map permission codes to boolean column names
        permission_mapping = {
            # Job Descriptions
            "jd:create": "can_create_jd",
            "jd:read": "can_view_jd",
            "jd:update": "can_update_jd",
            "jd:delete": "can_delete_jd",
            # Resumes
            "resumes:create": "can_create_resumes",
            "resumes:read": "can_view_resumes_granular",
            "resumes:update": "can_update_resumes",
            "resumes:delete": "can_delete_resumes",
            # Internal Database
            "internal_db:create": "can_create_internal_db",
            "internal_db:read": "can_view_internal_db",
            "internal_db:update": "can_update_internal_db",
            "internal_db:delete": "can_delete_internal_db",
            # Assessments
            "assessments:create": "can_create_assessments",
            "assessments:read": "can_view_assessments",
            "assessments:update": "can_update_assessments",
            "assessments:delete": "can_delete_assessments",
            # Analytics
            "analytics:read": "can_view_analytics_granular",
            "analytics:export": "can_export_analytics",
            # Settings
            "settings:read": "can_view_settings",
            "settings:update": "can_update_settings",
            "settings:delete": "can_delete_settings",
            # Users
            "users:create": "can_create_users",
            "users:read": "can_view_users",
            "users:update": "can_update_users",
            "users:delete": "can_delete_users",
            # Roles
            "roles:create": "can_create_roles",
            "roles:read": "can_view_roles",
            "roles:update": "can_update_roles",
            "roles:delete": "can_delete_roles",
            # Billing
            "billing:read": "can_view_billing_granular",
            "billing:update": "can_update_billing",
            "billing:manage": "can_manage_billing",
            # Invoices
            "invoices:create": "can_create_invoices",
            "invoices:read": "can_view_invoices_granular",
            "invoices:update": "can_update_invoices",
            "invoices:delete": "can_delete_invoices",
            # Usage
            "usage:read": "can_view_usage_granular",
            "usage:manage": "can_manage_usage",
        }

        # Build SET clause to update all boolean columns
        columns_to_set_true = []
        columns_to_set_false = []

        # Get all possible columns
        all_columns = set(permission_mapping.values())

        for permission_code, column_name in permission_mapping.items():
            if permission_code in permissions:
                columns_to_set_true.append(column_name)
            elif column_name in all_columns:
                columns_to_set_false.append(column_name)

        print(f"[SYNC] Setting {len(columns_to_set_true)} columns to TRUE")
        print(f"[SYNC] Setting {len(columns_to_set_false)} columns to FALSE")

        # Build and execute UPDATE query
        set_clauses = []
        set_clauses.extend([f"{col} = true" for col in columns_to_set_true])
        set_clauses.extend([f"{col} = false" for col in columns_to_set_false])

        if set_clauses:
            update_sql = f"""
                UPDATE users
                SET {', '.join(set_clauses)}
                WHERE id = :user_id
            """
            await db.execute(text(update_sql), {"user_id": user_id})
            await db.commit()
            print(f"[SYNC] ✅ Successfully synced permissions to boolean columns")
        else:
            print(f"[SYNC] ⚠️  No columns to update")

    @staticmethod
    async def get_user_permissions(
        db: AsyncSession,
        user_id: UUID
    ) -> Set[str]:
        """
        Get all effective permissions for a user.
        Combines permissions from all assigned roles including inherited permissions.
        """
        permissions = set()

        user_roles = await RBACService.get_user_roles(db, user_id)

        for user_role in user_roles:
            # Check expiration
            if user_role.expires_at and user_role.expires_at < datetime.utcnow():
                continue

            # Get permissions from role
            role = user_role.role
            if role:
                # Direct permissions
                for rp in role.role_permissions:
                    permissions.add(rp.permission.code)

                # Inherited permissions (recursive through parent roles)
                parent_role_id = role.parent_role_id
                while parent_role_id:
                    parent_result = await db.execute(
                        select(Role)
                        .where(Role.id == parent_role_id)
                        .options(selectinload(Role.role_permissions).selectinload(RolePermission.permission))
                    )
                    parent = parent_result.scalar_one_or_none()
                    if parent:
                        for rp in parent.role_permissions:
                            permissions.add(rp.permission.code)
                        parent_role_id = parent.parent_role_id
                    else:
                        break

        return permissions

    @staticmethod
    async def check_user_permission(
        db: AsyncSession,
        user_id: UUID,
        permission_code: str
    ) -> bool:
        """Check if a user has a specific permission"""
        permissions = await RBACService.get_user_permissions(db, user_id)
        return permission_code in permissions

    # ============================================
    # Audit Log Operations
    # ============================================

    @staticmethod
    async def get_audit_logs(
        db: AsyncSession,
        page: int = 1,
        page_size: int = 50,
        entity_type: str = None,
        entity_id: str = None,
        action: str = None
    ) -> tuple[List[RBACAuditLog], int]:
        """Get audit logs with optional filtering"""
        query = select(RBACAuditLog)

        if entity_type:
            query = query.where(RBACAuditLog.entity_type == entity_type)
        if entity_id:
            query = query.where(RBACAuditLog.entity_id == entity_id)
        if action:
            query = query.where(RBACAuditLog.action == action)

        # Get total count
        count_result = await db.execute(
            select(func.count()).select_from(query.subquery())
        )
        total = count_result.scalar()

        # Get paginated results
        query = query.order_by(RBACAuditLog.performed_at.desc())
        query = query.offset((page - 1) * page_size).limit(page_size)

        result = await db.execute(query)
        logs = result.scalars().all()

        return logs, total

    # ============================================
    # Legacy Permission Mapping
    # ============================================

    @staticmethod
    def map_legacy_permission_to_rbac(legacy_permission: str) -> str:
        """Map legacy boolean permission field to RBAC permission code"""
        mapping = {
            "can_create_jd": PermissionCodes.JD_CREATE,
            "can_manage_jd": PermissionCodes.JD_UPDATE,
            "can_upload_resumes": PermissionCodes.RESUMES_CREATE,
            "can_view_resumes": PermissionCodes.RESUMES_READ,
            "can_access_internal_db": PermissionCodes.INTERNAL_DB_READ,
            "can_create_assessments": PermissionCodes.ASSESSMENTS_CREATE,
            "can_view_analytics": PermissionCodes.ANALYTICS_READ,
            "can_manage_settings": PermissionCodes.SETTINGS_UPDATE,
            "can_manage_users": PermissionCodes.USERS_UPDATE,
        }
        return mapping.get(legacy_permission)
