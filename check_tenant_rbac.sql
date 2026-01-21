-- Quick RBAC Verification for New Tenant
-- Run this to check if RBAC data was seeded for tenant: abihan
-- Tenant ID: aff4c262-0d9d-40b7-a5f9-354a6f76f09c

-- First, find the correct schema name
SELECT
    id,
    subdomain,
    database_name,
    schema_name,
    isolation_type,
    status
FROM tenants
WHERE subdomain = 'abihan'
   OR id::text LIKE '%aff4c262%';

-- Based on the output above, set the search path
-- If schema_name is 'abihan', use:
SET search_path TO abihan, public;

-- OR if it's a UUID-based schema name like 'tenant_aff4c262_0d9d_40b7_a5f9_354a6f76f09c', use:
-- SET search_path TO tenant_aff4c262_0d9d_40b7_a5f9_354a6f76f09c, public;

-- Check RBAC data
\echo '================================================'
\echo 'RBAC Data Check for Tenant: abihan'
\echo '================================================'
\echo ''

\echo 'Permissions Count:'
SELECT COUNT(*) as permission_count FROM permissions;
\echo 'Expected: 24+'
\echo ''

\echo 'Roles Count:'
SELECT COUNT(*) as roles_count FROM roles;
\echo 'Expected: 4'
\echo ''

\echo 'Role Permissions Count:'
SELECT COUNT(*) as role_permissions_count FROM role_permissions;
\echo 'Expected: 40+'
\echo ''

\echo 'Users Count:'
SELECT COUNT(*) as users_count FROM users;
\echo 'Expected: 1+ (admin user)'
\echo ''

\echo 'User Roles Count:'
SELECT COUNT(*) as user_roles_count FROM user_roles;
\echo 'Expected: 1+ (admin with admin role)'
\echo ''

\echo '================================================'
\echo 'Detailed Results'
\echo '================================================'
\echo ''

\echo 'Roles Detail:'
SELECT
    code,
    name,
    is_system,
    is_default,
    priority
FROM roles
ORDER BY priority DESC;
\echo ''

\echo 'Admin User and Role:'
SELECT
    u.email,
    u.full_name,
    r.code as role_code,
    r.name as role_name
FROM users u
LEFT JOIN user_roles ur ON u.id = ur.user_id
LEFT JOIN roles r ON ur.role_id = r.id
WHERE u.email LIKE '%abis%' OR u.email LIKE '%admin%';
\echo ''

\echo '================================================'
\echo 'Interpretation:'
\echo '- If all counts are 0: RBAC was NOT seeded'
\echo '- If permissions = 24+, roles = 4: RBAC WAS seeded successfully'
\echo '================================================'
