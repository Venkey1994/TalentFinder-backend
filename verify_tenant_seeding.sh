#!/bin/bash
# Quick verification script for tenant RBAC seeding
# Usage: ./verify_tenant_seeding.sh

echo "================================================"
echo "Checking RBAC Seeding for Tenant: abihan"
echo "Tenant ID: aff4c262-0d9d-40b7-a5f9-354a6f76f09c"
echo "================================================"
echo ""

# First, find the tenant details
echo "Step 1: Finding tenant details..."
psql -U postgres -d talentflow_landlord -c "
SELECT
    subdomain,
    database_name,
    schema_name,
    isolation_type,
    status
FROM tenants
WHERE subdomain = 'abihan'
   OR id::text LIKE '%aff4c262%';
"

echo ""
echo "Step 2: Checking RBAC data in tenant schema..."
echo ""

# Try common schema patterns
TENANT_DB="talentflow_trail"
SCHEMA_NAME="abihan"

echo "Connecting to database: $TENANT_DB"
echo "Using schema: $SCHEMA_NAME"
echo ""

psql -U postgres -d "$TENANT_DB" << EOF
SET search_path TO $SCHEMA_NAME, public;

-- Quick count check
SELECT
    'Permissions' as table_name,
    COUNT(*) as count,
    CASE WHEN COUNT(*) >= 24 THEN '✓ OK' ELSE '✗ MISSING' END as status
FROM permissions
UNION ALL
SELECT 'Roles', COUNT(*), CASE WHEN COUNT(*) = 4 THEN '✓ OK' ELSE '✗ MISSING' END
FROM roles
UNION ALL
SELECT 'Role Permissions', COUNT(*), CASE WHEN COUNT(*) >= 40 THEN '✓ OK' ELSE '✗ MISSING' END
FROM role_permissions
UNION ALL
SELECT 'Users', COUNT(*), CASE WHEN COUNT(*) >= 1 THEN '✓ OK' ELSE '✗ MISSING' END
FROM users
UNION ALL
SELECT 'User Roles', COUNT(*), CASE WHEN COUNT(*) >= 1 THEN '✓ OK' ELSE '✗ MISSING' END
FROM user_roles;

EOF

echo ""
echo "================================================"
echo "If all show ✗ MISSING: RBAC was NOT seeded"
echo "If permissions/roles show ✓ OK: RBAC WAS seeded"
echo "================================================"
