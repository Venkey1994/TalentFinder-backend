"""
Tenant Middleware
Extracts tenant context from requests and validates tenant access
"""
from fastapi import Request, HTTPException, status
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from sqlalchemy import text
from typing import Optional
from uuid import UUID
import re

from app.database import AsyncSessionLocal
from app.models.tenant import TenantStatus


class TenantMiddleware(BaseHTTPMiddleware):
    """
    Middleware to extract and validate tenant context from requests.

    Tenant can be identified via:
    1. X-Tenant-ID header (UUID)
    2. X-Tenant-Subdomain header (string)
    3. Subdomain in Host header (subdomain.app.com)

    Stores tenant context in request.state.tenant
    """

    # Paths that don't require tenant context
    EXEMPT_PATHS = [
        r"^/health$",
        r"^/docs",
        r"^/redoc",
        r"^/openapi\.json$",
        r"^/api/v1/auth",
        r"^/api/v1/signup",
        r"^/api/v1/tenants/check-subdomain",
        r"^/api/v1/migrations",
        r"^/api/v1/master-data",
        r"^/api/v1/jd",
        r"^/api/v1/resumes",
        r"^/api/v1/folders",
        r"^/api/v1/ai-talent-match",
        r"^/api/v1/ai-match",
        r"^/api/v1/resume-scoring",
        r"^/api/v1/scoring",
        r"^/api/v1/assessments",
        r"^/api/v1/reports",
        r"^/api/v1/settings",
        r"^/api/v1/rbac",
        r"^/api/v1/audits",
        r"^/api/v1/users",
        r"^/api/v1/subscription",
        r"^/api/v1/usage",
        r"^/api/v1/addons",
        r"^/api/v1/support-tickets",
    ]

    async def dispatch(self, request: Request, call_next):
        # Skip OPTIONS requests (CORS preflight)
        if request.method == "OPTIONS":
            return await call_next(request)

        # Check if path is exempt
        path = request.url.path
        for exempt_pattern in self.EXEMPT_PATHS:
            if re.match(exempt_pattern, path):
                return await call_next(request)

        # Try to extract tenant identifier
        tenant_id = request.headers.get("X-Tenant-ID")
        tenant_subdomain = request.headers.get("X-Tenant-Subdomain")

        # Try to extract subdomain from Host header
        if not tenant_id and not tenant_subdomain:
            host = request.headers.get("Host", "")
            # Match pattern: subdomain.domain.com
            match = re.match(r"^([a-z0-9-]+)\.[a-z0-9-]+\.[a-z]+", host.lower())
            if match:
                potential_subdomain = match.group(1)
                # Exclude common non-tenant subdomains
                if potential_subdomain not in ["www", "api", "app", "admin"]:
                    tenant_subdomain = potential_subdomain

        # If we have a tenant identifier, validate it
        if tenant_id or tenant_subdomain:
            try:
                tenant_context = await self._get_tenant_context(tenant_id, tenant_subdomain)
                if tenant_context:
                    request.state.tenant = tenant_context
                else:
                    # Tenant not found - return 404
                    return JSONResponse(
                        status_code=status.HTTP_404_NOT_FOUND,
                        content={"detail": "Tenant not found"}
                    )
            except Exception as e:
                print(f"[MIDDLEWARE] Error getting tenant context: {e}")
                # Don't block request if tenant lookup fails for authenticated routes
                # The auth dependency will handle this
                pass

        # Continue with request
        response = await call_next(request)
        return response

    async def _get_tenant_context(self, tenant_id: Optional[str], tenant_subdomain: Optional[str]) -> Optional[dict]:
        """
        Query control plane database to get tenant context.
        """
        async with AsyncSessionLocal() as db:
            try:
                if tenant_id:
                    result = await db.execute(
                        text("""
                            SELECT id, name, subdomain, status, isolation_type,
                                   database_name, schema_name, database_host, database_port
                            FROM tenants
                            WHERE id = :tenant_id
                        """),
                        {"tenant_id": UUID(tenant_id)}
                    )
                elif tenant_subdomain:
                    result = await db.execute(
                        text("""
                            SELECT id, name, subdomain, status, isolation_type,
                                   database_name, schema_name, database_host, database_port
                            FROM tenants
                            WHERE subdomain = :subdomain
                        """),
                        {"subdomain": tenant_subdomain.lower()}
                    )
                else:
                    return None

                row = result.fetchone()
                if not row:
                    return None

                # Check tenant status
                tenant_status = row[3]
                if tenant_status not in [TenantStatus.ACTIVE.value, "ACTIVE"]:
                    return None  # Tenant not active

                return {
                    "tenant_id": row[0],
                    "tenant_name": row[1],
                    "tenant_subdomain": row[2],
                    "status": row[3],
                    "isolation_type": row[4],
                    "database_name": row[5],
                    "schema_name": row[6],
                    "database_host": row[7],
                    "database_port": row[8],
                }

            except Exception as e:
                print(f"[MIDDLEWARE] Database error: {e}")
                return None


def get_tenant_from_request(request: Request) -> Optional[dict]:
    """
    Helper function to get tenant context from request.
    Use this in route handlers.
    """
    return getattr(request.state, "tenant", None)
