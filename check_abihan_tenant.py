#!/usr/bin/env python3
"""
Check if abihan tenant exists and its status
"""
import asyncio
from sqlalchemy import text
from app.database import AsyncSessionLocal

async def check_abihan():
    async with AsyncSessionLocal() as db:
        # Check for abihan tenant
        result = await db.execute(text("""
            SELECT id, subdomain, name, admin_email, admin_name,
                   database_name, schema_name, status, isolation_type,
                   created_at
            FROM tenants
            WHERE subdomain ILIKE '%abihan%' OR name ILIKE '%abihan%'
        """))
        tenants = result.fetchall()

        print(f"\nTenants matching 'abihan': {len(tenants)}\n")

        for tenant in tenants:
            print(f"Subdomain: {tenant.subdomain}")
            print(f"Name: {tenant.name}")
            print(f"Admin Email: {tenant.admin_email}")
            print(f"Database: {tenant.database_name}")
            print(f"Schema: {tenant.schema_name}")
            print(f"Status: {tenant.status}")
            print(f"Created: {tenant.created_at}")
            print(f"-" * 80)

        # Also check for the specific schema we used before
        result = await db.execute(text("""
            SELECT id, subdomain, name, admin_email, status
            FROM tenants
            WHERE schema_name = 'tenant_9dfb10f8_5dd4_4263_a66c_77dfe601a3ab'
        """))
        tenant_by_schema = result.fetchone()

        if tenant_by_schema:
            print(f"\nTenant with schema tenant_9dfb10f8_5dd4_4263_a66c_77dfe601a3ab:")
            print(f"Subdomain: {tenant_by_schema.subdomain}")
            print(f"Admin: {tenant_by_schema.admin_email}")
            print(f"Status: {tenant_by_schema.status}")
        else:
            print(f"\nNo tenant found with schema tenant_9dfb10f8_5dd4_4263_a66c_77dfe601a3ab")

        # List all tenants regardless of status
        result = await db.execute(text("""
            SELECT subdomain, admin_email, status, created_at
            FROM tenants
            ORDER BY created_at DESC
        """))
        all_tenants = result.fetchall()

        print(f"\n\nAll Tenants ({len(all_tenants)}):")
        print(f"{'Subdomain':<20} {'Admin Email':<35} {'Status':<10} {'Created'}")
        print(f"=" * 100)
        for t in all_tenants:
            print(f"{t.subdomain:<20} {t.admin_email:<35} {t.status:<10} {t.created_at}")

asyncio.run(check_abihan())
