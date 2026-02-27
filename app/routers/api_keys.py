"""
API Keys Router
Handles API key management for tenant access
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from datetime import datetime
from app.utils.tz import tz_now
from typing import Optional, List
from pydantic import BaseModel
from uuid import UUID
import secrets
import hashlib

from app.dependencies import get_current_user, CurrentUser
from app.tenant_db import TenantDatabaseManager

router = APIRouter()


# ========================================================================
# Pydantic Models
# ========================================================================

class ApiKeyCreate(BaseModel):
    """API key create request"""
    name: str
    expires_in_days: Optional[int] = None  # None = never expires


class ApiKeyResponse(BaseModel):
    """API key response (without full key)"""
    id: UUID
    name: str
    key_prefix: str
    status: str
    last_used_at: Optional[datetime] = None
    created_by: Optional[UUID] = None
    expires_at: Optional[datetime] = None
    created_at: Optional[datetime] = None


class ApiKeyCreateResponse(BaseModel):
    """API key create response (includes full key - only shown once)"""
    id: UUID
    name: str
    key: str  # Full key - only returned on creation
    key_prefix: str
    status: str
    expires_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    message: str


class ApiKeyListResponse(BaseModel):
    """API key list response"""
    api_keys: List[ApiKeyResponse]
    total: int


# ========================================================================
# Helper Functions
# ========================================================================

async def ensure_api_keys_table(tenant_db):
    """Create api_keys table if it doesn't exist"""
    create_sql = text("""
        CREATE TABLE IF NOT EXISTS api_keys (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            name VARCHAR(255) NOT NULL,
            key_hash VARCHAR(255) NOT NULL,
            key_prefix VARCHAR(20) NOT NULL,
            status VARCHAR(20) DEFAULT 'active',
            last_used_at TIMESTAMP,
            created_by UUID,
            expires_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    await tenant_db.execute(create_sql)

    # Create index if not exists
    try:
        await tenant_db.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_api_keys_tenant_id ON api_keys (tenant_id)"
        ))
    except Exception:
        pass

    await tenant_db.commit()


def generate_api_key() -> tuple[str, str, str]:
    """
    Generate a new API key.
    Returns (full_key, key_hash, key_prefix)
    """
    # Generate 32 bytes of random data
    random_bytes = secrets.token_bytes(32)
    # Create the full key with prefix
    full_key = f"tf_live_{secrets.token_urlsafe(32)}"
    # Hash the key for storage
    key_hash = hashlib.sha256(full_key.encode()).hexdigest()
    # Extract prefix for display
    key_prefix = full_key[:12] + "..."

    return full_key, key_hash, key_prefix


# ========================================================================
# API Key Endpoints
# ========================================================================

@router.get("", response_model=ApiKeyListResponse)
async def list_api_keys(
    current_user: CurrentUser = Depends(get_current_user),
):
    """List all API keys for the tenant"""
    if not current_user.database_name:
        return ApiKeyListResponse(api_keys=[], total=0)

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            await ensure_api_keys_table(tenant_db)

            sql = text("""
                SELECT id, name, key_prefix, status, last_used_at,
                       created_by, expires_at, created_at
                FROM api_keys
                WHERE tenant_id = :tenant_id AND status = 'active'
                ORDER BY created_at DESC
            """)
            result = await tenant_db.execute(sql, {"tenant_id": current_user.tenant_id})
            rows = result.fetchall()

            api_keys = [
                ApiKeyResponse(
                    id=row[0],
                    name=row[1],
                    key_prefix=row[2],
                    status=row[3],
                    last_used_at=row[4],
                    created_by=row[5],
                    expires_at=row[6],
                    created_at=row[7],
                )
                for row in rows
            ]

            return ApiKeyListResponse(api_keys=api_keys, total=len(api_keys))

    except Exception as e:
        print(f"[DEBUG] Error listing API keys: {e}")
        return ApiKeyListResponse(api_keys=[], total=0)


@router.post("", response_model=ApiKeyCreateResponse)
async def create_api_key(
    key_data: ApiKeyCreate,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Create a new API key"""
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    # Check permission - only admins can create API keys
    if not current_user.is_tenant_admin and current_user.role.lower() not in ['admin', 'tenant_admin']:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can create API keys"
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            await ensure_api_keys_table(tenant_db)

            # Generate new API key
            full_key, key_hash, key_prefix = generate_api_key()

            # Calculate expiry date if specified
            expires_at = None
            if key_data.expires_in_days:
                from datetime import timedelta
                expires_at = tz_now() + timedelta(days=key_data.expires_in_days)

            # Insert the key
            sql = text("""
                INSERT INTO api_keys (tenant_id, name, key_hash, key_prefix, created_by, expires_at)
                VALUES (:tenant_id, :name, :key_hash, :key_prefix, :created_by, :expires_at)
                RETURNING id, name, key_prefix, status, expires_at, created_at
            """)
            result = await tenant_db.execute(sql, {
                "tenant_id": current_user.tenant_id,
                "name": key_data.name,
                "key_hash": key_hash,
                "key_prefix": key_prefix,
                "created_by": current_user.id,
                "expires_at": expires_at,
            })
            row = result.fetchone()
            await tenant_db.commit()

            if row:
                return ApiKeyCreateResponse(
                    id=row[0],
                    name=row[1],
                    key=full_key,  # Only time we return the full key!
                    key_prefix=row[2],
                    status=row[3],
                    expires_at=row[4],
                    created_at=row[5],
                    message="API key created successfully. Save this key now - you won't be able to see it again!"
                )

            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to create API key"
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error creating API key: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create API key: {str(e)}"
        )


@router.delete("/{key_id}")
async def delete_api_key(
    key_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Delete (revoke) an API key"""
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    # Check permission
    if not current_user.is_tenant_admin and current_user.role.lower() not in ['admin', 'tenant_admin']:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can delete API keys"
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            sql = text("""
                UPDATE api_keys
                SET status = 'revoked'
                WHERE id = :key_id AND tenant_id = :tenant_id
                RETURNING id
            """)
            result = await tenant_db.execute(sql, {
                "key_id": key_id,
                "tenant_id": current_user.tenant_id
            })
            row = result.fetchone()
            await tenant_db.commit()

            if not row:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="API key not found"
                )

            return {"message": "API key deleted successfully"}

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error deleting API key: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete API key: {str(e)}"
        )


@router.post("/{key_id}/regenerate", response_model=ApiKeyCreateResponse)
async def regenerate_api_key(
    key_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Regenerate an API key (revokes old key and creates new one with same name)"""
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    # Check permission
    if not current_user.is_tenant_admin and current_user.role.lower() not in ['admin', 'tenant_admin']:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can regenerate API keys"
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            # Get the old key's name and expiry
            get_sql = text("""
                SELECT name, expires_at FROM api_keys
                WHERE id = :key_id AND tenant_id = :tenant_id AND status = 'active'
            """)
            result = await tenant_db.execute(get_sql, {
                "key_id": key_id,
                "tenant_id": current_user.tenant_id
            })
            old_key = result.fetchone()

            if not old_key:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="API key not found"
                )

            # Revoke the old key
            revoke_sql = text("""
                UPDATE api_keys
                SET status = 'revoked'
                WHERE id = :key_id
            """)
            await tenant_db.execute(revoke_sql, {"key_id": key_id})

            # Generate new key
            full_key, key_hash, key_prefix = generate_api_key()

            # Create new key with same name
            insert_sql = text("""
                INSERT INTO api_keys (tenant_id, name, key_hash, key_prefix, created_by, expires_at)
                VALUES (:tenant_id, :name, :key_hash, :key_prefix, :created_by, :expires_at)
                RETURNING id, name, key_prefix, status, expires_at, created_at
            """)
            result = await tenant_db.execute(insert_sql, {
                "tenant_id": current_user.tenant_id,
                "name": old_key[0],
                "key_hash": key_hash,
                "key_prefix": key_prefix,
                "created_by": current_user.id,
                "expires_at": old_key[1],
            })
            row = result.fetchone()
            await tenant_db.commit()

            if row:
                return ApiKeyCreateResponse(
                    id=row[0],
                    name=row[1],
                    key=full_key,
                    key_prefix=row[2],
                    status=row[3],
                    expires_at=row[4],
                    created_at=row[5],
                    message="API key regenerated successfully. Save this key now - you won't be able to see it again!"
                )

            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to regenerate API key"
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error regenerating API key: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to regenerate API key: {str(e)}"
        )
