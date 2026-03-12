"""
Tenant User Service
Service for managing users in tenant-isolated databases
Uses raw SQL to handle varying schemas across different tenant databases
"""
from typing import Optional, List, Dict, Any
from uuid import UUID, uuid4
from datetime import datetime
from app.utils.tz import tz_now
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
import json
import bcrypt

from app.schemas.user import UserCreate, UserUpdate


class TenantUserService:
    """
    Service for managing users in tenant databases.
    Uses raw SQL because tenant databases have varying schemas.
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    def _hash_password(self, password: str) -> str:
        """Hash password using bcrypt"""
        salt = bcrypt.gensalt()
        return bcrypt.hashpw(password.encode('utf-8'), salt).decode('utf-8')

    # RBAC permission code to legacy boolean field mapping
    RBAC_TO_LEGACY_MAP = {
        # Job Descriptions
        "jd:create": "can_create_jd",
        "jd:read": "can_manage_jd",
        "jd:update": "can_manage_jd",
        "jd:delete": "can_manage_jd",
        # Resumes
        "resumes:create": "can_upload_resumes",
        "resumes:upload": "can_upload_resumes",
        "resumes:read": "can_view_resumes",
        "resumes:update": "can_upload_resumes",
        "resumes:delete": "can_upload_resumes",
        # Internal Database
        "internal_db:read": "can_access_internal_db",
        "internal_db:access": "can_access_internal_db",
        # Assessments
        "assessments:create": "can_create_assessments",
        "assessments:read": "can_create_assessments",
        "assessments:update": "can_create_assessments",
        "assessments:delete": "can_create_assessments",
        # Analytics
        "analytics:read": "can_view_analytics",
        "analytics:view": "can_view_analytics",
        # Settings
        "settings:read": "can_manage_settings",
        "settings:update": "can_manage_settings",
        "settings:manage": "can_manage_settings",
        # Users
        "users:create": "can_manage_users",
        "users:read": "can_manage_users",
        "users:update": "can_manage_users",
        "users:delete": "can_manage_users",
        "users:manage": "can_manage_users",
        # RBAC03: Billing Manager permissions
        "billing:read": "can_view_billing",
        "billing:update": "can_manage_billing",
        "invoices:read": "can_view_invoices",
        "usage:read": "can_view_usage",
    }

    async def _get_rbac_role_permissions(self, role_code: str) -> Dict[str, bool]:
        """
        Fetch permissions for a role from the RBAC system and convert to legacy booleans.
        Returns a dict of legacy permission booleans.
        """
        # Initialize all permissions as False
        legacy_permissions = {
            'can_create_jd': False,
            'can_manage_jd': False,
            'can_upload_resumes': False,
            'can_view_resumes': False,
            'can_access_internal_db': False,
            'can_create_assessments': False,
            'can_view_analytics': False,
            'can_manage_settings': False,
            'can_manage_users': False,
            # RBAC03: Billing Manager permissions
            'can_view_billing': False,
            'can_manage_billing': False,
            'can_view_invoices': False,
            'can_view_usage': False,
        }

        try:
            # Query the RBAC role and its permissions
            result = await self.db.execute(text("""
                SELECT p.code
                FROM roles r
                JOIN role_permissions rp ON r.id = rp.role_id
                JOIN permissions p ON rp.permission_id = p.id
                WHERE LOWER(r.code) = LOWER(:role_code) OR LOWER(r.name) = LOWER(:role_code)
            """), {"role_code": role_code})

            permission_codes = [row[0] for row in result.fetchall()]
            print(f"[DEBUG] RBAC permissions for role '{role_code}': {permission_codes}")

            # Map RBAC permissions to legacy booleans
            for perm_code in permission_codes:
                legacy_field = self.RBAC_TO_LEGACY_MAP.get(perm_code)
                if legacy_field:
                    legacy_permissions[legacy_field] = True
                    print(f"[DEBUG] Mapped {perm_code} -> {legacy_field} = True")

        except Exception as e:
            print(f"[DEBUG] Error fetching RBAC permissions for role '{role_code}': {e}")
            # If RBAC tables don't exist or query fails, return defaults based on role
            legacy_permissions = self._get_default_permissions_for_role(role_code)

        return legacy_permissions

    def _get_default_permissions_for_role(self, role_code: str) -> Dict[str, bool]:
        """Get default permissions based on role name (fallback if RBAC not available)"""
        role_lower = role_code.lower() if role_code else "recruiter"

        if role_lower in ["admin", "tenant_admin"]:
            return {
                'can_create_jd': True,
                'can_manage_jd': True,
                'can_upload_resumes': True,
                'can_view_resumes': True,
                'can_access_internal_db': True,
                'can_create_assessments': True,
                'can_view_analytics': True,
                'can_manage_settings': True,
                'can_manage_users': True,
                'can_view_billing': True,
                'can_view_invoices': True,
                'can_view_usage': True,
            }
        elif role_lower == "recruiter":
            return {
                'can_create_jd': True,
                'can_manage_jd': True,
                'can_upload_resumes': True,
                'can_view_resumes': True,
                'can_access_internal_db': True,
                'can_create_assessments': True,
                'can_view_analytics': True,
                'can_manage_settings': False,
                'can_manage_users': False,
                'can_view_billing': False,
                'can_view_invoices': False,
                'can_view_usage': False,
            }
        elif role_lower == "billing_manager":
            return {
                'can_create_jd': False,
                'can_manage_jd': False,
                'can_upload_resumes': False,
                'can_view_resumes': False,
                'can_access_internal_db': False,
                'can_create_assessments': False,
                'can_view_analytics': False,
                'can_manage_settings': False,
                'can_manage_users': False,
                'can_view_billing': True,
                'can_view_invoices': True,
                'can_view_usage': True,
            }
        else:  # viewer or unknown
            return {
                'can_create_jd': False,
                'can_manage_jd': False,
                'can_upload_resumes': False,
                'can_view_resumes': True,
                'can_access_internal_db': False,
                'can_create_assessments': False,
                'can_view_analytics': True,
                'can_manage_settings': False,
                'can_manage_users': False,
                'can_view_billing': False,
                'can_view_invoices': False,
                'can_view_usage': False,
            }

    async def _get_current_schema(self) -> str:
        """Get the current schema from search_path"""
        try:
            result = await self.db.execute(text("SHOW search_path"))
            row = result.fetchone()
            if row:
                # search_path is comma-separated, first one is the current schema
                schemas = [s.strip().strip('"') for s in row[0].split(',')]
                for schema in schemas:
                    if schema and schema != 'public' and not schema.startswith('$'):
                        return schema
        except Exception:
            pass
        return 'public'

    async def _get_password_column(self) -> str:
        """Detect which password column exists in this tenant's users table"""
        # Get the current schema from search_path
        current_schema = await self._get_current_schema()
        print(f"[DEBUG] Current schema for password column detection: {current_schema}")

        # Query information_schema to find ALL password-like columns
        try:
            result = await self.db.execute(text("""
                SELECT column_name, is_nullable
                FROM information_schema.columns
                WHERE table_schema = :schema
                AND table_name = 'users'
                AND column_name IN ('hashed_password', 'password_hash', 'password')
            """), {"schema": current_schema})
            rows = result.fetchall()
            print(f"[DEBUG] Found password columns: {rows}")

            if rows:
                # Prefer NOT NULL columns, but pick based on what exists
                not_null_cols = [r[0] for r in rows if r[1] == 'NO']
                all_cols = [r[0] for r in rows]

                # Priority: use NOT NULL column if exists
                if not_null_cols:
                    # Pick first NOT NULL column found
                    col = not_null_cols[0]
                    print(f"[DEBUG] Using NOT NULL password column: {col}")
                    return col
                elif all_cols:
                    # Use any column that exists
                    col = all_cols[0]
                    print(f"[DEBUG] Using password column: {col}")
                    return col

        except Exception as e:
            print(f"[DEBUG] information_schema query failed: {e}")
            try:
                await self.db.rollback()
            except Exception:
                pass

        # Fallback: try each column by attempting a SELECT
        for col in ['password', 'hashed_password', 'password_hash']:
            try:
                result = await self.db.execute(
                    text(f"SELECT {col} FROM users LIMIT 1")
                )
                print(f"[DEBUG] Fallback detected password column: {col}")
                return col
            except Exception as e:
                print(f"[DEBUG] Column {col} not found: {e}")
                try:
                    await self.db.rollback()
                except Exception:
                    pass
                continue

        print("[DEBUG] Using default password column: password")
        return 'password'  # Default to 'password'

    async def _get_table_columns(self, table_name: str) -> set:
        """Get all column names that exist in a table"""
        current_schema = await self._get_current_schema()

        try:
            result = await self.db.execute(text("""
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = :schema
                AND table_name = :table_name
            """), {"schema": current_schema, "table_name": table_name})
            columns = {row[0] for row in result.fetchall()}
            print(f"[DEBUG] Found {len(columns)} columns in {table_name} table")
            return columns
        except Exception as e:
            print(f"[DEBUG] Error getting table columns: {e}")
            try:
                await self.db.rollback()
            except Exception:
                pass
            # Return empty set on error - no columns will be updated
            return set()

    def _build_permission_columns_sql(self, existing_columns: set, prefix: str = "u") -> str:
        """Build SQL SELECT clause for permission columns, handling missing columns gracefully"""
        permission_cols = [
            'can_create_jd', 'can_manage_jd', 'can_upload_resumes', 'can_view_resumes',
            'can_access_internal_db', 'can_create_assessments', 'can_view_analytics',
            'can_manage_settings', 'can_manage_users',
            'can_view_billing', 'can_view_invoices', 'can_view_usage',
            'can_manage_roles', 'can_view_jd', 'can_update_jd', 'can_delete_jd',
            'can_create_resumes', 'can_update_resumes', 'can_delete_resumes',
            'can_view_resumes_granular', 'can_view_assessments', 'can_update_assessments',
            'can_delete_assessments', 'can_view_analytics_granular', 'can_export_analytics',
            'can_view_settings', 'can_update_settings', 'can_delete_settings',
            'can_view_users', 'can_create_users', 'can_update_users', 'can_delete_users',
            'can_view_roles', 'can_create_roles', 'can_update_roles', 'can_delete_roles',
            'can_view_billing_granular', 'can_update_billing', 'can_manage_billing',
            'can_view_invoices_granular', 'can_create_invoices', 'can_update_invoices',
            'can_delete_invoices', 'can_view_usage_granular', 'can_manage_usage',
            'can_view_internal_db', 'can_create_internal_db', 'can_update_internal_db',
            'can_delete_internal_db',
            'can_view_scoring', 'can_run_scoring', 'can_run_ai_interviews',
            'can_view_ai_match', 'can_run_ai_match', 'can_bulk_operations',
            'can_export', 'can_api_access',
            # Teams
            'can_view_teams',
            'can_download_assessment_pdf',
            # Granular View Permissions — Billing & Settings sidebar visibility
            'can_view_current_plan', 'can_view_payment_methods', 'can_view_billing_history',
            'can_view_refund_history', 'can_view_dispute_history',
            'can_view_permissions_roles', 'can_view_api_management',
            'can_view_branding', 'can_view_security_settings',
            # Granular Action Permissions — Billing
            'can_upgrade_plan', 'can_export_usage',
            'can_add_payment_method', 'can_edit_payment_method', 'can_delete_payment_method',
            # Granular Action Permissions — Settings
            'can_manage_permissions_roles', 'can_manage_api_management',
            'can_manage_branding', 'can_manage_security_settings',
        ]

        sql_parts = []
        table_ref = f"{prefix}." if prefix else ""
        for col in permission_cols:
            if col in existing_columns:
                # Column exists - select it directly
                sql_parts.append(f"{table_ref}{col}")
            else:
                # Column doesn't exist - try to read from JSONB, default to false
                sql_parts.append(f"COALESCE(({table_ref}permissions->>'{col}')::boolean, false) as {col}")

        return ", ".join(sql_parts)

    async def get_user_by_id(self, user_id: UUID) -> Optional[Dict[str, Any]]:
        """Get user by ID"""
        try:
            # DEBUG: Check what search_path is actually being used
            check_path_result = await self.db.execute(text("SHOW search_path"))
            current_search_path = check_path_result.scalar()
            print(f"[GET_USER_BY_ID] Current search_path: {current_search_path}")
            print(f"[GET_USER_BY_ID] Looking for user_id: {user_id}")

            pwd_col = await self._get_password_column()

            # Get existing columns to build dynamic SQL
            existing_columns = await self._get_table_columns("users")
            print(f"[GET_USER_BY_ID] Existing columns in users table: {len(existing_columns)}")

            # Build permission columns SQL dynamically based on existing columns
            perm_cols_sql = self._build_permission_columns_sql(existing_columns, prefix="u")

            # Try with RBAC tables first
            try:
                sql = text(f"""
                    SELECT u.id, u.email, u.{pwd_col} as password_hash, u.full_name, u.avatar_url,
                           u.phone,
                           u.role as role,
                           u.permissions, u.is_active, u.last_login, u.created_at,
                           {perm_cols_sql},
                           ur.role_id,
                           u.user_display_id
                    FROM users u
                    LEFT JOIN user_roles ur ON u.id = ur.user_id AND ur.is_active = true
                    LEFT JOIN roles r ON ur.role_id = r.id
                    WHERE u.id = :id
                """)
                result = await self.db.execute(sql, {"id": user_id})
                row = result.fetchone()
                print(f"[GET_USER_BY_ID] Query with RBAC returned: {'User found' if row else 'User NOT found'}")
                if row:
                    return self._row_to_dict(row)
                return None
            except Exception as join_error:
                # Fall back to simple query if RBAC tables don't exist
                print(f"[GET_USER_BY_ID] RBAC join failed: {join_error}")
                print(f"[GET_USER_BY_ID] Falling back to simple query...")

                # Build permission columns SQL for simple query (no prefix)
                perm_cols_sql_simple = self._build_permission_columns_sql(existing_columns, prefix="")

                sql = text(f"""
                    SELECT id, email, {pwd_col} as password_hash, full_name, avatar_url,
                           phone, role, permissions, is_active, last_login, created_at,
                           {perm_cols_sql_simple.replace(', ', ', ')},
                           user_display_id
                    FROM users WHERE id = :id
                """)
                result = await self.db.execute(sql, {"id": user_id})
                row = result.fetchone()
                print(f"[GET_USER_BY_ID] Fallback query returned: {'User found' if row else 'User NOT found'}")
                if row:
                    return self._row_to_dict(row)
                return None
        except Exception as e:
            print(f"[ERROR] get_user_by_id failed for {user_id}: {e}")
            import traceback
            traceback.print_exc()
            return None

    async def get_user_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        """Get user by email"""
        try:
            pwd_col = await self._get_password_column()
            # Get existing columns to build dynamic SQL
            existing_columns = await self._get_table_columns("users")
            perm_cols_sql = self._build_permission_columns_sql(existing_columns, prefix="")

            sql = text(f"""
                SELECT id, email, {pwd_col} as password_hash, full_name, avatar_url,
                       phone, role, permissions, is_active, last_login, created_at,
                       {perm_cols_sql}
                FROM users WHERE email = :email
            """)
            result = await self.db.execute(sql, {"email": email})
            row = result.fetchone()
            if row:
                return self._row_to_dict(row)
            return None
        except Exception:
            return None

    def _row_to_dict(self, row) -> Dict[str, Any]:
        """Convert database row to dictionary"""
        # Build permissions from individual boolean columns (starting from index 11)
        # This ensures we always return the current state from the database columns
        # Note: Feature flags are not in tenant databases, so they default to False
        perms = {
            # Legacy permissions (index 11-22)
            'can_create_jd': row[11] if len(row) > 11 else False,
            'can_manage_jd': row[12] if len(row) > 12 else False,
            'can_upload_resumes': row[13] if len(row) > 13 else False,
            'can_view_resumes': row[14] if len(row) > 14 else False,
            'can_access_internal_db': row[15] if len(row) > 15 else False,
            'can_create_assessments': row[16] if len(row) > 16 else False,
            'can_view_analytics': row[17] if len(row) > 17 else False,
            'can_manage_settings': row[18] if len(row) > 18 else False,
            'can_manage_users': row[19] if len(row) > 19 else False,
            'can_view_billing': row[20] if len(row) > 20 else False,
            'can_view_invoices': row[21] if len(row) > 21 else False,
            'can_view_usage': row[22] if len(row) > 22 else False,
            # Granular permissions (RBAC) - starting at index 23
            'can_manage_roles': row[23] if len(row) > 23 else False,
            'can_view_jd': row[24] if len(row) > 24 else False,
            'can_update_jd': row[25] if len(row) > 25 else False,
            'can_delete_jd': row[26] if len(row) > 26 else False,
            'can_create_resumes': row[27] if len(row) > 27 else False,
            'can_update_resumes': row[28] if len(row) > 28 else False,
            'can_delete_resumes': row[29] if len(row) > 29 else False,
            'can_view_resumes_granular': row[30] if len(row) > 30 else False,
            'can_view_assessments': row[31] if len(row) > 31 else False,
            'can_update_assessments': row[32] if len(row) > 32 else False,
            'can_delete_assessments': row[33] if len(row) > 33 else False,
            'can_view_analytics_granular': row[34] if len(row) > 34 else False,
            'can_export_analytics': row[35] if len(row) > 35 else False,
            'can_view_settings': row[36] if len(row) > 36 else False,
            'can_update_settings': row[37] if len(row) > 37 else False,
            'can_delete_settings': row[38] if len(row) > 38 else False,
            'can_view_users': row[39] if len(row) > 39 else False,
            'can_create_users': row[40] if len(row) > 40 else False,
            'can_update_users': row[41] if len(row) > 41 else False,
            'can_delete_users': row[42] if len(row) > 42 else False,
            'can_view_roles': row[43] if len(row) > 43 else False,
            'can_create_roles': row[44] if len(row) > 44 else False,
            'can_update_roles': row[45] if len(row) > 45 else False,
            'can_delete_roles': row[46] if len(row) > 46 else False,
            'can_view_billing_granular': row[47] if len(row) > 47 else False,
            'can_update_billing': row[48] if len(row) > 48 else False,
            'can_manage_billing': row[49] if len(row) > 49 else False,
            'can_view_invoices_granular': row[50] if len(row) > 50 else False,
            'can_create_invoices': row[51] if len(row) > 51 else False,
            'can_update_invoices': row[52] if len(row) > 52 else False,
            'can_delete_invoices': row[53] if len(row) > 53 else False,
            'can_view_usage_granular': row[54] if len(row) > 54 else False,
            'can_manage_usage': row[55] if len(row) > 55 else False,
            'can_view_internal_db': row[56] if len(row) > 56 else False,
            'can_create_internal_db': row[57] if len(row) > 57 else False,
            'can_update_internal_db': row[58] if len(row) > 58 else False,
            'can_delete_internal_db': row[59] if len(row) > 59 else False,
            # Feature flags - read from database columns (index 60-67)
            'can_view_scoring': row[60] if len(row) > 60 else False,
            'can_run_scoring': row[61] if len(row) > 61 else False,
            'can_run_ai_interviews': row[62] if len(row) > 62 else False,
            'can_view_ai_match': row[63] if len(row) > 63 else False,
            'can_run_ai_match': row[64] if len(row) > 64 else False,
            'can_bulk_operations': row[65] if len(row) > 65 else False,
            'can_export': row[66] if len(row) > 66 else False,
            'can_api_access': row[67] if len(row) > 67 else False,
        }

        # Normalize role - convert uppercase and map admin -> tenant_admin
        role_value = row[6]
        if role_value:
            role_lower = role_value.lower()
            # Map tenant DB roles back to main API roles
            if role_lower == "admin":
                role_value = "tenant_admin"
            elif role_lower in ["tenant_admin", "recruiter", "viewer", "billing_manager"]:
                role_value = role_lower
            else:
                role_value = "recruiter"  # Default
        else:
            role_value = "recruiter"

        # Get permissions JSONB column (index 7) and merge with boolean columns
        permissions_jsonb = row[7] if len(row) > 7 else None
        if permissions_jsonb:
            # If JSONB exists, parse it and merge with perms dict
            if isinstance(permissions_jsonb, str):
                import json
                try:
                    jsonb_perms = json.loads(permissions_jsonb)
                    # Merge JSONB into perms (JSONB takes priority)
                    perms.update(jsonb_perms)
                except:
                    pass
            elif isinstance(permissions_jsonb, dict):
                # Already a dict, merge it
                perms.update(permissions_jsonb)

        # Use named key access for user_display_id (safe across different query shapes)
        user_display_id = None
        try:
            user_display_id = row._mapping.get('user_display_id')
        except Exception:
            pass

        return {
            "id": row[0],
            "email": row[1],
            "password_hash": row[2],
            "full_name": row[3],
            "avatar_url": row[4],
            "phone": row[5],
            "role": role_value,
            "permissions": perms,
            "is_active": row[8],
            "last_login": row[9],
            "created_at": row[10],
            "user_display_id": user_display_id,
        }

    async def list_users(
        self,
        role: Optional[str] = None,
        search: Optional[str] = None,
        is_active: Optional[bool] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> List[Dict[str, Any]]:
        """List all users in the tenant database"""
        try:
            pwd_col = await self._get_password_column()

            conditions = []
            params = {}

            if role:
                conditions.append("u.role = :role")
                params["role"] = role

            if is_active is not None:
                conditions.append("u.is_active = :is_active")
                params["is_active"] = is_active

            if search:
                conditions.append("(u.full_name ILIKE :search OR u.email ILIKE :search)")
                params["search"] = f"%{search}%"

            where_clause = " AND ".join(conditions) if conditions else "1=1"
            offset = (page - 1) * page_size

            # Try with RBAC tables first (if they exist)
            try:
                sql = text(f"""
                    SELECT u.id, u.email, u.{pwd_col} as password_hash, u.full_name, u.avatar_url,
                           u.phone,
                           u.role as role,
                           u.permissions, u.is_active, u.last_login, u.created_at,
                           u.can_create_jd, u.can_manage_jd, u.can_upload_resumes, u.can_view_resumes,
                           u.can_access_internal_db, u.can_create_assessments, u.can_view_analytics,
                           u.can_manage_settings, u.can_manage_users,
                           u.can_view_billing, u.can_view_invoices, u.can_view_usage,
                           u.can_manage_roles, u.can_view_jd, u.can_update_jd, u.can_delete_jd,
                           u.can_create_resumes, u.can_update_resumes, u.can_delete_resumes,
                           u.can_view_resumes_granular, u.can_view_assessments, u.can_update_assessments,
                           u.can_delete_assessments, u.can_view_analytics_granular, u.can_export_analytics,
                           u.can_view_settings, u.can_update_settings, u.can_delete_settings,
                           u.can_view_users, u.can_create_users, u.can_update_users, u.can_delete_users,
                           u.can_view_roles, u.can_create_roles, u.can_update_roles, u.can_delete_roles,
                           u.can_view_billing_granular, u.can_update_billing, u.can_manage_billing,
                           u.can_view_invoices_granular, u.can_create_invoices, u.can_update_invoices,
                           u.can_delete_invoices, u.can_view_usage_granular, u.can_manage_usage,
                           u.can_view_internal_db, u.can_create_internal_db, u.can_update_internal_db,
                           u.can_delete_internal_db,
                           u.can_view_scoring, u.can_run_scoring, u.can_run_ai_interviews,
                           u.can_view_ai_match, u.can_run_ai_match, u.can_bulk_operations,
                           u.can_export, u.can_api_access,
                           ur.role_id,
                           u.user_display_id
                    FROM users u
                    LEFT JOIN user_roles ur ON u.id = ur.user_id AND ur.is_active = true
                    LEFT JOIN roles r ON ur.role_id = r.id
                    WHERE {where_clause}
                    ORDER BY u.created_at DESC
                    LIMIT :limit OFFSET :offset
                """)
                params["limit"] = page_size
                params["offset"] = offset

                result = await self.db.execute(sql, params)
                rows = result.fetchall()
                print(f"[LIST USERS] Found {len(rows)} users with RBAC join")
                return [self._row_to_dict(row) for row in rows]
            except Exception as join_error:
                # If RBAC tables don't exist, fall back to simple query
                print(f"[LIST USERS] RBAC join failed (tables might not exist): {join_error}")
                print(f"[LIST USERS] Falling back to simple query without RBAC tables...")

                sql = text(f"""
                    SELECT id, email, {pwd_col} as password_hash, full_name, avatar_url,
                           phone, role, permissions, is_active, last_login, created_at,
                           can_create_jd, can_manage_jd, can_upload_resumes, can_view_resumes,
                           can_access_internal_db, can_create_assessments, can_view_analytics,
                           can_manage_settings, can_manage_users,
                           can_view_billing, can_view_invoices, can_view_usage,
                           can_manage_roles, can_view_jd, can_update_jd, can_delete_jd,
                           can_create_resumes, can_update_resumes, can_delete_resumes,
                           can_view_resumes_granular, can_view_assessments, can_update_assessments,
                           can_delete_assessments, can_view_analytics_granular, can_export_analytics,
                           can_view_settings, can_update_settings, can_delete_settings,
                           can_view_users, can_create_users, can_update_users, can_delete_users,
                           can_view_roles, can_create_roles, can_update_roles, can_delete_roles,
                           can_view_billing_granular, can_update_billing, can_manage_billing,
                           can_view_invoices_granular, can_create_invoices, can_update_invoices,
                           can_delete_invoices, can_view_usage_granular, can_manage_usage,
                           can_view_internal_db, can_create_internal_db, can_update_internal_db,
                           can_delete_internal_db,
                           user_display_id
                    FROM users
                    WHERE {where_clause}
                    ORDER BY created_at DESC
                    LIMIT :limit OFFSET :offset
                """)
                params["limit"] = page_size
                params["offset"] = offset

                result = await self.db.execute(sql, params)
                rows = result.fetchall()
                print(f"[LIST USERS] Found {len(rows)} users with fallback query")
                return [self._row_to_dict(row) for row in rows]
        except Exception as e:
            print(f"[ERROR] list_users failed completely: {e}")
            import traceback
            traceback.print_exc()
            return []

    def _map_role(self, role) -> str:
        """Map main DB roles to tenant DB roles (lowercase for tenant DB)"""
        if role is None:
            return "recruiter"
        role_str = role.lower() if isinstance(role, str) else role.value.lower()
        if role_str == "tenant_admin":
            return "admin"
        elif role_str in ["admin", "recruiter", "viewer", "billing_manager"]:
            return role_str
        return "recruiter"  # Default

    def _build_permissions(self, data: UserCreate, rbac_permissions: Dict[str, bool] = None) -> dict:
        """
        Build permissions JSON dynamically based on user selection.

        PRIORITY:
        1. If router has set permissions (from merged role defaults + extra permissions), use those
        2. Otherwise, use rbac_permissions fetched from role defaults only
        3. Final fallback: use whatever boolean flags are in data object

        This ensures user selections (role + extra permissions) are respected dynamically.
        """
        # If router has processed permission_ids (merged role + extra), rbac_permissions will be None
        # In that case, use the boolean flags directly from data (router already converted them)
        if rbac_permissions is None:
            # Router has already merged role defaults + extra permissions and converted to booleans
            print(f"[DEBUG] Using dynamic permissions from user selection (role + extra)")
            return {
                # Legacy permissions
                'can_create_jd': data.can_create_jd,
                'can_manage_jd': data.can_manage_jd,
                'can_upload_resumes': data.can_upload_resumes,
                'can_view_resumes': data.can_view_resumes,
                'can_access_internal_db': data.can_access_internal_db,
                'can_create_assessments': data.can_create_assessments,
                'can_view_analytics': data.can_view_analytics,
                'can_manage_settings': data.can_manage_settings,
                'can_manage_users': data.can_manage_users,
                'can_manage_roles': getattr(data, 'can_manage_roles', False),
                'can_view_billing': getattr(data, 'can_view_billing', False),
                'can_view_invoices': getattr(data, 'can_view_invoices', False),
                'can_view_usage': getattr(data, 'can_view_usage', False),

                # Granular permissions
                'can_view_jd': getattr(data, 'can_view_jd', False),
                'can_update_jd': getattr(data, 'can_update_jd', False),
                'can_delete_jd': getattr(data, 'can_delete_jd', False),
                'can_view_resumes_granular': getattr(data, 'can_view_resumes_granular', False),
                'can_create_resumes': getattr(data, 'can_create_resumes', False),
                'can_update_resumes': getattr(data, 'can_update_resumes', False),
                'can_delete_resumes': getattr(data, 'can_delete_resumes', False),
                'can_view_internal_db': getattr(data, 'can_view_internal_db', False),
                'can_create_internal_db': getattr(data, 'can_create_internal_db', False),
                'can_update_internal_db': getattr(data, 'can_update_internal_db', False),
                'can_delete_internal_db': getattr(data, 'can_delete_internal_db', False),
                'can_view_assessments': getattr(data, 'can_view_assessments', False),
                'can_update_assessments': getattr(data, 'can_update_assessments', False),
                'can_delete_assessments': getattr(data, 'can_delete_assessments', False),
                'can_view_analytics_granular': getattr(data, 'can_view_analytics_granular', False),
                'can_export_analytics': getattr(data, 'can_export_analytics', False),
                'can_view_settings': getattr(data, 'can_view_settings', False),
                'can_update_settings': getattr(data, 'can_update_settings', False),
                'can_delete_settings': getattr(data, 'can_delete_settings', False),
                'can_view_users': getattr(data, 'can_view_users', False),
                'can_create_users': getattr(data, 'can_create_users', False),
                'can_update_users': getattr(data, 'can_update_users', False),
                'can_delete_users': getattr(data, 'can_delete_users', False),
                'can_view_roles': getattr(data, 'can_view_roles', False),
                'can_create_roles': getattr(data, 'can_create_roles', False),
                'can_update_roles': getattr(data, 'can_update_roles', False),
                'can_delete_roles': getattr(data, 'can_delete_roles', False),
                'can_view_billing_granular': getattr(data, 'can_view_billing_granular', False),
                'can_manage_billing': getattr(data, 'can_manage_billing', False),
                'can_update_billing': getattr(data, 'can_update_billing', False),
                'can_view_invoices_granular': getattr(data, 'can_view_invoices_granular', False),
                'can_create_invoices': getattr(data, 'can_create_invoices', False),
                'can_update_invoices': getattr(data, 'can_update_invoices', False),
                'can_delete_invoices': getattr(data, 'can_delete_invoices', False),
                'can_view_usage_granular': getattr(data, 'can_view_usage_granular', False),
                'can_manage_usage': getattr(data, 'can_manage_usage', False),

                # Feature flags
                'can_run_scoring': getattr(data, 'can_run_scoring', False),
                'can_run_ai_interviews': getattr(data, 'can_run_ai_interviews', False),
                'can_run_ai_match': getattr(data, 'can_run_ai_match', False),
                'can_bulk_operations': getattr(data, 'can_bulk_operations', False),
                'can_export': getattr(data, 'can_export', False),
                'can_api_access': getattr(data, 'can_api_access', False),
                'can_download_assessment_pdf': getattr(data, 'can_download_assessment_pdf', False),
            }

        # Fallback: Use RBAC role permissions (only role defaults, no extra permissions)
        # This happens when creating user without permission_ids (legacy flow)
        if rbac_permissions:
            print(f"[DEBUG] Using RBAC role default permissions only")
            return rbac_permissions

        # Final fallback: use whatever is in data
        print(f"[DEBUG] Using data permission flags as final fallback")
        return {
            # Legacy permissions
            'can_create_jd': data.can_create_jd,
            'can_manage_jd': data.can_manage_jd,
            'can_upload_resumes': data.can_upload_resumes,
            'can_view_resumes': data.can_view_resumes,
            'can_access_internal_db': data.can_access_internal_db,
            'can_create_assessments': data.can_create_assessments,
            'can_view_analytics': data.can_view_analytics,
            'can_manage_settings': data.can_manage_settings,
            'can_manage_users': data.can_manage_users,
            'can_manage_roles': getattr(data, 'can_manage_roles', False),
            'can_view_billing': getattr(data, 'can_view_billing', False),
            'can_view_invoices': getattr(data, 'can_view_invoices', False),
            'can_view_usage': getattr(data, 'can_view_usage', False),

            # Granular permissions
            'can_view_jd': getattr(data, 'can_view_jd', False),
            'can_update_jd': getattr(data, 'can_update_jd', False),
            'can_delete_jd': getattr(data, 'can_delete_jd', False),
            'can_view_resumes_granular': getattr(data, 'can_view_resumes_granular', False),
            'can_create_resumes': getattr(data, 'can_create_resumes', False),
            'can_update_resumes': getattr(data, 'can_update_resumes', False),
            'can_delete_resumes': getattr(data, 'can_delete_resumes', False),
            'can_view_internal_db': getattr(data, 'can_view_internal_db', False),
            'can_create_internal_db': getattr(data, 'can_create_internal_db', False),
            'can_update_internal_db': getattr(data, 'can_update_internal_db', False),
            'can_delete_internal_db': getattr(data, 'can_delete_internal_db', False),
            'can_view_assessments': getattr(data, 'can_view_assessments', False),
            'can_update_assessments': getattr(data, 'can_update_assessments', False),
            'can_delete_assessments': getattr(data, 'can_delete_assessments', False),
            'can_view_analytics_granular': getattr(data, 'can_view_analytics_granular', False),
            'can_export_analytics': getattr(data, 'can_export_analytics', False),
            'can_view_settings': getattr(data, 'can_view_settings', False),
            'can_update_settings': getattr(data, 'can_update_settings', False),
            'can_delete_settings': getattr(data, 'can_delete_settings', False),
            'can_view_users': getattr(data, 'can_view_users', False),
            'can_create_users': getattr(data, 'can_create_users', False),
            'can_update_users': getattr(data, 'can_update_users', False),
            'can_delete_users': getattr(data, 'can_delete_users', False),
            'can_view_roles': getattr(data, 'can_view_roles', False),
            'can_create_roles': getattr(data, 'can_create_roles', False),
            'can_update_roles': getattr(data, 'can_update_roles', False),
            'can_delete_roles': getattr(data, 'can_delete_roles', False),
            'can_view_billing_granular': getattr(data, 'can_view_billing_granular', False),
            'can_manage_billing': getattr(data, 'can_manage_billing', False),
            'can_update_billing': getattr(data, 'can_update_billing', False),
            'can_view_invoices_granular': getattr(data, 'can_view_invoices_granular', False),
            'can_create_invoices': getattr(data, 'can_create_invoices', False),
            'can_update_invoices': getattr(data, 'can_update_invoices', False),
            'can_delete_invoices': getattr(data, 'can_delete_invoices', False),
            'can_view_usage_granular': getattr(data, 'can_view_usage_granular', False),
            'can_manage_usage': getattr(data, 'can_manage_usage', False),

            # Feature flags
            'can_run_scoring': getattr(data, 'can_run_scoring', False),
            'can_run_ai_interviews': getattr(data, 'can_run_ai_interviews', False),
            'can_run_ai_match': getattr(data, 'can_run_ai_match', False),
            'can_bulk_operations': getattr(data, 'can_bulk_operations', False),
            'can_export': getattr(data, 'can_export', False),
            'can_api_access': getattr(data, 'can_api_access', False),
        }

    async def create_user(self, data: UserCreate) -> Dict[str, Any]:
        """Create a new user in tenant database"""
        # Get the current schema from search_path
        current_schema = await self._get_current_schema()
        print(f"[DEBUG] Creating user in schema: {current_schema}")

        # Get role code for RBAC lookup
        role_code = data.role.value if hasattr(data.role, 'value') else str(data.role)
        print(f"[DEBUG] User role: {role_code}")

        # Check if router has already set permissions (from permission_ids)
        # The router merges role defaults + extra permissions and converts to booleans
        # We should NOT re-fetch role permissions if router has already done this
        router_set_permissions = hasattr(data, 'permission_ids') and data.permission_ids is not None

        if router_set_permissions:
            # Router has already merged role defaults + extra permissions
            # Use what's in data object (already converted from permission_ids)
            print(f"[DEBUG] Using permissions from router (already merged role + extra)")
            rbac_permissions = None  # Don't override with role defaults
        else:
            # Fallback: Fetch permissions from RBAC system based on role only
            rbac_permissions = await self._get_rbac_role_permissions(role_code)
            print(f"[DEBUG] RBAC permissions for role '{role_code}': {rbac_permissions}")

        # Check which password columns exist
        has_password_col = False
        has_password_hash_col = False
        cols = []
        try:
            schema_result = await self.db.execute(text("""
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = :schema AND table_name = 'users'
                AND column_name IN ('password', 'password_hash', 'hashed_password')
            """), {"schema": current_schema})
            cols = [row[0] for row in schema_result.fetchall()]
            print(f"[DEBUG] Password columns in users table: {cols}")
            has_password_col = 'password' in cols
            has_password_hash_col = 'password_hash' in cols or 'hashed_password' in cols
        except Exception as e:
            print(f"[DEBUG] Could not query schema: {e}")

        role_value = self._map_role(data.role)
        permissions = self._build_permissions(data, rbac_permissions)

        # Ensure password is provided
        if not data.password:
            raise ValueError("Password is required")

        password_hashed = self._hash_password(data.password)

        # Check if email exists in other tenants (OPTIONAL - uncomment to enforce unique emails globally)
        # This prevents the same email from being used in multiple tenants
        # WARNING: Enabling this will break multi-tenant scenarios where users need access to multiple organizations
        # if await self._email_exists_in_other_tenants(data.email):
        #     from fastapi import HTTPException, status
        #     raise HTTPException(
        #         status_code=status.HTTP_400_BAD_REQUEST,
        #         detail=f"Email {data.email} is already registered in another organization. Users cannot belong to multiple organizations."
        #     )

        # Debug logging
        print(f"[DEBUG] ========== CREATE USER ==========")
        print(f"[DEBUG] Email: {data.email}")
        print(f"[DEBUG] Has 'password' column: {has_password_col}")
        print(f"[DEBUG] Has 'password_hash' column: {has_password_hash_col}")
        print(f"[DEBUG] Original password length: {len(data.password)}")
        print(f"[DEBUG] Hashed password: {password_hashed[:30]}...")
        print(f"[DEBUG] Role: {role_value}")

        user_id = uuid4()
        now = tz_now()

        # Generate sequential human-readable display ID (US-001, US-002, ...)
        # Use MAX of existing numeric part to ensure IDs never reuse numbers,
        # even if users are deactivated or deleted.
        try:
            count_result = await self.db.execute(
                text(f"""
                    SELECT COALESCE(MAX(
                        CASE WHEN user_display_id ~ '^US-[0-9]+$'
                             THEN CAST(SUBSTRING(user_display_id FROM 4) AS INTEGER)
                             ELSE 0 END
                    ), 0)
                    FROM "{current_schema}".users
                """)
            )
            max_num = count_result.scalar() or 0
            user_display_id = f"US-{max_num + 1:03d}"
            print(f"[DEBUG] Generated user_display_id: {user_display_id} (max existing: {max_num})")
        except Exception as e:
            print(f"[DEBUG] Failed to generate user_display_id: {e}")
            user_display_id = None

        # Build SQL based on which columns exist
        if has_password_col and has_password_hash_col:
            # Both columns exist - store HASH in BOTH columns (NEVER store plain text!)
            # This ensures authentication works regardless of which column is read
            sql_str = """
                INSERT INTO users (id, user_display_id, email, password, password_hash, full_name, phone, role, permissions, is_active, created_at, updated_at,
                                   can_create_jd, can_manage_jd, can_upload_resumes, can_view_resumes, can_access_internal_db,
                                   can_create_assessments, can_view_analytics, can_manage_settings, can_manage_users,
                                   can_view_billing, can_view_invoices, can_view_usage, can_manage_roles,
                                   can_view_jd, can_update_jd, can_delete_jd,
                                   can_create_resumes, can_update_resumes, can_delete_resumes, can_view_resumes_granular,
                                   can_view_assessments, can_update_assessments, can_delete_assessments,
                                   can_view_analytics_granular, can_export_analytics,
                                   can_view_settings, can_update_settings, can_delete_settings,
                                   can_view_users, can_create_users, can_update_users, can_delete_users,
                                   can_view_roles, can_create_roles, can_update_roles, can_delete_roles,
                                   can_view_billing_granular, can_update_billing, can_manage_billing,
                                   can_view_invoices_granular, can_create_invoices, can_update_invoices, can_delete_invoices,
                                   can_view_usage_granular, can_manage_usage,
                                   can_view_internal_db, can_create_internal_db, can_update_internal_db, can_delete_internal_db,
                                   can_view_scoring, can_run_scoring, can_run_ai_interviews,
                                   can_view_ai_match, can_run_ai_match, can_bulk_operations, can_export, can_api_access,
                                   must_reset_password)
                VALUES (:id, :user_display_id, :email, :password_hash, :password_hash, :full_name, :phone, :role, :permissions, :is_active, :created_at, :updated_at,
                        :can_create_jd, :can_manage_jd, :can_upload_resumes, :can_view_resumes, :can_access_internal_db,
                        :can_create_assessments, :can_view_analytics, :can_manage_settings, :can_manage_users,
                        :can_view_billing, :can_view_invoices, :can_view_usage, :can_manage_roles,
                        :can_view_jd, :can_update_jd, :can_delete_jd,
                        :can_create_resumes, :can_update_resumes, :can_delete_resumes, :can_view_resumes_granular,
                        :can_view_assessments, :can_update_assessments, :can_delete_assessments,
                        :can_view_analytics_granular, :can_export_analytics,
                        :can_view_settings, :can_update_settings, :can_delete_settings,
                        :can_view_users, :can_create_users, :can_update_users, :can_delete_users,
                        :can_view_roles, :can_create_roles, :can_update_roles, :can_delete_roles,
                        :can_view_billing_granular, :can_update_billing, :can_manage_billing,
                        :can_view_invoices_granular, :can_create_invoices, :can_update_invoices, :can_delete_invoices,
                        :can_view_usage_granular, :can_manage_usage,
                        :can_view_internal_db, :can_create_internal_db, :can_update_internal_db, :can_delete_internal_db,
                        :can_view_scoring, :can_run_scoring, :can_run_ai_interviews,
                        :can_view_ai_match, :can_run_ai_match, :can_bulk_operations, :can_export, :can_api_access,
                        :must_reset_password)
                RETURNING id, email, full_name, phone, role, permissions, is_active, created_at
            """
            params = {
                "id": user_id,
                "user_display_id": user_display_id,
                "email": data.email,
                "password_hash": password_hashed,  # HASH stored in BOTH columns
                "full_name": data.name,
                "phone": data.phone,
                "role": role_value,
                "permissions": json.dumps(permissions),
                "is_active": True,
                "created_at": now,
                "updated_at": now,
                # Legacy permissions
                "can_create_jd": permissions.get("can_create_jd", False),
                "can_manage_jd": permissions.get("can_manage_jd", False),
                "can_upload_resumes": permissions.get("can_upload_resumes", False),
                "can_view_resumes": permissions.get("can_view_resumes", False),
                "can_access_internal_db": permissions.get("can_access_internal_db", False),
                "can_create_assessments": permissions.get("can_create_assessments", False),
                "can_view_analytics": permissions.get("can_view_analytics", False),
                "can_manage_settings": permissions.get("can_manage_settings", False),
                "can_manage_users": permissions.get("can_manage_users", False),
                "can_view_billing": permissions.get("can_view_billing", False),
                "can_view_invoices": permissions.get("can_view_invoices", False),
                "can_view_usage": permissions.get("can_view_usage", False),
                # Granular permissions
                "can_manage_roles": permissions.get("can_manage_roles", False),
                "can_view_jd": permissions.get("can_view_jd", False),
                "can_update_jd": permissions.get("can_update_jd", False),
                "can_delete_jd": permissions.get("can_delete_jd", False),
                "can_create_resumes": permissions.get("can_create_resumes", False),
                "can_update_resumes": permissions.get("can_update_resumes", False),
                "can_delete_resumes": permissions.get("can_delete_resumes", False),
                "can_view_resumes_granular": permissions.get("can_view_resumes_granular", False),
                "can_view_assessments": permissions.get("can_view_assessments", False),
                "can_update_assessments": permissions.get("can_update_assessments", False),
                "can_delete_assessments": permissions.get("can_delete_assessments", False),
                "can_view_analytics_granular": permissions.get("can_view_analytics_granular", False),
                "can_export_analytics": permissions.get("can_export_analytics", False),
                "can_view_settings": permissions.get("can_view_settings", False),
                "can_update_settings": permissions.get("can_update_settings", False),
                "can_delete_settings": permissions.get("can_delete_settings", False),
                "can_view_users": permissions.get("can_view_users", False),
                "can_create_users": permissions.get("can_create_users", False),
                "can_update_users": permissions.get("can_update_users", False),
                "can_delete_users": permissions.get("can_delete_users", False),
                "can_view_roles": permissions.get("can_view_roles", False),
                "can_create_roles": permissions.get("can_create_roles", False),
                "can_update_roles": permissions.get("can_update_roles", False),
                "can_delete_roles": permissions.get("can_delete_roles", False),
                "can_view_billing_granular": permissions.get("can_view_billing_granular", False),
                "can_update_billing": permissions.get("can_update_billing", False),
                "can_manage_billing": permissions.get("can_manage_billing", False),
                "can_view_invoices_granular": permissions.get("can_view_invoices_granular", False),
                "can_create_invoices": permissions.get("can_create_invoices", False),
                "can_update_invoices": permissions.get("can_update_invoices", False),
                "can_delete_invoices": permissions.get("can_delete_invoices", False),
                "can_view_usage_granular": permissions.get("can_view_usage_granular", False),
                "can_manage_usage": permissions.get("can_manage_usage", False),
                "can_view_internal_db": permissions.get("can_view_internal_db", False),
                "can_create_internal_db": permissions.get("can_create_internal_db", False),
                "can_update_internal_db": permissions.get("can_update_internal_db", False),
                "can_delete_internal_db": permissions.get("can_delete_internal_db", False),
                # Feature Flags
                "can_view_scoring": permissions.get("can_view_scoring", False),
                "can_run_scoring": permissions.get("can_run_scoring", False),
                "can_run_ai_interviews": permissions.get("can_run_ai_interviews", False),
                "can_view_ai_match": permissions.get("can_view_ai_match", False),
                "can_run_ai_match": permissions.get("can_run_ai_match", False),
                "can_bulk_operations": permissions.get("can_bulk_operations", False),
                "can_export": permissions.get("can_export", False),
                "can_api_access": permissions.get("can_api_access", False),
                "must_reset_password": getattr(data, 'must_reset_password', False),
            }
            print(f"[DEBUG] Storing HASH in BOTH columns: password and password_hash (for compatibility)")
        elif has_password_hash_col:
            # Only password_hash column - store hash
            pwd_col = 'password_hash' if 'password_hash' in cols else 'hashed_password'
            sql_str = f"""
                INSERT INTO users (id, user_display_id, email, {pwd_col}, full_name, phone, role, permissions, is_active, created_at, updated_at,
                                   can_create_jd, can_manage_jd, can_upload_resumes, can_view_resumes, can_access_internal_db,
                                   can_create_assessments, can_view_analytics, can_manage_settings, can_manage_users,
                                   can_view_billing, can_view_invoices, can_view_usage, can_manage_roles,
                                   can_view_jd, can_update_jd, can_delete_jd,
                                   can_create_resumes, can_update_resumes, can_delete_resumes, can_view_resumes_granular,
                                   can_view_assessments, can_update_assessments, can_delete_assessments,
                                   can_view_analytics_granular, can_export_analytics,
                                   can_view_settings, can_update_settings, can_delete_settings,
                                   can_view_users, can_create_users, can_update_users, can_delete_users,
                                   can_view_roles, can_create_roles, can_update_roles, can_delete_roles,
                                   can_view_billing_granular, can_update_billing, can_manage_billing,
                                   can_view_invoices_granular, can_create_invoices, can_update_invoices, can_delete_invoices,
                                   can_view_usage_granular, can_manage_usage,
                                   can_view_internal_db, can_create_internal_db, can_update_internal_db, can_delete_internal_db,
                                   can_view_scoring, can_run_scoring, can_run_ai_interviews,
                                   can_view_ai_match, can_run_ai_match, can_bulk_operations, can_export, can_api_access,
                                   must_reset_password)
                VALUES (:id, :user_display_id, :email, :password_hash, :full_name, :phone, :role, :permissions, :is_active, :created_at, :updated_at,
                        :can_create_jd, :can_manage_jd, :can_upload_resumes, :can_view_resumes, :can_access_internal_db,
                        :can_create_assessments, :can_view_analytics, :can_manage_settings, :can_manage_users,
                        :can_view_billing, :can_view_invoices, :can_view_usage, :can_manage_roles,
                        :can_view_jd, :can_update_jd, :can_delete_jd,
                        :can_create_resumes, :can_update_resumes, :can_delete_resumes, :can_view_resumes_granular,
                        :can_view_assessments, :can_update_assessments, :can_delete_assessments,
                        :can_view_analytics_granular, :can_export_analytics,
                        :can_view_settings, :can_update_settings, :can_delete_settings,
                        :can_view_users, :can_create_users, :can_update_users, :can_delete_users,
                        :can_view_roles, :can_create_roles, :can_update_roles, :can_delete_roles,
                        :can_view_billing_granular, :can_update_billing, :can_manage_billing,
                        :can_view_invoices_granular, :can_create_invoices, :can_update_invoices, :can_delete_invoices,
                        :can_view_usage_granular, :can_manage_usage,
                        :can_view_internal_db, :can_create_internal_db, :can_update_internal_db, :can_delete_internal_db,
                        :can_view_scoring, :can_run_scoring, :can_run_ai_interviews,
                        :can_view_ai_match, :can_run_ai_match, :can_bulk_operations, :can_export, :can_api_access,
                        :must_reset_password)
                RETURNING id, email, full_name, phone, role, permissions, is_active, created_at
            """
            params = {
                "id": user_id,
                "user_display_id": user_display_id,
                "email": data.email,
                "password_hash": password_hashed,
                "full_name": data.name,
                "phone": data.phone,
                "role": role_value,
                "permissions": json.dumps(permissions),
                "is_active": True,
                "created_at": now,
                "updated_at": now,
                # Legacy permissions
                "can_create_jd": permissions.get("can_create_jd", False),
                "can_manage_jd": permissions.get("can_manage_jd", False),
                "can_upload_resumes": permissions.get("can_upload_resumes", False),
                "can_view_resumes": permissions.get("can_view_resumes", False),
                "can_access_internal_db": permissions.get("can_access_internal_db", False),
                "can_create_assessments": permissions.get("can_create_assessments", False),
                "can_view_analytics": permissions.get("can_view_analytics", False),
                "can_manage_settings": permissions.get("can_manage_settings", False),
                "can_manage_users": permissions.get("can_manage_users", False),
                "can_view_billing": permissions.get("can_view_billing", False),
                "can_view_invoices": permissions.get("can_view_invoices", False),
                "can_view_usage": permissions.get("can_view_usage", False),
                # Granular permissions
                "can_manage_roles": permissions.get("can_manage_roles", False),
                "can_view_jd": permissions.get("can_view_jd", False),
                "can_update_jd": permissions.get("can_update_jd", False),
                "can_delete_jd": permissions.get("can_delete_jd", False),
                "can_create_resumes": permissions.get("can_create_resumes", False),
                "can_update_resumes": permissions.get("can_update_resumes", False),
                "can_delete_resumes": permissions.get("can_delete_resumes", False),
                "can_view_resumes_granular": permissions.get("can_view_resumes_granular", False),
                "can_view_assessments": permissions.get("can_view_assessments", False),
                "can_update_assessments": permissions.get("can_update_assessments", False),
                "can_delete_assessments": permissions.get("can_delete_assessments", False),
                "can_view_analytics_granular": permissions.get("can_view_analytics_granular", False),
                "can_export_analytics": permissions.get("can_export_analytics", False),
                "can_view_settings": permissions.get("can_view_settings", False),
                "can_update_settings": permissions.get("can_update_settings", False),
                "can_delete_settings": permissions.get("can_delete_settings", False),
                "can_view_users": permissions.get("can_view_users", False),
                "can_create_users": permissions.get("can_create_users", False),
                "can_update_users": permissions.get("can_update_users", False),
                "can_delete_users": permissions.get("can_delete_users", False),
                "can_view_roles": permissions.get("can_view_roles", False),
                "can_create_roles": permissions.get("can_create_roles", False),
                "can_update_roles": permissions.get("can_update_roles", False),
                "can_delete_roles": permissions.get("can_delete_roles", False),
                "can_view_billing_granular": permissions.get("can_view_billing_granular", False),
                "can_update_billing": permissions.get("can_update_billing", False),
                "can_manage_billing": permissions.get("can_manage_billing", False),
                "can_view_invoices_granular": permissions.get("can_view_invoices_granular", False),
                "can_create_invoices": permissions.get("can_create_invoices", False),
                "can_update_invoices": permissions.get("can_update_invoices", False),
                "can_delete_invoices": permissions.get("can_delete_invoices", False),
                "can_view_usage_granular": permissions.get("can_view_usage_granular", False),
                "can_manage_usage": permissions.get("can_manage_usage", False),
                "can_view_internal_db": permissions.get("can_view_internal_db", False),
                "can_create_internal_db": permissions.get("can_create_internal_db", False),
                "can_update_internal_db": permissions.get("can_update_internal_db", False),
                "can_delete_internal_db": permissions.get("can_delete_internal_db", False),
                # Feature Flags
                "can_view_scoring": permissions.get("can_view_scoring", False),
                "can_run_scoring": permissions.get("can_run_scoring", False),
                "can_run_ai_interviews": permissions.get("can_run_ai_interviews", False),
                "can_view_ai_match": permissions.get("can_view_ai_match", False),
                "can_run_ai_match": permissions.get("can_run_ai_match", False),
                "can_bulk_operations": permissions.get("can_bulk_operations", False),
                "can_export": permissions.get("can_export", False),
                "can_api_access": permissions.get("can_api_access", False),
                "must_reset_password": getattr(data, 'must_reset_password', False),
            }
            print(f"[DEBUG] Storing hash in {pwd_col}")
        else:
            # Only password column - store hash there
            sql_str = """
                INSERT INTO users (id, user_display_id, email, password, full_name, phone, role, permissions, is_active, created_at, updated_at,
                                   can_create_jd, can_manage_jd, can_upload_resumes, can_view_resumes, can_access_internal_db,
                                   can_create_assessments, can_view_analytics, can_manage_settings, can_manage_users,
                                   can_view_billing, can_view_invoices, can_view_usage, can_manage_roles,
                                   can_view_jd, can_update_jd, can_delete_jd,
                                   can_create_resumes, can_update_resumes, can_delete_resumes, can_view_resumes_granular,
                                   can_view_assessments, can_update_assessments, can_delete_assessments,
                                   can_view_analytics_granular, can_export_analytics,
                                   can_view_settings, can_update_settings, can_delete_settings,
                                   can_view_users, can_create_users, can_update_users, can_delete_users,
                                   can_view_roles, can_create_roles, can_update_roles, can_delete_roles,
                                   can_view_billing_granular, can_update_billing, can_manage_billing,
                                   can_view_invoices_granular, can_create_invoices, can_update_invoices, can_delete_invoices,
                                   can_view_usage_granular, can_manage_usage,
                                   can_view_internal_db, can_create_internal_db, can_update_internal_db, can_delete_internal_db,
                                   can_view_scoring, can_run_scoring, can_run_ai_interviews,
                                   can_view_ai_match, can_run_ai_match, can_bulk_operations, can_export, can_api_access,
                                   must_reset_password)
                VALUES (:id, :user_display_id, :email, :password_hash, :full_name, :phone, :role, :permissions, :is_active, :created_at, :updated_at,
                        :can_create_jd, :can_manage_jd, :can_upload_resumes, :can_view_resumes, :can_access_internal_db,
                        :can_create_assessments, :can_view_analytics, :can_manage_settings, :can_manage_users,
                        :can_view_billing, :can_view_invoices, :can_view_usage, :can_manage_roles,
                        :can_view_jd, :can_update_jd, :can_delete_jd,
                        :can_create_resumes, :can_update_resumes, :can_delete_resumes, :can_view_resumes_granular,
                        :can_view_assessments, :can_update_assessments, :can_delete_assessments,
                        :can_view_analytics_granular, :can_export_analytics,
                        :can_view_settings, :can_update_settings, :can_delete_settings,
                        :can_view_users, :can_create_users, :can_update_users, :can_delete_users,
                        :can_view_roles, :can_create_roles, :can_update_roles, :can_delete_roles,
                        :can_view_billing_granular, :can_update_billing, :can_manage_billing,
                        :can_view_invoices_granular, :can_create_invoices, :can_update_invoices, :can_delete_invoices,
                        :can_view_usage_granular, :can_manage_usage,
                        :can_view_internal_db, :can_create_internal_db, :can_update_internal_db, :can_delete_internal_db,
                        :can_view_scoring, :can_run_scoring, :can_run_ai_interviews,
                        :can_view_ai_match, :can_run_ai_match, :can_bulk_operations, :can_export, :can_api_access,
                        :must_reset_password)
                RETURNING id, email, full_name, phone, role, permissions, is_active, created_at
            """
            params = {
                "id": user_id,
                "user_display_id": user_display_id,
                "email": data.email,
                "password_hash": password_hashed,
                "full_name": data.name,
                "phone": data.phone,
                "role": role_value,
                "permissions": json.dumps(permissions),
                "is_active": True,
                "created_at": now,
                "updated_at": now,
                # Legacy permissions
                "can_create_jd": permissions.get("can_create_jd", False),
                "can_manage_jd": permissions.get("can_manage_jd", False),
                "can_upload_resumes": permissions.get("can_upload_resumes", False),
                "can_view_resumes": permissions.get("can_view_resumes", False),
                "can_access_internal_db": permissions.get("can_access_internal_db", False),
                "can_create_assessments": permissions.get("can_create_assessments", False),
                "can_view_analytics": permissions.get("can_view_analytics", False),
                "can_manage_settings": permissions.get("can_manage_settings", False),
                "can_manage_users": permissions.get("can_manage_users", False),
                "can_view_billing": permissions.get("can_view_billing", False),
                "can_view_invoices": permissions.get("can_view_invoices", False),
                "can_view_usage": permissions.get("can_view_usage", False),
                # Granular permissions
                "can_manage_roles": permissions.get("can_manage_roles", False),
                "can_view_jd": permissions.get("can_view_jd", False),
                "can_update_jd": permissions.get("can_update_jd", False),
                "can_delete_jd": permissions.get("can_delete_jd", False),
                "can_create_resumes": permissions.get("can_create_resumes", False),
                "can_update_resumes": permissions.get("can_update_resumes", False),
                "can_delete_resumes": permissions.get("can_delete_resumes", False),
                "can_view_resumes_granular": permissions.get("can_view_resumes_granular", False),
                "can_view_assessments": permissions.get("can_view_assessments", False),
                "can_update_assessments": permissions.get("can_update_assessments", False),
                "can_delete_assessments": permissions.get("can_delete_assessments", False),
                "can_view_analytics_granular": permissions.get("can_view_analytics_granular", False),
                "can_export_analytics": permissions.get("can_export_analytics", False),
                "can_view_settings": permissions.get("can_view_settings", False),
                "can_update_settings": permissions.get("can_update_settings", False),
                "can_delete_settings": permissions.get("can_delete_settings", False),
                "can_view_users": permissions.get("can_view_users", False),
                "can_create_users": permissions.get("can_create_users", False),
                "can_update_users": permissions.get("can_update_users", False),
                "can_delete_users": permissions.get("can_delete_users", False),
                "can_view_roles": permissions.get("can_view_roles", False),
                "can_create_roles": permissions.get("can_create_roles", False),
                "can_update_roles": permissions.get("can_update_roles", False),
                "can_delete_roles": permissions.get("can_delete_roles", False),
                "can_view_billing_granular": permissions.get("can_view_billing_granular", False),
                "can_update_billing": permissions.get("can_update_billing", False),
                "can_manage_billing": permissions.get("can_manage_billing", False),
                "can_view_invoices_granular": permissions.get("can_view_invoices_granular", False),
                "can_create_invoices": permissions.get("can_create_invoices", False),
                "can_update_invoices": permissions.get("can_update_invoices", False),
                "can_delete_invoices": permissions.get("can_delete_invoices", False),
                "can_view_usage_granular": permissions.get("can_view_usage_granular", False),
                "can_manage_usage": permissions.get("can_manage_usage", False),
                "can_view_internal_db": permissions.get("can_view_internal_db", False),
                "can_create_internal_db": permissions.get("can_create_internal_db", False),
                "can_update_internal_db": permissions.get("can_update_internal_db", False),
                "can_delete_internal_db": permissions.get("can_delete_internal_db", False),
                # Feature Flags
                "can_view_scoring": permissions.get("can_view_scoring", False),
                "can_run_scoring": permissions.get("can_run_scoring", False),
                "can_run_ai_interviews": permissions.get("can_run_ai_interviews", False),
                "can_view_ai_match": permissions.get("can_view_ai_match", False),
                "can_run_ai_match": permissions.get("can_run_ai_match", False),
                "can_bulk_operations": permissions.get("can_bulk_operations", False),
                "can_export": permissions.get("can_export", False),
                "can_api_access": permissions.get("can_api_access", False),
                "must_reset_password": getattr(data, 'must_reset_password', False),
            }
            print(f"[DEBUG] Storing hash in password column")

        sql = text(sql_str)

        try:
            result = await self.db.execute(sql, params)
            await self.db.commit()

            row = result.fetchone()
            print(f"[DEBUG] User created successfully: {row[0]}")

            # Verify what was actually stored
            try:
                if has_password_col and has_password_hash_col:
                    verify_result = await self.db.execute(
                        text("SELECT id, email, password, password_hash FROM users WHERE id = :id"),
                        {"id": user_id}
                    )
                    verify_row = verify_result.fetchone()
                    if verify_row:
                        print(f"[DEBUG] VERIFICATION - password column (should be HASH): {verify_row[2][:30] if verify_row[2] else 'NULL'}...")
                        print(f"[DEBUG] VERIFICATION - password_hash column (should be HASH): {verify_row[3][:30] if verify_row[3] else 'NULL'}...")
                else:
                    verify_result = await self.db.execute(
                        text("SELECT id, email, password FROM users WHERE id = :id"),
                        {"id": user_id}
                    )
                    verify_row = verify_result.fetchone()
                    if verify_row:
                        print(f"[DEBUG] VERIFICATION - password column (should be HASH): {verify_row[2][:30] if verify_row[2] else 'NULL'}...")
            except Exception as ve:
                print(f"[DEBUG] VERIFICATION ERROR: {ve}")

            # Normalize role for API response (map admin -> tenant_admin)
            db_role = row[4]
            if db_role:
                role_lower = db_role.lower()
                if role_lower == "admin":
                    api_role = "tenant_admin"
                elif role_lower in ["tenant_admin", "recruiter", "viewer"]:
                    api_role = role_lower
                else:
                    api_role = "recruiter"
            else:
                api_role = "recruiter"

            return {
                "id": row[0],
                "email": row[1],
                "full_name": row[2],
                "phone": row[3],
                "role": api_role,
                "permissions": permissions,
                "is_active": row[6],
                "created_at": row[7],
                "avatar_url": None,
                "last_login": None,
            }
        except Exception as e:
            print(f"[DEBUG] Error creating user: {e}")
            await self.db.rollback()
            raise

    async def update_user(self, user_id: UUID, data: UserUpdate) -> Optional[Dict[str, Any]]:
        """Update a user in tenant database"""
        print(f"[UPDATE_USER_SERVICE] Starting update for user_id: {user_id}")
        existing = await self.get_user_by_id(user_id)
        if not existing:
            print(f"[UPDATE_USER_SERVICE] User {user_id} not found in second check")
            return None
        print(f"[UPDATE_USER_SERVICE] User {user_id} found, proceeding with update")

        update_data = data.model_dump(exclude_unset=True)
        print(f"[UPDATE_USER_SERVICE] update_data keys: {list(update_data.keys())}")
        print(f"[UPDATE_USER_SERVICE] 'role' in update_data: {'role' in update_data}")
        if 'role' in update_data:
            print(f"[UPDATE_USER_SERVICE] role value in update_data: {update_data['role']}")
        print(f"[UPDATE_USER_SERVICE] can_view_scoring in update_data: {'can_view_scoring' in update_data}")
        if 'can_view_scoring' in update_data:
            print(f"[UPDATE_USER_SERVICE] can_view_scoring value: {update_data['can_view_scoring']}")
        set_clauses = []
        params = {"id": user_id}

        if "password" in update_data:
            pwd_col = await self._get_password_column()
            set_clauses.append(f"{pwd_col} = :password")
            params["password"] = self._hash_password(update_data.pop("password"))

        if "name" in update_data:
            set_clauses.append("full_name = :full_name")
            params["full_name"] = update_data.pop("name")

        if "email" in update_data:
            set_clauses.append("email = :email")
            params["email"] = update_data["email"]

        if "phone" in update_data:
            set_clauses.append("phone = :phone")
            params["phone"] = update_data["phone"]

        if "avatar_url" in update_data:
            set_clauses.append("avatar_url = :avatar_url")
            params["avatar_url"] = update_data["avatar_url"]

        if "is_active" in update_data:
            set_clauses.append("is_active = :is_active")
            params["is_active"] = update_data["is_active"]

        if "role" in update_data and update_data["role"]:
            set_clauses.append("role = :role")
            params["role"] = self._map_role(update_data["role"])

        # Handle permissions - Include BOTH legacy AND granular permissions
        permission_keys = [
            # Legacy permissions
            'can_create_jd', 'can_manage_jd', 'can_upload_resumes',
            'can_view_resumes', 'can_access_internal_db', 'can_create_assessments',
            'can_view_analytics', 'can_manage_settings', 'can_manage_users',
            'can_view_billing', 'can_view_invoices', 'can_view_usage', 'can_manage_roles',
            # Granular permissions for Job Descriptions
            'can_view_jd', 'can_update_jd', 'can_delete_jd',
            # Granular permissions for Resumes
            'can_create_resumes', 'can_view_resumes_granular', 'can_update_resumes', 'can_delete_resumes',
            # Granular permissions for Internal Database
            'can_view_internal_db', 'can_create_internal_db', 'can_update_internal_db', 'can_delete_internal_db',
            # Granular permissions for Assessments
            'can_view_assessments', 'can_update_assessments', 'can_delete_assessments',
            # Granular permissions for Analytics
            'can_view_analytics_granular', 'can_export_analytics',
            # Granular permissions for Settings
            'can_view_settings', 'can_update_settings', 'can_delete_settings',
            # Granular permissions for Users
            'can_view_users', 'can_create_users', 'can_update_users', 'can_delete_users',
            # Granular permissions for Roles
            'can_view_roles', 'can_create_roles', 'can_update_roles', 'can_delete_roles',
            # Granular permissions for Billing
            'can_view_billing_granular', 'can_update_billing', 'can_manage_billing',
            # Granular permissions for Invoices
            'can_create_invoices', 'can_view_invoices_granular', 'can_update_invoices', 'can_delete_invoices',
            # Granular permissions for Usage
            'can_view_usage_granular', 'can_manage_usage',
            # Feature Flags
            'can_view_scoring', 'can_run_scoring', 'can_run_ai_interviews',
            'can_view_ai_match', 'can_run_ai_match', 'can_bulk_operations',
            'can_export', 'can_api_access',
            # Teams
            'can_view_teams',
            'can_download_assessment_pdf',
            # Granular View Permissions — Billing & Settings sidebar visibility
            'can_view_current_plan', 'can_view_payment_methods', 'can_view_billing_history',
            'can_view_refund_history', 'can_view_dispute_history',
            'can_view_permissions_roles', 'can_view_api_management',
            'can_view_branding', 'can_view_security_settings',
            # Granular Action Permissions — Billing
            'can_upgrade_plan', 'can_export_usage',
            'can_add_payment_method', 'can_edit_payment_method', 'can_delete_payment_method',
            # Granular Action Permissions — Settings
            'can_manage_permissions_roles', 'can_manage_api_management',
            'can_manage_branding', 'can_manage_security_settings',
        ]

        # Get existing permissions from JSONB column (handle string or dict)
        current_perms = existing.get("permissions", {})
        if isinstance(current_perms, str):
            try:
                current_perms = json.loads(current_perms)
            except:
                current_perms = {}
        perms_updated = False

        # Get existing columns in users table to avoid errors with missing columns
        existing_columns = await self._get_table_columns("users")

        for key in permission_keys:
            if key in update_data:
                current_perms[key] = update_data[key]
                perms_updated = True
                if key == 'can_view_scoring':
                    print(f"[UPDATE_USER_SERVICE] ✅ Processing can_view_scoring: {update_data[key]}")
                # IMPORTANT: Also update individual boolean column to keep both in sync
                # But only if the column exists in the table
                if key in existing_columns:
                    set_clauses.append(f"{key} = :{key}")
                    params[key] = update_data[key]
                    if key == 'can_view_scoring':
                        print(f"[UPDATE_USER_SERVICE] ✅ can_view_scoring column exists, will update")
                else:
                    print(f"[DEBUG] Column '{key}' does not exist in users table, skipping column update (but storing in permissions JSON)")
                    if key == 'can_view_scoring':
                        print(f"[UPDATE_USER_SERVICE] ⚠️ can_view_scoring column DOES NOT exist in users table!")

        if perms_updated:
            set_clauses.append("permissions = :permissions")
            params["permissions"] = json.dumps(current_perms)

        set_clauses.append("updated_at = :updated_at")
        params["updated_at"] = tz_now()

        # Capture the current schema BEFORE the commit so we can restore it after.
        # asyncpg can reset search_path when a transaction ends and the underlying
        # connection is returned to the pool, causing the next query to run in the
        # wrong schema and find no user (returning None → 404 "User not found").
        schema_to_restore = await self._get_current_schema()

        if set_clauses:
            sql = text(f"UPDATE users SET {', '.join(set_clauses)} WHERE id = :id")
            print(f"[UPDATE_USER_SERVICE] SQL UPDATE clauses: {set_clauses}")
            print(f"[UPDATE_USER_SERVICE] 'role' in params: {'role' in params}")
            if 'role' in params:
                print(f"[UPDATE_USER_SERVICE] ⚠️⚠️⚠️ params['role'] = {params['role']}")
            print(f"[UPDATE_USER_SERVICE] can_view_scoring in params: {'can_view_scoring' in params}")
            if 'can_view_scoring' in params:
                print(f"[UPDATE_USER_SERVICE] can_view_scoring param value: {params['can_view_scoring']}")
            print(f"[UPDATE_USER_SERVICE] 🔍 Full SQL: {sql}")
            print(f"[UPDATE_USER_SERVICE] 🔍 All params keys: {list(params.keys())}")
            result = await self.db.execute(sql, params)
            print(f"[UPDATE_USER_SERVICE] 🚨 ROWS AFFECTED: {result.rowcount}")
            await self.db.commit()
            print(f"[UPDATE_USER_SERVICE] ✅ Database commit successful")

        # Restore the tenant search_path after commit (it may have been reset by the pool).
        try:
            if schema_to_restore and schema_to_restore != 'public':
                await self.db.execute(text(f'SET search_path TO "{schema_to_restore}", public'))
                print(f"[UPDATE_USER_SERVICE] ✅ Restored search_path to: {schema_to_restore}")
        except Exception as e:
            print(f"[UPDATE_USER_SERVICE] Warning: Could not restore schema after commit: {e}")

        return await self.get_user_by_id(user_id)

    async def delete_user(self, user_id: UUID) -> bool:
        """Soft delete a user"""
        try:
            sql = text("UPDATE users SET is_active = false WHERE id = :id")
            await self.db.execute(sql, {"id": user_id})
            await self.db.commit()
            return True
        except Exception:
            return False

    async def activate_user(self, user_id: UUID) -> bool:
        """Reactivate a user"""
        try:
            sql = text("UPDATE users SET is_active = true WHERE id = :id")
            await self.db.execute(sql, {"id": user_id})
            await self.db.commit()
            return True
        except Exception:
            return False
