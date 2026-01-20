-- RBAC Verification SQL Script
-- Run this after creating a new tenant to verify RBAC seeding

-- ============================================
-- USAGE:
-- 1. Connect to tenant database:
--    psql -U your_user -d tenant_SUBDOMAIN
-- 2. Set search path:
--    SET search_path TO SCHEMA_NAME, public;
-- 3. Run this script:
--    \i verify_rbac.sql
-- ============================================

\echo '================================================'
\echo 'RBAC Verification Report'
\echo '================================================'
\echo ''

-- Show current search path
\echo 'Current search_path:'
SHOW search_path;
\echo ''

-- Count tables
\echo '================================================'
\echo 'Table Counts'
\echo '================================================'
SELECT
    'Permissions' as table_name,
    COUNT(*) as row_count,
    CASE WHEN COUNT(*) >= 24 THEN '✓ OK' ELSE '✗ MISSING' END as status
FROM permissions
UNION ALL
SELECT
    'Roles',
    COUNT(*),
    CASE WHEN COUNT(*) = 4 THEN '✓ OK' ELSE '✗ MISSING' END
FROM roles
UNION ALL
SELECT
    'Role Permissions',
    COUNT(*),
    CASE WHEN COUNT(*) >= 40 THEN '✓ OK' ELSE '✗ MISSING' END
FROM role_permissions
UNION ALL
SELECT
    'Users',
    COUNT(*),
    CASE WHEN COUNT(*) >= 1 THEN '✓ OK' ELSE '✗ MISSING' END
FROM users
UNION ALL
SELECT
    'User Roles',
    COUNT(*),
    CASE WHEN COUNT(*) >= 1 THEN '✓ OK' ELSE '✗ MISSING' END
FROM user_roles;

\echo ''
\echo '================================================'
\echo 'Roles Detail'
\echo '================================================'
SELECT
    code,
    name,
    is_system,
    is_default,
    priority,
    CASE
        WHEN parent_role_id IS NULL THEN 'None'
        ELSE (SELECT code FROM roles r2 WHERE r2.id = roles.parent_role_id)
    END as parent_role
FROM roles
ORDER BY priority DESC;

\echo ''
\echo '================================================'
\echo 'Permissions by Module'
\echo '================================================'
SELECT
    module,
    COUNT(*) as permission_count,
    STRING_AGG(action, ', ' ORDER BY action) as actions
FROM permissions
GROUP BY module
ORDER BY module;

\echo ''
\echo '================================================'
\echo 'Role-Permission Mappings'
\echo '================================================'
SELECT
    r.code as role,
    r.name,
    COUNT(rp.permission_id) as permission_count,
    CASE
        WHEN r.code = 'admin' AND COUNT(rp.permission_id) >= 24 THEN '✓ OK'
        WHEN r.code = 'recruiter' AND COUNT(rp.permission_id) >= 13 THEN '✓ OK'
        WHEN r.code = 'billing_manager' AND COUNT(rp.permission_id) >= 3 THEN '✓ OK'
        WHEN r.code = 'viewer' AND COUNT(rp.permission_id) >= 3 THEN '✓ OK'
        ELSE '✗ INCOMPLETE'
    END as status
FROM roles r
LEFT JOIN role_permissions rp ON r.id = rp.role_id
GROUP BY r.code, r.name
ORDER BY COUNT(rp.permission_id) DESC;

\echo ''
\echo '================================================'
\echo 'Admin User Check'
\echo '================================================'
SELECT
    u.email,
    u.full_name,
    u.is_active,
    r.code as role_code,
    r.name as role_name,
    CASE
        WHEN r.code = 'admin' THEN '✓ OK'
        ELSE '✗ WRONG ROLE'
    END as status
FROM users u
LEFT JOIN user_roles ur ON u.id = ur.user_id
LEFT JOIN roles r ON ur.role_id = r.id
WHERE u.email LIKE '%admin%'
   OR u.id IN (SELECT user_id FROM user_roles WHERE role_id IN (SELECT id FROM roles WHERE code = 'admin'));

\echo ''
\echo '================================================'
\echo 'Admin Permissions Sample (first 10)'
\echo '================================================'
SELECT
    p.code,
    p.name,
    p.module
FROM permissions p
WHERE p.id IN (
    SELECT rp.permission_id
    FROM role_permissions rp
    JOIN roles r ON rp.role_id = r.id
    WHERE r.code = 'admin'
)
ORDER BY p.module, p.code
LIMIT 10;

\echo ''
\echo '================================================'
\echo 'Summary'
\echo '================================================'
\echo 'Expected:'
\echo '  - Permissions: 24+'
\echo '  - Roles: 4 (admin, recruiter, billing_manager, viewer)'
\echo '  - Role Permissions: 40+'
\echo '  - Admin user with admin role'
\echo '  - Admin has all permissions'
\echo ''
\echo 'If any checks show ✗, RBAC seeding is incomplete!'
\echo '================================================'
