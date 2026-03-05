"""
AI Usage — proxy endpoint so the tenant dashboard can show AI token/cost data.

The actual data lives on the Control Plane; we just forward the request
with the authenticated tenant's ID.
"""

from fastapi import APIRouter, Depends, HTTPException
import httpx

from app.config import settings
from app.dependencies import CurrentUser, get_current_user

router = APIRouter()


@router.get("/summary")
async def get_ai_usage_summary(
    current_user: CurrentUser = Depends(get_current_user),
):
    """Return AI usage summary for the current tenant (proxied from CP)."""
    if not settings.ADMIN_API_URL:
        raise HTTPException(status_code=503, detail="Control Plane URL not configured")

    base = settings.ADMIN_API_URL.rstrip("/")
    url = f"{base}/external/ai-usage/{current_user.tenant_id}/summary"

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url)
            if resp.status_code >= 400:
                raise HTTPException(status_code=resp.status_code, detail=resp.text)
            return resp.json()
    except httpx.RequestError as exc:
        raise HTTPException(status_code=502, detail=f"Could not reach Control Plane: {exc}")
