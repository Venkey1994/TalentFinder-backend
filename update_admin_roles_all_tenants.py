#!/usr/bin/env python3
"""
Update all users with role='admin' to role='tenant_admin' across all tenants.
This ensures consistency and proper permission handling.
"""
import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings
from app.database import AsyncSessionLocal

async def update_admin_roles_in_all_tenants():
    print("\n" + "="*80)
    print("UPDATING ALL 'admin' ROLES TO 'tenant_admin' ACROSS ALL TENANTS")
    print("="*80 + "\n")
    
    # Get all active tenants
    async with AsyncSessionLocal() as db:
        result = await db.execute(text("""
            SELECT id, subdomain, database_name, schema_name
            FROM tenants
            WHERE status = 'ACTIVE'
            ORDER BY created_at ASC
        """))
        tenants = result.fetchall()
    
    print(f"Found {len(tenants)} active tenants\n")
    
    total_updated = 0
    total_already_correct = 0
    errors = 0
    
    for i, tenant in enumerate(tenants, 1):
        print(f"[{i}/{len(tenants)}] Processing: {tenant.subdomain}")
        print(f"     Database: {tenant.database_name}.{tenant.schema_name or 'public'}")
        
        try:
            # Connect to tenant database
            tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{tenant.database_name}"
            engine = create_async_engine(tenant_url, echo=False)
            
            async with engine.begin() as conn:
                # Set search path if schema isolation
                if tenant.schema_name:
                    await conn.execute(text(f'SET search_path TO {tenant.schema_name}, public'))
                
                # Count users with role='admin'
                result = await conn.execute(text("""
                    SELECT COUNT(*) FROM users WHERE role = 'admin'
                """))
                admin_count = result.scalar()
                
                if admin_count > 0:
                    # Update all admin roles to tenant_admin
                    result = await conn.execute(text("""
                        UPDATE users 
                        SET role = 'tenant_admin'
                        WHERE role = 'admin'
                        RETURNING email
                    """))
                    updated_users = result.fetchall()
                    
                    print(f"     ✅ Updated {len(updated_users)} user(s):")
                    for user in updated_users:
                        print(f"        - {user.email}")
                    
                    total_updated += len(updated_users)
                else:
                    # Check if there are already tenant_admin users
                    result = await conn.execute(text("""
                        SELECT COUNT(*) FROM users WHERE role = 'tenant_admin'
                    """))
                    tenant_admin_count = result.scalar()
                    
                    if tenant_admin_count > 0:
                        print(f"     ✓ Already correct ({tenant_admin_count} tenant_admin user(s))")
                        total_already_correct += tenant_admin_count
                    else:
                        print(f"     ⚠️  No admin or tenant_admin users found")
            
            await engine.dispose()
            print()
            
        except Exception as e:
            print(f"     ❌ Error: {e}\n")
            errors += 1
    
    # Summary
    print("="*80)
    print("MIGRATION SUMMARY")
    print("="*80)
    print(f"Total tenants processed: {len(tenants)}")
    print(f"  ✅ Users updated: {total_updated}")
    print(f"  ✓  Already correct: {total_already_correct}")
    print(f"  ❌ Errors: {errors}")
    print("="*80)
    
    if total_updated > 0:
        print(f"\n🎉 Successfully updated {total_updated} user(s) to tenant_admin!")
        print(f"   Users will have full access after their next login.")
    
    if errors > 0:
        print(f"\n⚠️  {errors} tenant(s) had errors during migration.")

if __name__ == "__main__":
    asyncio.run(update_admin_roles_in_all_tenants())
