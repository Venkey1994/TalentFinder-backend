import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings

async def assign_admin_role_to_all_users(tenant_schema: str):
    tenant_url = f"postgresql+asyncpg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/talentflow_trail"
    engine = create_async_engine(tenant_url, echo=False)

    async with engine.begin() as conn:
        await conn.execute(text(f'SET search_path TO {tenant_schema}, public'))
        
        # Get admin role
        result = await conn.execute(text("""
            SELECT id, code, name FROM roles WHERE code = 'admin'
        """))
        admin_role = result.fetchone()
        
        if not admin_role:
            print("❌ Admin role not found!")
            return
        
        print(f"✓ Found admin role: {admin_role.name} (ID: {admin_role.id})")
        
        # Get all users
        result = await conn.execute(text("""
            SELECT id, email FROM users WHERE is_active = TRUE
        """))
        users = result.fetchall()
        
        print(f"\nAssigning admin role to {len(users)} users...")
        
        for user in users:
            # Check if user already has admin role
            result = await conn.execute(text("""
                SELECT id FROM user_roles
                WHERE user_id = :user_id AND role_id = :role_id
            """), {"user_id": user.id, "role_id": admin_role.id})
            existing = result.fetchone()
            
            if existing:
                print(f"  ✓ {user.email:40s} - already has admin role")
            else:
                # Assign admin role
                await conn.execute(text("""
                    INSERT INTO user_roles (user_id, role_id, is_active)
                    VALUES (:user_id, :role_id, TRUE)
                """), {"user_id": user.id, "role_id": admin_role.id})
                print(f"  ✅ {user.email:40s} - admin role assigned!")
        
        print("\n✅ Done! All users now have admin role.")
    
    await engine.dispose()

asyncio.run(assign_admin_role_to_all_users("tenant_e7ebab9a_37e6_4191_bd59_a2496a20da37"))
