-- Reset all permissions for deejan@abihan.com to FALSE
-- Then you can manually enable only the ones you want through the UI

SET search_path TO "tenant_0239aaaa_69c2_44e4_8e8d_19f2480fda7a", public;

UPDATE users
SET
    -- JD permissions
    can_create_jd = false,
    can_view_jd = false,
    can_update_jd = false,
    can_delete_jd = false,
    can_manage_jd = false,

    -- Resume permissions
    can_create_resumes = false,
    can_view_resumes = false,
    can_view_resumes_granular = false,
    can_update_resumes = false,
    can_delete_resumes = false,
    can_upload_resumes = false,

    -- User permissions
    can_create_users = false,
    can_view_users = false,
    can_update_users = false,
    can_delete_users = false,
    can_manage_users = false,

    -- Internal DB permissions
    can_view_internal_db = false,
    can_create_internal_db = false,
    can_update_internal_db = false,
    can_delete_internal_db = false,
    can_access_internal_db = false,

    -- Assessment permissions
    can_create_assessments = false,
    can_view_assessments = false,
    can_update_assessments = false,
    can_delete_assessments = false,

    -- Analytics permissions
    can_view_analytics = false,
    can_view_analytics_granular = false,
    can_export_analytics = false,

    -- Settings permissions
    can_view_settings = false,
    can_update_settings = false,
    can_delete_settings = false,
    can_manage_settings = false,

    -- Role permissions
    can_view_roles = false,
    can_create_roles = false,
    can_update_roles = false,
    can_delete_roles = false,
    can_manage_roles = false,

    -- Billing permissions
    can_view_billing = false,
    can_view_billing_granular = false,
    can_update_billing = false,
    can_manage_billing = false,

    -- Invoice permissions
    can_view_invoices = false,
    can_view_invoices_granular = false,
    can_create_invoices = false,
    can_update_invoices = false,
    can_delete_invoices = false,

    -- Usage permissions
    can_view_usage = false,
    can_view_usage_granular = false,
    can_manage_usage = false
WHERE email = 'deejan@abihan.com';

-- Verify the reset
SELECT email, role, can_view_jd, can_update_jd, can_delete_jd
FROM users
WHERE email = 'deejan@abihan.com';
