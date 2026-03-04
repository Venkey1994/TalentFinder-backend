"""
User Column Preferences Router
RS-15: User-Level Column Preferences Management
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from typing import List
from uuid import UUID

from app.database import get_db
from app.dependencies import get_current_user
from app.models.user import User
from app.models.user_column_preference import UserColumnPreference, DEFAULT_COLUMN_CONFIGS
from app.schemas.user_column_preference import (
    ColumnPreferenceResponse,
    ColumnPreferenceUpdate,
    ColumnPreferenceBulkUpdate,
    ColumnPreferenceListResponse,
)
from app.services.audit import log_audit
from app.models.audit import AuditAction

router = APIRouter(prefix="/user-settings/column-preferences", tags=["User Column Preferences"])


@router.get("/{module}", response_model=ColumnPreferenceListResponse)
async def get_column_preferences(
    module: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get user's column preferences for a specific module.

    **RS-15: User-Level Column Preferences**
    - Returns only the current user's preferences
    - Preferences are user-specific and isolated by tenant
    - If user has no preferences, returns defaults

    **Modules**:
    - resume_scoring: Resume Scoring table columns
    - assessments: Assessment table columns (future)
    - candidates: Candidate table columns (future)
    """
    # Query user's preferences
    query = (
        select(UserColumnPreference)
        .where(
            UserColumnPreference.user_id == current_user.id,
            UserColumnPreference.module == module,
        )
        .order_by(UserColumnPreference.display_order)
    )
    result = await db.execute(query)
    preferences = result.scalars().all()

    # If user has no preferences, seed defaults
    if not preferences and module in DEFAULT_COLUMN_CONFIGS:
        await _seed_user_preferences(
            db=db,
            user_id=current_user.id,
            tenant_id=current_user.tenant_id,
            module=module,
        )
        # Re-query after seeding
        result = await db.execute(query)
        preferences = result.scalars().all()

    return ColumnPreferenceListResponse(
        module=module,
        preferences=[ColumnPreferenceResponse.model_validate(p) for p in preferences],
        total=len(preferences),
    )


@router.put("/{module}", response_model=ColumnPreferenceListResponse)
async def update_column_preferences(
    module: str,
    updates: ColumnPreferenceBulkUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Update user's column preferences for a specific module.

    **Bulk Update**:
    - Update visibility and display order for multiple columns
    - Only updates fields that are provided
    - User-specific - doesn't affect other users

    **Column-Aware Export**:
    - Changes immediately affect Excel exports
    - Hidden columns will not appear in exports
    - Display order determines column order in exports
    """
    updated_prefs = []

    for update in updates.preferences:
        # Find existing preference
        query = select(UserColumnPreference).where(
            UserColumnPreference.user_id == current_user.id,
            UserColumnPreference.module == module,
            UserColumnPreference.column_key == update.column_key,
        )
        result = await db.execute(query)
        pref = result.scalar_one_or_none()

        if not pref:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Column preference not found for column: {update.column_key}"
            )

        # Update fields
        if update.visible is not None:
            pref.visible = update.visible
        if update.display_order is not None:
            pref.display_order = update.display_order

        updated_prefs.append(pref)

    await db.commit()

    # Audit logging
    await log_audit(
        db=db,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        action=AuditAction.UPDATE,
        entity_type="user_column_preference",
        entity_id=current_user.id,
        details={
            "module": module,
            "columns_updated": [u.column_key for u in updates.preferences],
        },
        actor_role=current_user.role,
    )

    # Return updated list
    query = (
        select(UserColumnPreference)
        .where(
            UserColumnPreference.user_id == current_user.id,
            UserColumnPreference.module == module,
        )
        .order_by(UserColumnPreference.display_order)
    )
    result = await db.execute(query)
    all_prefs = result.scalars().all()

    return ColumnPreferenceListResponse(
        module=module,
        preferences=[ColumnPreferenceResponse.model_validate(p) for p in all_prefs],
        total=len(all_prefs),
    )


@router.post("/{module}/reset", response_model=ColumnPreferenceListResponse)
async def reset_column_preferences(
    module: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Reset user's column preferences to defaults.

    **Reset Action**:
    - Deletes all user's preferences for the module
    - Re-seeds with default preferences
    - Useful for reverting customizations
    """
    # Delete existing preferences
    delete_query = delete(UserColumnPreference).where(
        UserColumnPreference.user_id == current_user.id,
        UserColumnPreference.module == module,
    )
    await db.execute(delete_query)
    await db.commit()

    # Re-seed defaults
    if module in DEFAULT_COLUMN_CONFIGS:
        await _seed_user_preferences(
            db=db,
            user_id=current_user.id,
            tenant_id=current_user.tenant_id,
            module=module,
        )

    # Audit logging
    await log_audit(
        db=db,
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        action=AuditAction.UPDATE,
        entity_type="user_column_preference",
        entity_id=current_user.id,
        details={
            "module": module,
            "action": "reset_to_defaults",
        },
        actor_role=current_user.role,
    )

    # Return new preferences
    query = (
        select(UserColumnPreference)
        .where(
            UserColumnPreference.user_id == current_user.id,
            UserColumnPreference.module == module,
        )
        .order_by(UserColumnPreference.display_order)
    )
    result = await db.execute(query)
    preferences = result.scalars().all()

    return ColumnPreferenceListResponse(
        module=module,
        preferences=[ColumnPreferenceResponse.model_validate(p) for p in preferences],
        total=len(preferences),
    )


async def _seed_user_preferences(
    db: AsyncSession,
    user_id: UUID,
    tenant_id: UUID,
    module: str,
):
    """Seed default column preferences for a user"""
    if module not in DEFAULT_COLUMN_CONFIGS:
        return

    defaults = DEFAULT_COLUMN_CONFIGS[module]
    for default in defaults:
        pref = UserColumnPreference(
            user_id=user_id,
            tenant_id=tenant_id,
            module=module,
            column_key=default["column_key"],
            column_label=default["column_label"],
            visible=default["visible"],
            display_order=default["display_order"],
        )
        db.add(pref)

    await db.commit()
