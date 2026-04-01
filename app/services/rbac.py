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
from app.utils.tz import tz_now

from app.models.rbac import (
    Permission, Role, RolePermission, UserRole,
    PermissionCodes
)
from app.schemas.rbac import (
    RoleCreate, RoleUpdate, RoleResponse, RoleListItem,
    PermissionResponse, UserRoleAssignment, UserRoleResponse,
)
from app.services.audit import log_audit
from app.models.audit import AuditAction


# Module-level cache for users table columns — queried once per process, never changes at runtime
_users_table_columns_cache: Optional[Set[str]] = None


class RBACService:
    """Service class for RBAC operations - all data stored in tenant database"""

    @staticmethod
    async def ensure_user_permissions_table(db: AsyncSession) -> None:
        """Create user_permissions lazily for older tenant schemas that missed the migration."""
        from sqlalchemy import text

        await db.execute(text("""
            CREATE TABLE IF NOT EXISTS user_permissions (
                user_id UUID NOT NULL,
                permission_id INTEGER NOT NULL,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
                PRIMARY KEY (user_id, permission_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (permission_id) REFERENCES permissions(id) ON DELETE CASCADE
            )
        """))
        await db.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_user_permissions_user_id
            ON user_permissions(user_id)
        """))
        await db.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_user_permissions_permission_id
            ON user_permissions(permission_id)
        """))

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
        include_counts: bool = True,
        current_user_id: UUID = None
    ) -> List[RoleListItem]:
        """
        Get roles for the tenant with optional user/permission counts.

        Returns:
        - All seeded roles (created_by IS NULL) - visible to everyone
        - Custom roles created by the current user (created_by = current_user_id) - owner-specific
        """
        from sqlalchemy import or_

        query = select(Role).options(
            selectinload(Role.role_permissions),
            selectinload(Role.user_roles)
        )

        # Filter: Show seeded roles (created_by IS NULL) + roles created by current user
        if current_user_id:
            query = query.where(
                or_(
                    Role.created_by.is_(None),  # Seeded roles - visible to all
                    Role.created_by == current_user_id  # Custom roles - visible to creator only
                )
            )
        else:
            # If no user provided, only show seeded roles
            query = query.where(Role.created_by.is_(None))

        query = query.order_by(Role.priority.desc(), Role.name)

        result = await db.execute(query)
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
                created_by=role.created_by,  # NULL = seeded, UUID = custom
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
        created_by_name: str = None,
        tenant_id: UUID = None,
        ip_address: str = None,
        user_agent: str = None,
        actor_role: str = None,
        session_start_time=None,
    ) -> dict:
        """Create a new role. Returns dict with role data since ORM object is detached after commit."""
        # Check if role code already exists
        existing = await RBACService.get_role_by_code(db, role_data.code)
        if existing:
            raise ValueError(f"Role with code '{role_data.code}' already exists")

        # Create role - set created_by to track owner (makes it owner-specific)
        role = Role(
            code=role_data.code,
            name=role_data.name,
            description=role_data.description,
            priority=role_data.priority,
            parent_role_id=role_data.parent_role_id,
            created_by=created_by,  # Set creator - this makes the role visible only to this owner
            is_system=False,
            is_default=False,
        )
        db.add(role)
        try:
            await db.flush()
        except Exception as flush_err:
            await db.rollback()
            err_str = str(flush_err).lower()
            if "unique" in err_str or "duplicate" in err_str:
                raise ValueError(f"Role with code '{role_data.code}' already exists")
            raise

        # Assign permissions
        if role_data.permission_ids:
            for perm_id in role_data.permission_ids:
                role_perm = RolePermission(
                    role_id=role.id,
                    permission_id=perm_id,
                    granted_by=created_by,
                )
                db.add(role_perm)

        # Store role info before commit (object becomes detached after commit)
        role_dict = {
            "id": role.id,
            "code": role.code,
            "name": role.name,
            "description": role.description,
            "is_system": role.is_system,
            "is_default": role.is_default,
            "priority": role.priority,
            "parent_role_id": role.parent_role_id,
            "created_at": role.created_at,
            "updated_at": role.updated_at,
        }

        try:
            await db.commit()
        except Exception as commit_err:
            await db.rollback()
            err_str = str(commit_err).lower()
            if "unique" in err_str or "duplicate" in err_str:
                raise ValueError(f"Role with code '{role_data.code}' already exists")
            if "foreign key" in err_str or "violates" in err_str:
                raise ValueError("One or more selected permissions are invalid")
            raise

        # Create audit log using existing audit system
        if tenant_id:
            from app.utils.tz import tz_now
            session_end = tz_now()
            total_duration = None
            if session_start_time:
                total_duration = int((session_end - session_start_time).total_seconds())

            # Fetch permission codes for audit trail (human-readable, not raw IDs)
            permission_codes = []
            if role_data.permission_ids:
                perm_result = await db.execute(
                    select(Permission.code).where(Permission.id.in_(role_data.permission_ids))
                )
                permission_codes = [row[0] for row in perm_result.fetchall()]

            from app.utils.entity_display_id import build_audit_entity_id as _build_eid
            _role_entity_id = await _build_eid(db, tenant_id, "role")

            await log_audit(
                db=db,
                tenant_id=tenant_id,
                user_id=created_by,
                action=AuditAction.ROLE_CREATE,
                entity_type="role",
                entity_id=_role_entity_id,  # e.g. ROLE-778
                details={
                    "role_id": role_dict["id"],
                    "role_name": role_dict["name"],
                    "role_code": role_dict["code"],
                    "description": role_dict["description"],
                    "permission_codes": permission_codes,
                    "permission_count": len(permission_codes),
                    "parent_role_id": role_dict["parent_role_id"],
                    "units_deducted": 0,  # RBAC operations are never billable
                },
                ip_address=ip_address,
                user_agent=user_agent,
                units_consumed=0,
                unit_type=None,
                auto_commit=True,
                actor_role=actor_role or "system",
                module_type="RBAC",
                session_start_time=session_start_time,
                session_end_time=session_end,
                total_session_duration=total_duration,
                error_origin="NONE",
                error_code=None,
                refund_flag="NO",
            )

        return role_dict

    @staticmethod
    async def update_role(
        db: AsyncSession,
        role_id: int,
        role_data: RoleUpdate,
        updated_by: UUID,
        updated_by_name: str = None,
        tenant_id: UUID = None,
        ip_address: str = None,
        user_agent: str = None,
        actor_role: str = None,
        session_start_time=None,
        subscription_check: Optional[dict] = None,
    ) -> Optional[dict]:
        """Update an existing role. Returns dict with role data since ORM object is detached after commit."""
        role = await RBACService.get_role_by_id(db, role_id)
        if not role:
            return None

        changes = {}

        # ✅ NEW: Validate mandatory permissions before updating
        if role_data.permission_ids is not None:
            from app.config.mandatory_permissions import validate_role_permissions
            # Get permission codes in a single batch query instead of N individual queries
            if role_data.permission_ids:
                perm_codes_result = await db.execute(
                    select(Permission.code).where(Permission.id.in_(role_data.permission_ids))
                )
                perm_codes = [row[0] for row in perm_codes_result.fetchall()]
            else:
                perm_codes = []

            is_valid, error = validate_role_permissions(role.code, perm_codes)
            if not is_valid:
                raise ValueError(error)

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
        new_permission_ids = []
        if role_data.permission_ids is not None:
            old_perm_ids = [rp.permission_id for rp in role.role_permissions]
            changes["permissions"] = {"from": old_perm_ids, "to": role_data.permission_ids}
            new_permission_ids = role_data.permission_ids

            # Remove existing permissions
            await db.execute(
                delete(RolePermission).where(RolePermission.role_id == role_id)
            )

            # Add new permissions — bulk INSERT instead of N individual db.add calls
            if role_data.permission_ids:
                from sqlalchemy import text as _text
                await db.execute(
                    _text("""
                        INSERT INTO role_permissions (role_id, permission_id, granted_by)
                        SELECT :role_id, unnest(CAST(:perm_ids AS int[])), :granted_by
                        ON CONFLICT DO NOTHING
                    """),
                    {"role_id": role_id, "perm_ids": list(role_data.permission_ids), "granted_by": str(updated_by)}
                )

        role.updated_at = tz_now()

        # ✅ NEW: Auto-sync permissions for all users with this role
        if role_data.permission_ids is not None:
            await RBACService._sync_permissions_for_role_users(db, role_id)

        # Store role info before commit (object becomes detached after commit)
        role_dict = {
            "id": role.id,
            "code": role.code,
            "name": role.name,
            "description": role.description,
            "is_system": role.is_system,
            "is_default": role.is_default,
            "priority": role.priority,
            "parent_role_id": role.parent_role_id,
            "created_at": role.created_at,
            "updated_at": role.updated_at,
            "permission_ids": new_permission_ids,
        }

        await db.commit()

        # TC2: Verify role-permission mapping was applied correctly after commit
        _mapping_verified = None
        _actual_perm_count = None
        _expected_perm_count = None
        if role_data.permission_ids is not None:
            try:
                _verify_result = await db.execute(
                    select(func.count(RolePermission.id)).where(RolePermission.role_id == role_id)
                )
                _actual_perm_count = _verify_result.scalar() or 0
                _expected_perm_count = len(role_data.permission_ids)
                _mapping_verified = _actual_perm_count == _expected_perm_count
                if _mapping_verified:
                    print(f"[RBAC] ✅ Role-permission mapping verified: {_actual_perm_count} permissions in DB (expected {_expected_perm_count})")
                else:
                    print(f"[RBAC] ⚠️ Role-permission mapping MISMATCH: {_actual_perm_count} in DB vs {_expected_perm_count} expected for role {role_id}")
            except Exception as _verify_e:
                print(f"[RBAC] ⚠️ Could not verify role-permission mapping: {_verify_e}")

        # Create audit log using existing audit system
        if tenant_id:
            from app.utils.tz import tz_now
            from app.utils.entity_display_id import build_audit_entity_id as _build_eid
            _update_end = tz_now()
            _update_duration = None
            if session_start_time:
                _update_duration = int((_update_end - session_start_time).total_seconds())
            _role_update_entity_id = await _build_eid(db, tenant_id, "role")

            # Classification: when permissions changed → ROLE_PERMISSION / UPDATE_PERMISSION.
            # Only "NONE" (success) is valid here — the only path that reaches this point
            # is the commit-succeeded path; failures are caught and audited in the router.
            _is_perm_update = "permissions" in changes
            _role_audit_entity_type = "ROLE_PERMISSION" if _is_perm_update else "role"
            _role_audit_details = {
                "role_id": role_dict["id"],
                "role_name": role_dict["name"],
                "role_code": role_dict["code"],
                "changes": changes,
                "units_deducted": 0,  # RBAC operations are never billable
            }
            if _is_perm_update:
                _role_audit_details["action_type"] = "UPDATE_PERMISSION"
                # TC2: role-permission mapping verification result
                _role_audit_details["role_permission_mapping"] = {
                    "verified": _mapping_verified,
                    "permissions_expected": _expected_perm_count,
                    "permissions_count_after": _actual_perm_count,
                }
            # TC3: subscription limits check result
            if subscription_check is not None:
                _role_audit_details["subscription_limits_check"] = subscription_check

            _role_audit_entry = await log_audit(
                db=db,
                tenant_id=tenant_id,
                user_id=updated_by,
                action=AuditAction.ROLE_UPDATE,
                entity_type=_role_audit_entity_type,
                entity_id=_role_update_entity_id,  # e.g. ROLE-779
                details=_role_audit_details,
                ip_address=ip_address,
                user_agent=user_agent,
                units_consumed=0,
                unit_type=None,
                auto_commit=True,
                actor_role=actor_role or "system",
                module_type="RBAC",
                session_start_time=session_start_time,
                session_end_time=_update_end,
                total_session_duration=_update_duration,
                error_origin="NONE",
                error_code=None,
                refund_flag="NO",
            )
            # Validate audit entry was actually persisted and session times were recorded
            if _role_audit_entry is not None:
                print(f"[AUDIT] ✅ Audit entry created in audit_logs: action=role_update, "
                      f"entity_type={_role_audit_entity_type}, id={_role_audit_entry.id}, "
                      f"session_start={session_start_time}, session_end={_update_end}, "
                      f"duration={_update_duration}s, units_consumed=0, error_origin=NONE, refund_flag=NO")
            else:
                print(f"[AUDIT] ⚠️ AUDIT ENTRY NOT CREATED — role_update INSERT failed silently for role {role_id}. "
                      f"Check [AUDIT-ERROR] logs for root cause.")

        # ✅ SYNC: Update users.role column for all users with this role
        # This ensures role tags are up-to-date in the UI
        await RBACService._sync_role_tags_for_role(db, role_id)

        return role_dict

    @staticmethod
    async def _sync_role_tags_for_role(
        db: AsyncSession,
        role_id: int
    ) -> int:
        """
        Update users.role column for all users assigned to this role.
        Returns count of users updated.
        """
        from sqlalchemy import text

        # Get the role to get its code
        role = await RBACService.get_role_by_id(db, role_id)
        if not role:
            return 0

        # Find all users with this role as their primary (first) active role
        result = await db.execute(
            select(UserRole.user_id)
            .where(and_(
                UserRole.role_id == role_id,
                UserRole.is_active == True
            ))
            .distinct()
        )
        user_ids = [row[0] for row in result.fetchall()]

        if not user_ids:
            return 0

        # Update users.role column for each user
        # Use their primary (first) role, which might be this role
        count = 0
        for user_id in user_ids:
            user_roles = await RBACService.get_user_roles(db, user_id)
            if user_roles and len(user_roles) > 0:
                primary_role_code = user_roles[0].role.code
                await db.execute(
                    text("UPDATE users SET role = :role WHERE id = :user_id"),
                    {"role": primary_role_code, "user_id": user_id}
                )
                count += 1

        await db.commit()
        print(f"[ROLE TAG SYNC] Updated role tags for {count} users with role: {role.code}")
        return count

    @staticmethod
    async def _sync_permissions_for_role_users(db: AsyncSession, role_id: int) -> int:
        """
        Rebuild user_permissions rows and sync boolean columns for ALL users with this role.
        Called automatically when role permissions are updated.

        Args:
            db: Database session
            role_id: ID of the role that was updated

        Returns:
            Count of users whose permissions were synced
        """
        # Get all users with this role
        result = await db.execute(
            select(UserRole.user_id)
            .where(and_(UserRole.role_id == role_id, UserRole.is_active == True))
            .distinct()
        )
        user_ids = [row[0] for row in result.fetchall()]

        if not user_ids:
            return 0

        print(f"[AUTO-SYNC] Syncing {len(user_ids)} users after role update...")

        # Get all active user_roles for each user (may have multiple roles)
        count = 0
        for user_id in user_ids:
            try:
                # Collect permission IDs across ALL roles assigned to this user
                all_user_roles_result = await db.execute(
                    select(UserRole.role_id)
                    .where(and_(UserRole.user_id == user_id, UserRole.is_active == True))
                )
                all_role_ids = [r[0] for r in all_user_roles_result.fetchall()]

                new_permission_ids: set = set()
                for rid in all_role_ids:
                    role_perms_result = await db.execute(
                        select(RolePermission.permission_id)
                        .where(RolePermission.role_id == rid)
                    )
                    for row in role_perms_result.fetchall():
                        new_permission_ids.add(row[0])

                    # Traverse parent role chain
                    role_obj = await RBACService.get_role_by_id(db, rid)
                    parent_id = role_obj.parent_role_id if role_obj else None
                    while parent_id:
                        parent = await RBACService.get_role_by_id(db, parent_id)
                        if not parent:
                            break
                        for rp in parent.role_permissions:
                            new_permission_ids.add(rp.permission_id)
                        parent_id = parent.parent_role_id

                # Rebuild user_permissions rows — single bulk INSERT instead of N individual queries
                await db.execute(
                    text("DELETE FROM user_permissions WHERE user_id = :user_id"),
                    {"user_id": user_id}
                )
                if new_permission_ids:
                    await db.execute(
                        text("""
                            INSERT INTO user_permissions (user_id, permission_id)
                            SELECT :user_id, unnest(CAST(:perm_ids AS int[]))
                            ON CONFLICT DO NOTHING
                        """),
                        {"user_id": user_id, "perm_ids": list(new_permission_ids)}
                    )
                await db.commit()

                # Now sync boolean columns from the freshly rebuilt user_permissions
                await RBACService.sync_user_permissions_to_columns(db, user_id)

                # Push WebSocket event so the user's browser refreshes permissions immediately
                from app.services.websocket_manager import ws_manager
                await ws_manager.broadcast_permissions_updated(str(user_id))

                count += 1
            except Exception as e:
                print(f"[AUTO-SYNC] Failed user {user_id}: {e}")

        print(f"[AUTO-SYNC] ✅ Completed: {count}/{len(user_ids)} users")
        return count

    @staticmethod
    async def delete_role(
        db: AsyncSession,
        role_id: int,
        deleted_by: UUID,
        deleted_by_name: str = None,
        tenant_id: UUID = None,
        ip_address: str = None,
        user_agent: str = None,
        actor_role: str = None,
        session_start_time=None,
    ) -> bool:
        """Delete a role (only non-system roles)"""
        role = await RBACService.get_role_by_id(db, role_id)
        if not role:
            return False

        if role.is_system:
            raise ValueError("Cannot delete system roles")

        # Store role info for audit log before deletion
        role_name = role.name
        role_code = role.code
        role_description = role.description
        permission_count = len(role.role_permissions)

        _delete_start = session_start_time or tz_now()

        await db.delete(role)
        await db.commit()

        # Create audit log using existing audit system
        if tenant_id:
            _delete_end = tz_now()
            _delete_duration = int((_delete_end - _delete_start).total_seconds())

            from app.utils.entity_display_id import build_audit_entity_id as _build_eid
            _role_delete_entity_id = await _build_eid(db, tenant_id, "role")

            await log_audit(
                db=db,
                tenant_id=tenant_id,
                user_id=deleted_by,
                action=AuditAction.ROLE_DELETE,
                entity_type="role",
                entity_id=_role_delete_entity_id,  # e.g. ROLE-780
                details={
                    "role_id": role_id,
                    "role_name": role_name,
                    "role_code": role_code,
                    "description": role_description,
                    "permission_count": permission_count,
                    "deleted_by_id": str(deleted_by),  # Use ID only — name resolved from user_id column (GDPR: no PII in details)
                    "units_deducted": 0,  # RBAC operations are never billable
                },
                ip_address=ip_address,
                user_agent=user_agent,
                units_consumed=0,
                unit_type=None,
                auto_commit=True,
                actor_role=actor_role or "system",
                module_type="RBAC",
                session_start_time=_delete_start,
                session_end_time=_delete_end,
                total_session_duration=_delete_duration,
                error_origin="NONE",
                error_code=None,
                refund_flag="NO",
            )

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
        expires_at: datetime = None,
        tenant_id: UUID = None,
        ip_address: str = None,
        user_agent: str = None,
        actor_role: str = None,
        session_start_time=None,
    ) -> List[UserRole]:
        """Assign roles to a user (replaces existing roles)"""
        # Get current roles for audit log
        current_roles = await RBACService.get_user_roles(db, user_id)
        old_role_ids = [ur.role_id for ur in current_roles]
        old_role_names = [ur.role.name for ur in current_roles if ur.role]

        # Deactivate existing role assignments
        existing_result = await db.execute(
            select(UserRole).where(UserRole.user_id == user_id)
        )
        for ur in existing_result.scalars().all():
            ur.is_active = False

        # Create new role assignments
        new_user_roles = []
        new_role_names = []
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
            new_role_names.append(role.name)

        await db.flush()

        # ✅ AUTO-SYNC: Clear and rebuild user_permissions from new role(s), then sync boolean columns
        from sqlalchemy import text

        # Step 1: Always clear existing user_permissions (even if no new roles assigned)
        await db.execute(
            text("DELETE FROM user_permissions WHERE user_id = :user_id"),
            {"user_id": user_id}
        )

        # Step 2: Rebuild user_permissions rows from the new role defaults
        if new_user_roles:
            # Gather all permission IDs from the newly assigned roles
            new_permission_ids = set()
            for user_role in new_user_roles:
                role = await RBACService.get_role_by_id(db, user_role.role_id)
                if role:
                    for rp in role.role_permissions:
                        new_permission_ids.add(rp.permission_id)
                    # Include inherited permissions from parent roles
                    parent_role_id = role.parent_role_id
                    while parent_role_id:
                        parent_result = await db.execute(
                            select(Role)
                            .where(Role.id == parent_role_id)
                            .options(selectinload(Role.role_permissions))
                        )
                        parent = parent_result.scalar_one_or_none()
                        if parent:
                            for rp in parent.role_permissions:
                                new_permission_ids.add(rp.permission_id)
                            parent_role_id = parent.parent_role_id
                        else:
                            break

            # Insert new user_permissions rows from role defaults
            for perm_id in new_permission_ids:
                await db.execute(
                    text("""
                        INSERT INTO user_permissions (user_id, permission_id)
                        VALUES (:user_id, :perm_id)
                        ON CONFLICT DO NOTHING
                    """),
                    {"user_id": user_id, "perm_id": perm_id}
                )
            print(f"[ROLE CHANGE] Rebuilt {len(new_permission_ids)} user_permissions rows for user {user_id}")

        # Commit role assignments + rebuilt user_permissions together atomically
        await db.commit()

        # Step 3: Sync boolean columns on users table (reads the just-committed user_permissions)
        await RBACService.sync_user_permissions_to_columns(db, user_id)

        # Create audit log using existing audit system
        if tenant_id:
            from app.utils.tz import tz_now
            from app.utils.entity_display_id import build_audit_entity_id as _build_eid
            _assign_end = tz_now()
            _assign_duration = None
            if session_start_time:
                _assign_duration = int((_assign_end - session_start_time).total_seconds())
            _assign_entity_id = await _build_eid(db, tenant_id, "user_role_assignment")

            await log_audit(
                db=db,
                tenant_id=tenant_id,
                user_id=assigned_by,
                action=AuditAction.USER_ROLE_CHANGE,
                entity_type="user_role_assignment",
                entity_id=_assign_entity_id,  # e.g. ASSIGN-330
                details={
                    "target_user_id": str(user_id),
                    "old_roles": old_role_names,
                    "new_roles": new_role_names,
                    "old_role_ids": old_role_ids,
                    "new_role_ids": role_ids,
                    "units_deducted": 0,  # RBAC operations are never billable
                },
                ip_address=ip_address,
                user_agent=user_agent,
                units_consumed=0,
                unit_type=None,
                auto_commit=True,
                actor_role=actor_role or "system",
                module_type="RBAC",
                session_start_time=session_start_time,
                session_end_time=_assign_end,
                total_session_duration=_assign_duration,
                error_origin="NONE",
                error_code=None,
                refund_flag="NO",
            )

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

        await RBACService.ensure_user_permissions_table(db)

        # Get user's roles
        user_roles = await RBACService.get_user_roles(db, user_id)

        # Update users.role column with primary role CODE (not name!)
        # IMPORTANT: Use role.code for consistency with UI lookup
        if user_roles and len(user_roles) > 0:
            primary_role_code = user_roles[0].role.code
            print(f"\n[SYNC PERMISSIONS] Updating role column to: {primary_role_code}")
            await db.execute(
                text("UPDATE users SET role = :role WHERE id = :user_id"),
                {"role": primary_role_code, "user_id": user_id}
            )
            await db.commit()

        # Get all effective permissions for the user
        # ✅ FIX: Check user_permissions table first (user-specific customizations)
        # If user has custom permissions, use those instead of role defaults
        user_perm_result = await db.execute(
            text("""
                SELECT p.code FROM user_permissions up
                JOIN permissions p ON up.permission_id = p.id
                WHERE up.user_id = :user_id
            """),
            {"user_id": user_id}
        )
        user_perm_rows = user_perm_result.fetchall()

        if user_perm_rows:
            # User has custom permissions - use ONLY those (not role defaults)
            permissions = set(row[0] for row in user_perm_rows)
            print(f"[SYNC PERMISSIONS] Using {len(permissions)} custom permissions from user_permissions table")
        else:
            # No custom permissions - fall back to role defaults
            permissions = await RBACService.get_user_permissions(db, user_id)
            print(f"[SYNC PERMISSIONS] Using {len(permissions)} default permissions from role")

        # ✅ ALWAYS add baseline permissions (cannot be disabled)
        from app.config.mandatory_permissions import get_mandatory_permissions, get_baseline_permissions
        baseline = get_baseline_permissions()
        permissions.update(baseline)
        print(f"[SYNC PERMISSIONS] Added {len(baseline)} baseline permissions (ALWAYS enabled)")

        # ✅ Add role-specific mandatory permissions
        if user_roles and len(user_roles) > 0:
            primary_role_code = user_roles[0].role.code
            mandatory = get_mandatory_permissions(primary_role_code)
            permissions.update(mandatory)  # Ensure mandatory perms included
            print(f"[SYNC PERMISSIONS] Added {len(mandatory)} total mandatory permissions for role: {primary_role_code}")

        print(f"[SYNC PERMISSIONS] Syncing {len(permissions)} permissions to boolean columns for user {user_id}")
        print(f"[SYNC PERMISSIONS] Permission codes: {sorted(permissions)}")

        # Map permission codes to GRANULAR boolean column names ONLY
        # DO NOT map to legacy columns (can_view_resumes, can_view_analytics, etc.)
        permission_mapping = {
            # Job Descriptions - Granular CRUD
            "jd:create": "can_create_jd",
            "jd:read": "can_view_jd",
            "jd:update": "can_update_jd",
            "jd:delete": "can_delete_jd",
            "jd:archive": "can_archive_jd",
            "jd:disable": "can_disable_jd",
            "jd:export": "can_export",
            "jd:duplicate": "can_manage_jd",
            "jd:invite": "can_manage_jd",
            "jd:add_applicants": "can_manage_jd",

            # Resumes - GRANULAR columns only (all resumes in system)
            "resumes:create": "can_create_resumes",
            "resumes:read": "can_view_resumes_granular",  # ✅ Granular, not legacy
            "resumes:update": "can_update_resumes",
            "resumes:delete": "can_delete_resumes",
            "resumes:export": "can_export",
            "resumes:download": "can_export",
            "resumes:score": "can_run_scoring",
            "resumes:bulk_upload": "can_upload_resumes",

            # My Resumes - User's own uploaded resumes (personal)
            "my_resumes:read": "can_view_resumes",  # View own resumes (legacy column)
            "my_resumes:upload": "can_upload_resumes",  # Upload own resumes
            "my_resumes:delete": "can_delete_resumes",  # Delete own resumes
            "my_resumes:archive": "can_bulk_operations",  # Archive own resumes
            "my_resumes:create": "can_create_resumes",
            "my_resumes:update": "can_update_resumes",
            "my_resumes:apply_assessment": "can_bulk_operations",
            "my_resumes:apply_job": "can_view_resumes",
            "my_resumes:assessment": "can_view_resumes",
            "my_resumes:ai_match": "can_view_resumes",
            "my_resumes:share": "can_view_resumes",

            # Internal Database - Granular CRUD
            "internal_db:create": "can_create_internal_db",
            "internal_db:read": "can_view_internal_db",
            "internal_db:update": "can_update_internal_db",
            "internal_db:delete": "can_delete_internal_db",
            "internal_db:export": "can_export",
            "internal_db:archive": "can_bulk_operations",
            "internal_db:upload": "can_create_internal_db",
            "internal_db:apply_assessment": "can_bulk_operations",
            "internal_db:apply_job": "can_view_internal_db",
            "internal_db:assessment": "can_view_internal_db",
            "internal_db:ai_match": "can_view_internal_db",
            "internal_db:share": "can_view_internal_db",

            # Assessments - Granular CRUD
            "assessments:create": "can_create_assessments",
            "assessments:read": "can_view_assessments",
            "assessments:update": "can_update_assessments",
            "assessments:delete": "can_delete_assessments",
            "assessments:download_pdf": "can_download_assessment_pdf",
            "assessments:archive": "can_bulk_operations",
            "assessments:export": "can_export",
            "assessments:invite": "can_create_assessments",
            "assessments:share": "can_create_assessments",
            "assessments:review": "can_view_assessments",
            "assessments:download_report": "can_export",
            "assessments:batch_download": "can_export",
            "assessments:add_question": "can_update_assessments",
            "assessments:edit_question": "can_update_assessments",
            "assessments:delete_question": "can_delete_assessments",
            "hr_question_bank:read": "can_view_hr_question_bank",
            "hr_question_bank:create": "can_create_hr_question_bank",
            "hr_question_bank:update": "can_update_hr_question_bank",
            "hr_question_bank:delete": "can_delete_hr_question_bank",

            # Analytics - GRANULAR column only
            "analytics:read": "can_view_analytics_granular",  # ✅ Granular, not legacy
            "analytics:export": "can_export_analytics",
            "analytics:custom_reports": "can_view_analytics_granular",

            # Settings - Granular CRUD
            "settings:read": "can_view_settings",
            "settings:update": "can_update_settings",
            "settings:delete": "can_delete_settings",
            "settings:general": "can_view_general_settings",
            "settings:api_management": "can_view_api_management",
            "settings:branding": "can_view_branding",
            "settings:permissions_roles": "can_view_permissions_roles",
            "settings:integrations": "can_manage_settings",

            # General Settings
            "general_settings:read": "can_view_general_settings",
            "general_settings:update": "can_manage_settings",

            # API Management
            "api_management:read": "can_view_api_management",
            "api_management:update": "can_manage_api_management",

            # API Access
            "api:access": "can_api_access",

            # Branding
            "branding:read": "can_view_branding",
            "branding:update": "can_manage_branding",

            # Security Settings
            "security_settings:read": "can_view_security_settings",
            "security_settings:update": "can_manage_security_settings",

            # Permissions & Roles
            "permissions_roles:read": "can_view_permissions_roles",
            "permissions_roles:update": "can_manage_permissions_roles",

            # Users - Granular CRUD
            "users:create": "can_create_users",
            "users:read": "can_view_users",
            "users:update": "can_update_users",
            "users:delete": "can_delete_users",

            # Roles - Granular CRUD
            "roles:create": "can_create_roles",
            "roles:read": "can_view_roles",
            "roles:update": "can_update_roles",
            "roles:delete": "can_delete_roles",

            # Billing - GRANULAR column only
            "billing:read": "can_view_billing_granular",  # ✅ Granular, not legacy
            "billing:update": "can_update_billing",
            "billing:manage": "can_manage_billing",
            "billing:upgrade": "can_upgrade_plan",

            # Billing History
            "billing_history:view": "can_view_billing_history",
            "billing_history:read": "can_view_billing_history",

            # Refund History
            "refund_history:view": "can_view_refund_history",
            "refund_history:read": "can_view_refund_history",

            # Dispute History
            "dispute_history:view": "can_view_dispute_history",
            "dispute_history:read": "can_view_dispute_history",

            # Invoices - GRANULAR column only
            "invoices:create": "can_create_invoices",
            "invoices:read": "can_view_invoices_granular",  # ✅ Granular, not legacy
            "invoices:update": "can_update_invoices",
            "invoices:delete": "can_delete_invoices",

            # Payment Methods
            "payment_methods:read": "can_view_payment_methods",
            "payment_methods:create": "can_add_payment_method",
            "payment_methods:update": "can_edit_payment_method",
            "payment_methods:delete": "can_delete_payment_method",

            # Current Plan
            "current_plan:read": "can_view_current_plan",
            "current_plan:upgrade": "can_upgrade_plan",

            # Usage - GRANULAR column only
            "usage:read": "can_view_usage_granular",  # ✅ Granular, not legacy
            "usage:manage": "can_manage_usage",
            "usage:export": "can_export_usage",
            "usage:upgrade": "can_upgrade_plan",

            # AI Features - Action-specific columns
            "scoring:read": "can_view_scoring",
            "scoring:score": "can_run_scoring",
            "scoring:export": "can_export",
            "scoring:download": "can_export",
            "scoring:delete": "can_view_scoring",
            "scoring:invite": "can_view_scoring",
            "ai_interviews:run": "can_run_ai_interviews",
            "ai_interview:read": "can_view_ai_interviews",
            "ai_interview:create": "can_create_ai_interviews",
            "ai_interview:update": "can_update_ai_interviews",
            "ai_interview:share": "can_share_ai_interviews",
            "ai_interview:invite": "can_invite_ai_interviews",
            "ai_interview:publish": "can_publish_ai_interviews",
            "ai_interview:archive": "can_archive_ai_interviews",
            "ai_interview:delete": "can_delete_ai_interviews",
            "ai_match:read": "can_view_ai_match",
            "ai_match:run": "can_run_ai_match",
            "ai_match:score": "can_run_ai_match",
            "ai_match:export": "can_export",
            "ai_match:apply": "can_run_ai_match",
            "ai_match:delete": "can_view_ai_match",
            "ai_talent_match:export": "can_export",
            "ai_talent_match:apply": "can_run_ai_match",
            "ai_talent_match:delete": "can_view_ai_match",
            "ai_talent_match:create": "can_run_ai_match",

            # Resume Scoring
            "resume_scoring:export": "can_export",
            "resume_scoring:download": "can_export",
            "resume_scoring:delete": "can_view_scoring",
            "resume_scoring:create": "can_run_scoring",

            # Resumes - parse
            "resumes:parse": "can_upload_resumes",

            # Teams
            "teams:view": "can_view_teams",
            "teams:read": "can_view_teams",
            "teams:create": "can_create_teams",
            "teams:update": "can_update_teams",
            "teams:delete": "can_delete_teams",
            "teams:view_reports": "can_view_team_usage",
            "teams:export": "can_export",

            # Team Usage
            "team_usage:read": "can_view_team_usage",

            # Support
            "support:read": "can_view_support",
        }

        # Get existing columns in users table — cached after first call (schema never changes at runtime)
        global _users_table_columns_cache
        if _users_table_columns_cache is None:
            try:
                schema_result = await db.execute(text("SELECT current_schema()"))
                current_schema = schema_result.scalar() or "public"
                col_result = await db.execute(
                    text("""
                        SELECT column_name FROM information_schema.columns
                        WHERE table_schema = :schema AND table_name = 'users'
                    """),
                    {"schema": current_schema}
                )
                _users_table_columns_cache = {row[0] for row in col_result.fetchall()}
                print(f"[SYNC] ✅ Cached {len(_users_table_columns_cache)} users table columns")
            except Exception as col_err:
                print(f"[SYNC] ⚠️  Could not fetch table columns: {col_err}, using all columns")
                _users_table_columns_cache = set(permission_mapping.values())  # fallback: try all
        existing_db_columns = _users_table_columns_cache

        # Build SET clause to update all boolean columns — only for columns that exist
        # Use a set for columns_to_set_true to avoid duplicates when multiple codes map to
        # the same column (e.g. resumes:create AND my_resumes:upload both → can_upload_resumes)
        columns_to_set_true = set()

        for permission_code, column_name in permission_mapping.items():
            if column_name not in existing_db_columns:
                print(f"[SYNC] Skipping column '{column_name}' — does not exist in users table")
                continue
            if permission_code in permissions:
                columns_to_set_true.add(column_name)

        # Handle columns that can be enabled by multiple permission codes.
        # The mapping dict uses only one code per column (no duplicate keys), so we
        # supplement it here for columns where the RBAC code in the permissions table
        # may differ from the code stored in permission_mapping.
        multi_code_checks = [
            # can_upload_resumes: enabled by resumes:create OR resumes:upload (RBAC codes
            # used in the UI) in addition to the legacy my_resumes:upload code.
            ({"resumes:create", "resumes:upload", "my_resumes:upload", "resumes:bulk_upload"}, "can_upload_resumes"),
            # can_view_resumes: enabled by resumes:read (granular) in addition to my_resumes:read
            ({"resumes:read", "my_resumes:read"}, "can_view_resumes"),
            # can_delete_resumes: enabled by resumes:delete OR my_resumes:delete
            ({"resumes:delete", "my_resumes:delete"}, "can_delete_resumes"),
            # can_update_resumes: enabled by resumes:update OR my_resumes:update
            ({"resumes:update", "my_resumes:update"}, "can_update_resumes"),
            # can_create_resumes: enabled by resumes:create OR my_resumes:create OR my_resumes:upload OR resumes:bulk_upload
            ({"resumes:create", "my_resumes:create", "my_resumes:upload", "resumes:bulk_upload"}, "can_create_resumes"),
        ]
        for codes, column_name in multi_code_checks:
            if column_name in existing_db_columns and any(code in permissions for code in codes):
                columns_to_set_true.add(column_name)

        # Only reset columns that are in the mapping AND were not set true by any code above
        all_mapped_columns = {col for col in permission_mapping.values() if col in existing_db_columns}
        columns_to_set_false = list(all_mapped_columns - columns_to_set_true)

        print(f"[SYNC] Setting {len(columns_to_set_true)} columns to TRUE")
        print(f"[SYNC] Setting {len(columns_to_set_false)} columns to FALSE")

        # Build and execute UPDATE query
        set_clauses = []
        set_clauses.extend([f"{col} = true" for col in columns_to_set_true])
        set_clauses.extend([f"{col} = false" for col in columns_to_set_false])

        if set_clauses:
            # Build permissions JSONB to keep it in sync with boolean columns
            permissions_json = {}
            all_perm_columns = all_mapped_columns | {col for _, col in multi_code_checks}
            for col in all_perm_columns:
                permissions_json[col] = col in columns_to_set_true

            import json
            update_sql = f"""
                UPDATE users
                SET {', '.join(set_clauses)},
                    permissions = permissions || CAST(:perm_json AS jsonb)
                WHERE id = :user_id
            """
            await db.execute(text(update_sql), {
                "user_id": user_id,
                "perm_json": json.dumps(permissions_json),
            })
            await db.commit()
            print(f"[SYNC] ✅ Successfully synced permissions to boolean columns + JSONB")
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
            if user_role.expires_at and user_role.expires_at < tz_now():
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

        # Also check individual user permission overrides from user_permissions table.
        # These take precedence over role defaults (explicitly granted permissions).
        try:
            from sqlalchemy import text as sa_text
            user_perm_result = await db.execute(
                sa_text("""
                    SELECT p.code FROM user_permissions up
                    JOIN permissions p ON up.permission_id = p.id
                    WHERE up.user_id = :user_id
                """),
                {"user_id": user_id}
            )
            for row in user_perm_result.fetchall():
                permissions.add(row[0])
        except Exception:
            pass  # user_permissions table may not exist in this schema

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
    # Audit Log Operations (uses existing audit_logs table)
    # ============================================

    # RBAC-related actions to filter from general audit logs
    RBAC_ACTIONS = [
        "role_create",
        "role_update",
        "role_delete",
        "user_role_change",
        "permission_update",
    ]

    @staticmethod
    async def get_audit_logs(
        db: AsyncSession,
        tenant_id: UUID,
        page: int = 1,
        page_size: int = 50,
        entity_type: str = None,
        entity_id: str = None,
        action: str = None
    ) -> tuple[List[dict], int]:
        """Get RBAC-related audit logs from the existing audit_logs table"""
        from sqlalchemy import text

        # Build WHERE conditions - filter for RBAC actions only
        rbac_actions_str = "', '".join(RBACService.RBAC_ACTIONS)
        conditions = [f"action IN ('{rbac_actions_str}')"]
        params = {"tenant_id": str(tenant_id)}

        # Add tenant filter
        conditions.append("(tenant_id = CAST(:tenant_id AS uuid) OR tenant_id IS NULL)")

        if entity_type:
            conditions.append("entity_type = :entity_type")
            params["entity_type"] = entity_type
        if entity_id:
            conditions.append("CAST(entity_id AS text) = :entity_id")
            params["entity_id"] = str(entity_id)
        if action:
            conditions.append("action = :action")
            params["action"] = action

        where_clause = " AND ".join(conditions)

        # Count total
        count_sql = f"SELECT COUNT(*) FROM audit_logs WHERE {where_clause}"
        count_result = await db.execute(text(count_sql), params)
        total = count_result.scalar() or 0

        # Get paginated results
        offset = (page - 1) * page_size
        params["limit"] = page_size
        params["offset"] = offset

        query_sql = f"""
            SELECT id, tenant_id, user_id, action, entity_type, entity_id,
                   details, ip_address, user_agent, created_at
            FROM audit_logs
            WHERE {where_clause}
            ORDER BY created_at DESC
            LIMIT :limit OFFSET :offset
        """

        result = await db.execute(text(query_sql), params)
        rows = result.fetchall()

        # Fetch user names for the logs
        user_ids = [row.user_id for row in rows if row.user_id]
        users_dict = {}

        if user_ids:
            user_ids_str = [str(uid) for uid in user_ids]
            users_result = await db.execute(
                text("SELECT id, full_name, email FROM users WHERE id = ANY(:user_ids)"),
                {"user_ids": user_ids_str}
            )
            for user_row in users_result.fetchall():
                users_dict[str(user_row.id)] = {"name": user_row.full_name, "email": user_row.email}

        # Build response
        logs = []
        for row in rows:
            user = users_dict.get(str(row.user_id)) if row.user_id else None

            # Extract entity_name from details if available
            details = row.details or {}
            entity_name = details.get("role_name") or details.get("target_user_id") or None

            logs.append({
                "id": row.id if isinstance(row.id, int) else str(row.id),
                "action": row.action,
                "entity_type": row.entity_type,
                "entity_id": str(row.entity_id) if row.entity_id else None,
                "entity_name": entity_name,
                "changes": details.get("changes") or details,
                "performed_by": str(row.user_id) if row.user_id else None,
                "performed_by_name": user.get("name") if user else "System",
                "performed_at": row.created_at.isoformat() if row.created_at else None,
                "ip_address": row.ip_address,
            })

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
