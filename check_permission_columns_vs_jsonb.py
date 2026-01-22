"""
Check the difference between permissions JSONB column and boolean permission columns
"""
import asyncio
import asyncpg
import os
import json
from dotenv import load_dotenv

load_dotenv()

DATABASE_HOST = os.getenv('DATABASE_HOST', '143.1.1.66')
DATABASE_PORT = int(os.getenv('DATABASE_PORT', 5432))
DATABASE_USER = os.getenv('DATABASE_USER', 'talentflow')
DATABASE_PASSWORD = os.getenv('DATABASE_PASSWORD', 'test1234')


async def main():
    conn = await asyncpg.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD,
        database='talentflow_trail'
    )

    schema_name = 'tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a'
    await conn.execute(f'SET search_path TO "{schema_name}", public')

    print("=" * 80)
    print("CHECKING PERMISSIONS JSONB vs BOOLEAN COLUMNS")
    print("=" * 80)

    # Get all users
    users = await conn.fetch("""
        SELECT id, email, full_name,
               permissions,
               can_create_jd, can_view_jd, can_update_jd, can_delete_jd,
               can_create_resumes, can_view_resumes, can_update_resumes, can_delete_resumes
        FROM users
        ORDER BY email
    """)

    for user in users:
        print(f"\n{'-' * 80}")
        print(f"User: {user['email']} ({user['full_name']})")
        print(f"{'-' * 80}")

        # Parse permissions JSONB
        perms_jsonb = user['permissions'] or {}
        if isinstance(perms_jsonb, str):
            perms_jsonb = json.loads(perms_jsonb)

        print("\nPermissions JSONB column:")
        print(f"  can_create_jd: {perms_jsonb.get('can_create_jd', 'NOT SET')}")
        print(f"  can_view_jd: {perms_jsonb.get('can_view_jd', 'NOT SET')}")
        print(f"  can_update_jd: {perms_jsonb.get('can_update_jd', 'NOT SET')}")
        print(f"  can_delete_jd: {perms_jsonb.get('can_delete_jd', 'NOT SET')}")
        print(f"  can_view_resumes: {perms_jsonb.get('can_view_resumes', 'NOT SET')}")

        print("\nBoolean columns (what we're syncing):")
        print(f"  can_create_jd: {user['can_create_jd']}")
        print(f"  can_view_jd: {user['can_view_jd']}")
        print(f"  can_update_jd: {user['can_update_jd']}")
        print(f"  can_delete_jd: {user['can_delete_jd']}")
        print(f"  can_view_resumes: {user['can_view_resumes']}")

        # Check for mismatches
        mismatches = []
        for key in ['can_create_jd', 'can_view_jd', 'can_update_jd', 'can_delete_jd', 'can_view_resumes']:
            jsonb_value = perms_jsonb.get(key, False)
            column_value = user[key]
            if jsonb_value != column_value:
                mismatches.append(f"{key}: JSONB={jsonb_value}, Column={column_value}")

        if mismatches:
            print("\n⚠️  MISMATCHES FOUND:")
            for m in mismatches:
                print(f"  ❌ {m}")
        else:
            print("\n✅ Permissions JSONB matches boolean columns")

        print("\n🔍 LOGIN USES: permissions JSONB column (the old way)")
        print("🔍 UPDATE SYNCS: boolean columns (the new way)")
        print("\n❌ PROBLEM: Login reads JSONB, but we're updating boolean columns!")

    await conn.close()

    print("\n" + "=" * 80)
    print("SOLUTION: Update login code to read from boolean columns instead of JSONB")
    print("=" * 80)


if __name__ == "__main__":
    asyncio.run(main())
