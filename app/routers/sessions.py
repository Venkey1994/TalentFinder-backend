"""
Sessions Router
Handles user session management (active sessions, revocation)
"""
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy import text
from datetime import datetime
from typing import Optional, List
from pydantic import BaseModel
from uuid import UUID

from app.dependencies import get_current_user, CurrentUser
from app.tenant_db import TenantDatabaseManager

router = APIRouter()


# ========================================================================
# Pydantic Models
# ========================================================================

class SessionResponse(BaseModel):
    """Session response"""
    id: UUID
    device_info: Optional[str] = None
    ip_address: Optional[str] = None
    location: Optional[str] = None
    last_active_at: Optional[datetime] = None
    is_current: bool = False
    created_at: Optional[datetime] = None


class SessionListResponse(BaseModel):
    """Session list response"""
    sessions: List[SessionResponse]
    total: int


# ========================================================================
# Helper Functions
# ========================================================================

async def ensure_user_sessions_table(tenant_db):
    """Create user_sessions table if it doesn't exist (schema-aware)"""
    # Use CREATE TABLE IF NOT EXISTS - this is schema-aware when search_path is set
    create_sql = text("""
        CREATE TABLE IF NOT EXISTS user_sessions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL,
            refresh_token VARCHAR(512),
            is_valid BOOLEAN DEFAULT true,
            device_info VARCHAR(255),
            ip_address VARCHAR(50),
            location VARCHAR(255),
            user_agent TEXT,
            is_current BOOLEAN DEFAULT false,
            last_active_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            expires_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    try:
        await tenant_db.execute(create_sql)
        await tenant_db.commit()
    except Exception as e:
        print(f"[SESSION] Table creation (might already exist): {e}")


def parse_user_agent(user_agent: str) -> str:
    """Parse user agent string to extract device info"""
    if not user_agent:
        return "Unknown Device"

    device = "Unknown"
    browser = "Unknown"
    os_info = "Unknown"

    # Detect browser
    if "Chrome" in user_agent and "Edg" not in user_agent:
        browser = "Chrome"
    elif "Firefox" in user_agent:
        browser = "Firefox"
    elif "Safari" in user_agent and "Chrome" not in user_agent:
        browser = "Safari"
    elif "Edg" in user_agent:
        browser = "Edge"
    elif "MSIE" in user_agent or "Trident" in user_agent:
        browser = "Internet Explorer"

    # Detect OS
    if "Windows" in user_agent:
        os_info = "Windows"
    elif "Mac OS X" in user_agent or "Macintosh" in user_agent:
        os_info = "macOS"
    elif "Linux" in user_agent:
        os_info = "Linux"
    elif "Android" in user_agent:
        os_info = "Android"
        device = "Mobile"
    elif "iPhone" in user_agent or "iPad" in user_agent:
        os_info = "iOS"
        device = "Mobile" if "iPhone" in user_agent else "Tablet"

    if device == "Unknown":
        device = "Desktop"

    return f"{browser} on {os_info}"


# ========================================================================
# Session Endpoints
# ========================================================================

@router.get("", response_model=SessionListResponse)
async def get_sessions(
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Get all active sessions for current user"""
    # Determine isolation type
    isolation_type = current_user.isolation_type
    if not isolation_type:
        isolation_type = "SCHEMA" if (current_user.schema_name and current_user.schema_name != 'public') else "DATABASE"

    print(f"[SESSION] Getting sessions for user {current_user.id}, db: {current_user.database_name}, schema: {current_user.schema_name}, isolation: {isolation_type}")

    if not current_user.database_name:
        # Return empty list for users without tenant DB
        print("[SESSION] No database_name configured, returning empty")
        return SessionListResponse(sessions=[], total=0)

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=isolation_type
        ) as tenant_db:
            await ensure_user_sessions_table(tenant_db)

            # Cast user_id to string for consistent comparison
            user_id_str = str(current_user.id)
            print(f"[SESSION] Querying sessions for user_id: {user_id_str}")

            sql = text("""
                SELECT id, device_info, ip_address, location,
                       COALESCE(last_active_at, created_at) as last_active_at,
                       refresh_token, created_at
                FROM user_sessions
                WHERE user_id = :user_id AND is_valid = true
                ORDER BY created_at DESC
            """)
            result = await tenant_db.execute(sql, {"user_id": user_id_str})
            rows = result.fetchall()
            print(f"[SESSION] Found {len(rows)} sessions")

            sessions = []
            is_first = True  # The most recent session (first in DESC order) is the current one
            for row in rows:
                sessions.append(SessionResponse(
                    id=row[0],
                    device_info=row[1] or "Unknown Device",
                    ip_address=row[2],
                    location=row[3] or "Unknown Location",
                    last_active_at=row[4],
                    is_current=is_first,  # Only the most recent session is current
                    created_at=row[6],
                ))
                is_first = False

            return SessionListResponse(sessions=sessions, total=len(sessions))

    except Exception as e:
        print(f"[SESSION] Error getting sessions: {e}")
        import traceback
        traceback.print_exc()
        return SessionListResponse(sessions=[], total=0)


@router.delete("/other")
async def revoke_other_sessions(
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Revoke all sessions except the current one (most recent)"""
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    # Determine isolation type
    isolation_type = current_user.isolation_type
    if not isolation_type:
        isolation_type = "SCHEMA" if (current_user.schema_name and current_user.schema_name != 'public') else "DATABASE"

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=isolation_type
        ) as tenant_db:
            # Keep only the most recent session (current), revoke all others
            # First, get the ID of the most recent session
            get_current_sql = text("""
                SELECT id FROM user_sessions
                WHERE user_id = :user_id AND is_valid = true
                ORDER BY created_at DESC
                LIMIT 1
            """)
            result = await tenant_db.execute(get_current_sql, {"user_id": current_user.id})
            current_session = result.fetchone()

            if current_session:
                # Revoke all sessions except the most recent one
                sql = text("""
                    UPDATE user_sessions
                    SET is_valid = false
                    WHERE user_id = :user_id
                      AND is_valid = true
                      AND id != :current_session_id
                """)
                await tenant_db.execute(sql, {
                    "user_id": current_user.id,
                    "current_session_id": current_session[0]
                })
                await tenant_db.commit()
                print(f"[SESSION] Revoked all other sessions for user {current_user.id}, kept session {current_session[0]}")

            return {"message": "All other sessions have been revoked"}

    except Exception as e:
        print(f"[DEBUG] Error revoking other sessions: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to revoke sessions: {str(e)}"
        )


@router.delete("/{session_id}")
async def revoke_session(
    session_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Revoke a specific session"""
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    # Determine isolation type
    isolation_type = current_user.isolation_type
    if not isolation_type:
        isolation_type = "SCHEMA" if (current_user.schema_name and current_user.schema_name != 'public') else "DATABASE"

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=isolation_type
        ) as tenant_db:
            sql = text("""
                UPDATE user_sessions
                SET is_valid = false
                WHERE id = :session_id AND user_id = :user_id
                RETURNING id
            """)
            result = await tenant_db.execute(sql, {
                "session_id": session_id,
                "user_id": current_user.id
            })
            row = result.fetchone()
            await tenant_db.commit()

            if not row:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Session not found"
                )

            return {"message": "Session revoked successfully"}

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error revoking session: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to revoke session: {str(e)}"
        )
