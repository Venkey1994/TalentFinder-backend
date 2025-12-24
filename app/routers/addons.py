"""
Addons Router
Proxies requests to the external TalentFlow API for addons data.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from typing import Optional, List, Any
import httpx
import os

from app.dependencies import get_current_user, CurrentUser

router = APIRouter()

# External API configuration
EXTERNAL_API_URL = os.getenv("EXTERNAL_API_URL", "https://talentflowapi.mo.vc/api/v1")


async def proxy_to_external_api(
    method: str,
    endpoint: str,
    token: str = None,
    params: dict = None,
    json_data: dict = None,
) -> Any:
    """
    Proxy request to external TalentFlow API.
    """
    url = f"{EXTERNAL_API_URL}{endpoint}"
    headers = {
        "Content-Type": "application/json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            if method == "GET":
                response = await client.get(url, headers=headers, params=params)
            elif method == "POST":
                response = await client.post(url, headers=headers, json=json_data or {})
            elif method == "PUT":
                response = await client.put(url, headers=headers, json=json_data or {})
            elif method == "DELETE":
                response = await client.delete(url, headers=headers)
            else:
                raise HTTPException(status_code=400, detail=f"Unsupported method: {method}")

            if response.status_code >= 400:
                print(f"[External API] Error {response.status_code}: {response.text}")
                raise HTTPException(
                    status_code=response.status_code,
                    detail=response.json() if response.text else "External API error"
                )

            return response.json() if response.text else {}

    except httpx.RequestError as e:
        print(f"[External API] Request error: {e}")
        raise HTTPException(status_code=503, detail=f"External API unavailable: {str(e)}")
    except Exception as e:
        if isinstance(e, HTTPException):
            raise
        print(f"[External API] Unexpected error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/free-trial")
async def get_free_trial_settings():
    """
    Get free trial settings from external API.
    Returns trial days, features, and what's included.
    """
    result = await proxy_to_external_api(
        method="GET",
        endpoint="/public/settings/free-trial",
    )

    return result


@router.get("/plan-settings")
async def get_plan_settings():
    """
    Get plan settings from external API.
    Returns yearly discount percentage and database per tenant monthly price.
    """
    result = await proxy_to_external_api(
        method="GET",
        endpoint="/admin/settings/plan-settings",
    )

    return result


@router.get("")
async def list_addons(
    request: Request,
    active_only: bool = Query(False, description="Filter to only active addons"),
    public_only: bool = Query(False, description="Filter to only public addons"),
):
    """
    List all available addons from external API.
    """
    # Get token from request if available
    auth_header = request.headers.get("Authorization", "")
    token = auth_header.replace("Bearer ", "") if auth_header.startswith("Bearer ") else None

    params = {
        "active_only": str(active_only).lower(),
        "public_only": str(public_only).lower(),
    }

    result = await proxy_to_external_api(
        method="GET",
        endpoint="/addons",
        token=token,
        params=params,
    )

    return result


@router.get("/{addon_id}")
async def get_addon(
    addon_id: str,
    request: Request,
):
    """
    Get a specific addon by ID from external API.
    """
    auth_header = request.headers.get("Authorization", "")
    token = auth_header.replace("Bearer ", "") if auth_header.startswith("Bearer ") else None

    result = await proxy_to_external_api(
        method="GET",
        endpoint=f"/addons/{addon_id}",
        token=token,
    )

    return result
