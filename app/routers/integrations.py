"""
Integrations Router
Handles third-party integration management
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from datetime import datetime
from typing import Optional, List, Dict, Any
from pydantic import BaseModel
from uuid import UUID

from app.dependencies import get_current_user, CurrentUser
from app.tenant_db import TenantDatabaseManager
from app.models.integration import DEFAULT_INTEGRATIONS

router = APIRouter()


# ========================================================================
# Pydantic Models
# ========================================================================

class IntegrationResponse(BaseModel):
    """Integration response"""
    id: UUID
    integration_type: str
    name: str
    description: Optional[str] = None
    icon: Optional[str] = None
    category: Optional[str] = None
    is_connected: bool = False
    config: Dict[str, Any] = {}
    connected_at: Optional[datetime] = None
    connected_by: Optional[UUID] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class IntegrationListResponse(BaseModel):
    """Integration list response"""
    integrations: List[IntegrationResponse]
    total: int


class IntegrationConfigUpdate(BaseModel):
    """Integration config update request"""
    config: Dict[str, Any]


class IntegrationConnectRequest(BaseModel):
    """Integration connect request"""
    config: Optional[Dict[str, Any]] = None


# ========================================================================
# Helper Functions
# ========================================================================

async def ensure_integrations_table(tenant_db):
    """Create integrations table if it doesn't exist"""
    create_sql = text("""
        CREATE TABLE IF NOT EXISTS integrations (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            integration_type VARCHAR(50) NOT NULL,
            name VARCHAR(100) NOT NULL,
            description TEXT,
            icon VARCHAR(50),
            category VARCHAR(50),
            is_connected BOOLEAN DEFAULT false,
            config JSONB DEFAULT '{}',
            connected_at TIMESTAMP,
            connected_by UUID,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(tenant_id, integration_type)
        )
    """)
    await tenant_db.execute(create_sql)
    await tenant_db.commit()


async def seed_default_integrations(tenant_db, tenant_id: UUID):
    """Seed default integrations for tenant"""
    for integration in DEFAULT_INTEGRATIONS:
        sql = text("""
            INSERT INTO integrations (tenant_id, integration_type, name, description, icon, category)
            VALUES (:tenant_id, :integration_type, :name, :description, :icon, :category)
            ON CONFLICT (tenant_id, integration_type) DO NOTHING
        """)
        await tenant_db.execute(sql, {
            "tenant_id": tenant_id,
            "integration_type": integration['integration_type'],
            "name": integration['name'],
            "description": integration['description'],
            "icon": integration['icon'],
            "category": integration['category'],
        })
    await tenant_db.commit()


# ========================================================================
# Integration Endpoints
# ========================================================================

@router.get("", response_model=IntegrationListResponse)
async def list_integrations(
    category: Optional[str] = None,
    current_user: CurrentUser = Depends(get_current_user),
):
    """List all available integrations for the tenant"""
    if not current_user.database_name:
        # Return default integrations for users without tenant DB
        default_list = [
            IntegrationResponse(
                id=UUID('00000000-0000-0000-0000-000000000000'),
                integration_type=i['integration_type'],
                name=i['name'],
                description=i['description'],
                icon=i['icon'],
                category=i['category'],
                is_connected=False,
            )
            for i in DEFAULT_INTEGRATIONS
        ]
        return IntegrationListResponse(integrations=default_list, total=len(default_list))

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            await ensure_integrations_table(tenant_db)
            await seed_default_integrations(tenant_db, current_user.tenant_id)

            # Build query with optional category filter
            if category and category.lower() != 'all':
                sql = text("""
                    SELECT id, integration_type, name, description, icon, category,
                           is_connected, config, connected_at, connected_by,
                           created_at, updated_at
                    FROM integrations
                    WHERE tenant_id = :tenant_id AND category = :category
                    ORDER BY name
                """)
                result = await tenant_db.execute(sql, {
                    "tenant_id": current_user.tenant_id,
                    "category": category
                })
            else:
                sql = text("""
                    SELECT id, integration_type, name, description, icon, category,
                           is_connected, config, connected_at, connected_by,
                           created_at, updated_at
                    FROM integrations
                    WHERE tenant_id = :tenant_id
                    ORDER BY name
                """)
                result = await tenant_db.execute(sql, {"tenant_id": current_user.tenant_id})

            rows = result.fetchall()

            integrations = [
                IntegrationResponse(
                    id=row[0],
                    integration_type=row[1],
                    name=row[2],
                    description=row[3],
                    icon=row[4],
                    category=row[5],
                    is_connected=row[6],
                    config=row[7] or {},
                    connected_at=row[8],
                    connected_by=row[9],
                    created_at=row[10],
                    updated_at=row[11],
                )
                for row in rows
            ]

            return IntegrationListResponse(integrations=integrations, total=len(integrations))

    except Exception as e:
        print(f"[DEBUG] Error listing integrations: {e}")
        return IntegrationListResponse(integrations=[], total=0)


@router.post("/{integration_type}/connect", response_model=IntegrationResponse)
async def connect_integration(
    integration_type: str,
    request: IntegrationConnectRequest = IntegrationConnectRequest(),
    current_user: CurrentUser = Depends(get_current_user),
):
    """Connect an integration"""
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    # Check permission - only admins can manage integrations
    if not current_user.is_tenant_admin and current_user.role.lower() not in ['admin', 'tenant_admin']:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can manage integrations"
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            await ensure_integrations_table(tenant_db)
            await seed_default_integrations(tenant_db, current_user.tenant_id)

            # Update integration to connected
            sql = text("""
                UPDATE integrations
                SET is_connected = true,
                    config = COALESCE(:config, config),
                    connected_at = CURRENT_TIMESTAMP,
                    connected_by = :connected_by,
                    updated_at = CURRENT_TIMESTAMP
                WHERE tenant_id = :tenant_id AND integration_type = :integration_type
                RETURNING id, integration_type, name, description, icon, category,
                          is_connected, config, connected_at, connected_by,
                          created_at, updated_at
            """)
            result = await tenant_db.execute(sql, {
                "tenant_id": current_user.tenant_id,
                "integration_type": integration_type,
                "config": request.config if request.config else None,
                "connected_by": current_user.id,
            })
            row = result.fetchone()
            await tenant_db.commit()

            if row:
                return IntegrationResponse(
                    id=row[0],
                    integration_type=row[1],
                    name=row[2],
                    description=row[3],
                    icon=row[4],
                    category=row[5],
                    is_connected=row[6],
                    config=row[7] or {},
                    connected_at=row[8],
                    connected_by=row[9],
                    created_at=row[10],
                    updated_at=row[11],
                )

            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Integration '{integration_type}' not found"
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error connecting integration: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to connect integration: {str(e)}"
        )


@router.delete("/{integration_type}/disconnect")
async def disconnect_integration(
    integration_type: str,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Disconnect an integration"""
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    # Check permission
    if not current_user.is_tenant_admin and current_user.role.lower() not in ['admin', 'tenant_admin']:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can manage integrations"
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
                UPDATE integrations
                SET is_connected = false,
                    config = '{}',
                    connected_at = NULL,
                    connected_by = NULL,
                    updated_at = CURRENT_TIMESTAMP
                WHERE tenant_id = :tenant_id AND integration_type = :integration_type
                RETURNING id
            """)
            result = await tenant_db.execute(sql, {
                "tenant_id": current_user.tenant_id,
                "integration_type": integration_type
            })
            row = result.fetchone()
            await tenant_db.commit()

            if not row:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Integration '{integration_type}' not found"
                )

            return {"message": f"Integration '{integration_type}' disconnected successfully"}

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error disconnecting integration: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to disconnect integration: {str(e)}"
        )


@router.put("/{integration_type}/config", response_model=IntegrationResponse)
async def update_integration_config(
    integration_type: str,
    config_data: IntegrationConfigUpdate,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Update integration configuration"""
    if not current_user.database_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No tenant database configured"
        )

    # Check permission
    if not current_user.is_tenant_admin and current_user.role.lower() not in ['admin', 'tenant_admin']:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can manage integrations"
        )

    try:
        async with TenantDatabaseManager.get_tenant_session_with_schema(
            database_name=current_user.database_name,
            schema_name=current_user.schema_name,
            database_host=current_user.database_host,
            database_port=current_user.database_port,
            isolation_type=current_user.isolation_type or "SCHEMA"
        ) as tenant_db:
            import json

            sql = text("""
                UPDATE integrations
                SET config = :config,
                    updated_at = CURRENT_TIMESTAMP
                WHERE tenant_id = :tenant_id AND integration_type = :integration_type
                RETURNING id, integration_type, name, description, icon, category,
                          is_connected, config, connected_at, connected_by,
                          created_at, updated_at
            """)
            result = await tenant_db.execute(sql, {
                "tenant_id": current_user.tenant_id,
                "integration_type": integration_type,
                "config": json.dumps(config_data.config),
            })
            row = result.fetchone()
            await tenant_db.commit()

            if row:
                return IntegrationResponse(
                    id=row[0],
                    integration_type=row[1],
                    name=row[2],
                    description=row[3],
                    icon=row[4],
                    category=row[5],
                    is_connected=row[6],
                    config=row[7] or {},
                    connected_at=row[8],
                    connected_by=row[9],
                    created_at=row[10],
                    updated_at=row[11],
                )

            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Integration '{integration_type}' not found"
            )

    except HTTPException:
        raise
    except Exception as e:
        print(f"[DEBUG] Error updating integration config: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update integration config: {str(e)}"
        )
