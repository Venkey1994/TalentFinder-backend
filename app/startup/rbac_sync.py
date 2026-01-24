"""
RBAC Role Tag Auto-Sync - Runs on application startup
This ensures all users have correct role tags without manual intervention
"""
import asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.rbac import Role, UserRole
from app.services.rbac import RBACService


async def sync_all_role_tags_on_startup(db: AsyncSession) -> dict:
    """
    Automatically sync all user role tags on startup.
    This fixes any missing or incorrect tags without manual intervention.
    Returns stats about the sync operation.
    """
    print("\n" + "=" * 80)
    print("🔄 AUTO-SYNC: Checking role tags on startup...")
    print("=" * 80)

    try:
        # Get all users with active role assignments
        result = await db.execute(
            select(UserRole.user_id)
            .where(UserRole.is_active == True)
            .distinct()
        )
        user_ids = [row[0] for row in result.fetchall()]

        if not user_ids:
            print("✓ No users with role assignments found")
            print("=" * 80 + "\n")
            return {
                "success": True,
                "users_checked": 0,
                "users_synced": 0,
                "errors": []
            }

        # Check and sync each user's role tag
        synced_count = 0
        already_correct = 0
        errors = []

        for user_id in user_ids:
            try:
                # Get user's current role tag
                result = await db.execute(
                    text("SELECT role FROM users WHERE id = :user_id"),
                    {"user_id": user_id}
                )
                current_tag = result.scalar_one_or_none()

                # Get user's primary (first) active role
                user_roles = await RBACService.get_user_roles(db, user_id)
                if not user_roles or len(user_roles) == 0:
                    continue

                expected_tag = user_roles[0].role.code

                # Only update if tag is missing or incorrect
                if current_tag != expected_tag:
                    await db.execute(
                        text("UPDATE users SET role = :role WHERE id = :user_id"),
                        {"role": expected_tag, "user_id": user_id}
                    )
                    synced_count += 1
                    print(f"  ✓ Fixed: {user_id} → '{expected_tag}'")
                else:
                    already_correct += 1

            except Exception as e:
                error_msg = f"Failed to sync user {user_id}: {str(e)}"
                errors.append(error_msg)
                print(f"  ❌ {error_msg}")

        # Commit all changes
        if synced_count > 0:
            await db.commit()

        print("=" * 80)
        if synced_count > 0:
            print(f"✅ AUTO-SYNC COMPLETE: Fixed {synced_count} role tags")
        else:
            print(f"✅ All role tags are already correct ({already_correct} users checked)")
        print("=" * 80 + "\n")

        return {
            "success": True,
            "users_checked": len(user_ids),
            "users_synced": synced_count,
            "already_correct": already_correct,
            "errors": errors
        }

    except Exception as e:
        print(f"❌ AUTO-SYNC ERROR: {str(e)}")
        print("=" * 80 + "\n")
        return {
            "success": False,
            "error": str(e),
            "users_checked": 0,
            "users_synced": 0
        }


async def initialize_rbac_on_startup(db: AsyncSession):
    """
    Initialize RBAC system on startup.
    This runs automatically - no manual intervention needed.
    """
    # Sync all role tags
    await sync_all_role_tags_on_startup(db)

    # Add more initialization tasks here if needed in the future
    # e.g., ensure default roles exist, migrate legacy data, etc.
