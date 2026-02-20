"""
Sync new permission boolean columns to JSONB permissions column
Adds can_view_scoring and can_view_ai_match to all users' permissions JSONB
"""
import asyncio
from sqlalchemy import create_engine, text
from app.config import settings

# Databases with tenant schemas
DATABASES_WITH_SCHEMAS = ['talentflow_shared', 'talentflow_trail']

# Databases that are dedicated tenants
TENANT_DATABASES = [
    'bion_tenant_3ea73028_a54e_4f59_b5c1_3a11d1a86ef7',
    'bion_tenant_ced3c072_908d_452b_af53_b0f2738b0ae6',
]

def sync_permissions_for_database(database_name, schema_name=None):
    """Sync permissions JSONB column with boolean columns"""
    # Build database URL
    if schema_name:
        # Schema-based tenant
        db_url = settings.get_tenant_database_url(database_name, sync=True)
        table_name = f'"{schema_name}".users'
        tenant_label = f"{database_name}.{schema_name}"
    else:
        # Database-based tenant
        db_url = settings.get_tenant_database_url(database_name, sync=True)
        table_name = 'users'
        tenant_label = database_name

    engine = create_engine(db_url)

    try:
        with engine.connect() as conn:
            # Update all users to add the new permission keys from boolean columns
            result = conn.execute(text(f"""
                UPDATE {table_name}
                SET permissions = permissions ||
                    jsonb_build_object(
                        'can_view_scoring', can_view_scoring,
                        'can_view_ai_match', can_view_ai_match
                    )
                WHERE NOT (permissions ? 'can_view_scoring' AND permissions ? 'can_view_ai_match')
            """))

            updated_count = result.rowcount
            conn.commit()

            if updated_count > 0:
                print(f"✅ {tenant_label}: Updated {updated_count} user(s)")
            else:
                print(f"⏭️  {tenant_label}: Already synced (0 updates)")

            return updated_count

    except Exception as e:
        print(f"❌ {tenant_label}: Error - {e}")
        return 0
    finally:
        engine.dispose()

def main():
    print("="*60)
    print("SYNC PERMISSIONS JSONB - ADD NEW VIEW PERMISSIONS")
    print("="*60)

    total_updated = 0

    # Process schema-based tenants
    for database_name in DATABASES_WITH_SCHEMAS:
        print(f"\n📦 Processing {database_name}...")

        # Get all tenant schemas in this database
        db_url = settings.get_tenant_database_url(database_name, sync=True)
        engine = create_engine(db_url)

        try:
            with engine.connect() as conn:
                result = conn.execute(text("""
                    SELECT schema_name
                    FROM information_schema.schemata
                    WHERE schema_name LIKE 'tenant_%'
                    ORDER BY schema_name
                """))
                schemas = [row[0] for row in result]
        finally:
            engine.dispose()

        print(f"   Found {len(schemas)} tenant schema(s)")

        for schema_name in schemas:
            count = sync_permissions_for_database(database_name, schema_name)
            total_updated += count

    # Process database-based tenants
    print(f"\n📦 Processing dedicated tenant databases...")
    for database_name in TENANT_DATABASES:
        count = sync_permissions_for_database(database_name)
        total_updated += count

    # Summary
    print("\n" + "="*60)
    print("SYNC COMPLETE")
    print("="*60)
    print(f"Total users updated: {total_updated}")
    print("="*60)

if __name__ == "__main__":
    main()
