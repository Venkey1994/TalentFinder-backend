"""
Fix missing user_display_id for tenant_admin users across all existing tenants.

Issue: When a tenant is created via signup, the tenant_admin user is copied to the
tenant's users table without a user_display_id. New users after that get US-002,
US-003 etc., but the tenant_admin stays NULL.

Fix: Set user_display_id = 'US-001' for any tenant_admin user where it is NULL.
"""
import asyncio
import asyncpg
import os
from dotenv import load_dotenv

load_dotenv()

DATABASE_HOST = os.getenv('DATABASE_HOST', '143.1.1.66')
DATABASE_PORT = int(os.getenv('DATABASE_PORT', 5432))
DATABASE_USER = os.getenv('DATABASE_USER', 'talentflow')
DATABASE_PASSWORD = os.getenv('DATABASE_PASSWORD', 'test1234')
LANDLORD_DB = os.getenv('DATABASE_NAME', 'talentflow_landlord_stg')


async def fix_tenant_admin_display_id(tenant_name: str, database_name: str, schema_name: str, tenant_id: str) -> bool:
    try:
        conn = await asyncpg.connect(
            host=DATABASE_HOST,
            port=DATABASE_PORT,
            user=DATABASE_USER,
            password=DATABASE_PASSWORD,
            database=database_name,
        )

        await conn.execute(f'SET search_path TO "{schema_name}", public')

        # Check if user_display_id column exists (older tenants may predate the migration)
        col_exists = await conn.fetchval("""
            SELECT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = $1
                  AND table_name   = 'users'
                  AND column_name  = 'user_display_id'
            )
        """, schema_name)

        if not col_exists:
            print(f'  [{tenant_name}] SKIP — user_display_id column does not exist yet')
            await conn.close()
            return True

        # Find tenant_admin users with NULL user_display_id
        rows = await conn.fetch("""
            SELECT id, email FROM users
            WHERE role = 'tenant_admin'
              AND (user_display_id IS NULL OR user_display_id = '')
        """)

        if not rows:
            print(f'  [{tenant_name}] OK — tenant_admin already has user_display_id')
            await conn.close()
            return True

        for row in rows:
            # Check if US-001 is already taken by another user
            taken = await conn.fetchval("""
                SELECT EXISTS (
                    SELECT 1 FROM users
                    WHERE user_display_id = 'US-001'
                      AND id != $1
                )
            """, row['id'])

            if taken:
                # US-001 is already assigned to someone else — find the next available ID
                max_seq = await conn.fetchval("""
                    SELECT MAX(CAST(SUBSTRING(user_display_id FROM 4) AS INTEGER))
                    FROM users
                    WHERE user_display_id ~ '^US-[0-9]+$'
                """)
                next_id = f"US-{(max_seq or 0) + 1:03d}"
                await conn.execute("""
                    UPDATE users SET user_display_id = $1 WHERE id = $2
                """, next_id, row['id'])
                print(f'  [{tenant_name}] FIXED — {row["email"]} assigned {next_id} (US-001 was taken)')
            else:
                next_id = 'US-001'
                await conn.execute("""
                    UPDATE users SET user_display_id = 'US-001' WHERE id = $1
                """, row['id'])
                print(f'  [{tenant_name}] FIXED — {row["email"]} assigned US-001')

            # Sync entity_display_id_sequences so the next user gets US-002 (not another US-001)
            assigned_seq = int(next_id.split('-')[1])
            try:
                await conn.execute("""
                    CREATE TABLE IF NOT EXISTS entity_display_id_sequences (
                        tenant_id UUID        NOT NULL,
                        prefix    VARCHAR(20) NOT NULL,
                        last_seq  INTEGER     NOT NULL DEFAULT 1,
                        PRIMARY KEY (tenant_id, prefix)
                    )
                """)
                await conn.execute("""
                    INSERT INTO entity_display_id_sequences (tenant_id, prefix, last_seq)
                    VALUES ($1::uuid, 'US', $2)
                    ON CONFLICT (tenant_id, prefix) DO UPDATE
                        SET last_seq = GREATEST(entity_display_id_sequences.last_seq, $2)
                """, tenant_id, assigned_seq)
                print(f'  [{tenant_name}] SYNCED — entity_display_id_sequences.last_seq set to {assigned_seq}')
            except Exception as seq_err:
                print(f'  [{tenant_name}] WARNING — could not sync sequences table: {seq_err}')

        await conn.close()
        return True

    except Exception as e:
        print(f'  [{tenant_name}] ERROR — {e}')
        return False


async def main():
    landlord_conn = await asyncpg.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD,
        database=LANDLORD_DB,
    )

    print(f'Connected to landlord database: {LANDLORD_DB}')

    tenants = await landlord_conn.fetch("""
        SELECT id, name, database_name, schema_name, subdomain, status
        FROM tenants
        WHERE status NOT IN ('DELETED')
          AND database_name IS NOT NULL
          AND schema_name IS NOT NULL
        ORDER BY created_at ASC
    """)

    await landlord_conn.close()

    if not tenants:
        print('No tenants found.')
        return

    print(f'Found {len(tenants)} tenants:\n')
    for t in tenants:
        print(f'  - {t["name"]} ({t["subdomain"]}) [{t["status"]}]')

    print('\n' + '='*60)
    print('Fixing tenant_admin user_display_id...')
    print('='*60 + '\n')

    success_count = 0
    fail_count = 0

    for tenant in tenants:
        success = await fix_tenant_admin_display_id(
            tenant['name'],
            tenant['database_name'],
            tenant['schema_name'],
            str(tenant['id']),
        )
        if success:
            success_count += 1
        else:
            fail_count += 1

    print('\n' + '='*60)
    print('Summary:')
    print(f'  OK/FIXED : {success_count}')
    print(f'  FAILED   : {fail_count}')
    print('='*60)


if __name__ == '__main__':
    asyncio.run(main())
