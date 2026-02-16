-- Add view permission columns to all tenant schemas
-- This adds can_view_scoring and can_view_ai_match columns

-- talentflow_shared schemas
ALTER TABLE tenant_25036783_d5ea_47cd_a561_42721ff365ae.users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE;
ALTER TABLE tenant_25036783_d5ea_47cd_a561_42721ff365ae.users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE;
UPDATE tenant_25036783_d5ea_47cd_a561_42721ff365ae.users SET can_view_scoring = true, can_view_ai_match = true WHERE role = 'tenant_admin';
UPDATE tenant_25036783_d5ea_47cd_a561_42721ff365ae.users SET can_view_scoring = true WHERE can_run_scoring = true;
UPDATE tenant_25036783_d5ea_47cd_a561_42721ff365ae.users SET can_view_ai_match = true WHERE can_run_ai_match = true;

ALTER TABLE tenant_40dd93e4_e193_4826_9a2a_710f6c4aa532.users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE;
ALTER TABLE tenant_40dd93e4_e193_4826_9a2a_710f6c4aa532.users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE;
UPDATE tenant_40dd93e4_e193_4826_9a2a_710f6c4aa532.users SET can_view_scoring = true, can_view_ai_match = true WHERE role = 'tenant_admin';
UPDATE tenant_40dd93e4_e193_4826_9a2a_710f6c4aa532.users SET can_view_scoring = true WHERE can_run_scoring = true;
UPDATE tenant_40dd93e4_e193_4826_9a2a_710f6c4aa532.users SET can_view_ai_match = true WHERE can_run_ai_match = true;

ALTER TABLE tenant_5ddb1e32_2ee4_46cf_af40_10c687813c6c.users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE;
ALTER TABLE tenant_5ddb1e32_2ee4_46cf_af40_10c687813c6c.users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE;
UPDATE tenant_5ddb1e32_2ee4_46cf_af40_10c687813c6c.users SET can_view_scoring = true, can_view_ai_match = true WHERE role = 'tenant_admin';
UPDATE tenant_5ddb1e32_2ee4_46cf_af40_10c687813c6c.users SET can_view_scoring = true WHERE can_run_scoring = true;
UPDATE tenant_5ddb1e32_2ee4_46cf_af40_10c687813c6c.users SET can_view_ai_match = true WHERE can_run_ai_match = true;

ALTER TABLE tenant_9246a6f6_8209_465f_84b1_9fb817a46b10.users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE;
ALTER TABLE tenant_9246a6f6_8209_465f_84b1_9fb817a46b10.users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE;
UPDATE tenant_9246a6f6_8209_465f_84b1_9fb817a46b10.users SET can_view_scoring = true, can_view_ai_match = true WHERE role = 'tenant_admin';
UPDATE tenant_9246a6f6_8209_465f_84b1_9fb817a46b10.users SET can_view_scoring = true WHERE can_run_scoring = true;
UPDATE tenant_9246a6f6_8209_465f_84b1_9fb817a46b10.users SET can_view_ai_match = true WHERE can_run_ai_match = true;

ALTER TABLE tenant_c939628c_b489_429d_8319_c6c259656539.users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE;
ALTER TABLE tenant_c939628c_b489_429d_8319_c6c259656539.users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE;
UPDATE tenant_c939628c_b489_429d_8319_c6c259656539.users SET can_view_scoring = true, can_view_ai_match = true WHERE role = 'tenant_admin';
UPDATE tenant_c939628c_b489_429d_8319_c6c259656539.users SET can_view_scoring = true WHERE can_run_scoring = true;
UPDATE tenant_c939628c_b489_429d_8319_c6c259656539.users SET can_view_ai_match = true WHERE can_run_ai_match = true;

-- talentflow_trail schemas
ALTER TABLE tenant_14d2c191_6b6a_425f_abd8_caa2455b9c99.users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE;
ALTER TABLE tenant_14d2c191_6b6a_425f_abd8_caa2455b9c99.users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE;
UPDATE tenant_14d2c191_6b6a_425f_abd8_caa2455b9c99.users SET can_view_scoring = true, can_view_ai_match = true WHERE role = 'tenant_admin';
UPDATE tenant_14d2c191_6b6a_425f_abd8_caa2455b9c99.users SET can_view_scoring = true WHERE can_run_scoring = true;
UPDATE tenant_14d2c191_6b6a_425f_abd8_caa2455b9c99.users SET can_view_ai_match = true WHERE can_run_ai_match = true;

ALTER TABLE tenant_25036783_d5ea_47cd_a561_42721ff365ae.users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE;
ALTER TABLE tenant_25036783_d5ea_47cd_a561_42721ff365ae.users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE;
UPDATE tenant_25036783_d5ea_47cd_a561_42721ff365ae.users SET can_view_scoring = true, can_view_ai_match = true WHERE role = 'tenant_admin';
UPDATE tenant_25036783_d5ea_47cd_a561_42721ff365ae.users SET can_view_scoring = true WHERE can_run_scoring = true;
UPDATE tenant_25036783_d5ea_47cd_a561_42721ff365ae.users SET can_view_ai_match = true WHERE can_run_ai_match = true;

ALTER TABLE tenant_3ea73028_a54e_4f59_b5c1_3a11d1a86ef7.users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE;
ALTER TABLE tenant_3ea73028_a54e_4f59_b5c1_3a11d1a86ef7.users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE;
UPDATE tenant_3ea73028_a54e_4f59_b5c1_3a11d1a86ef7.users SET can_view_scoring = true, can_view_ai_match = true WHERE role = 'tenant_admin';
UPDATE tenant_3ea73028_a54e_4f59_b5c1_3a11d1a86ef7.users SET can_view_scoring = true WHERE can_run_scoring = true;
UPDATE tenant_3ea73028_a54e_4f59_b5c1_3a11d1a86ef7.users SET can_view_ai_match = true WHERE can_run_ai_match = true;

ALTER TABLE tenant_3f4a02a6_f51b_41aa_b691_9cd481e224d0.users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE;
ALTER TABLE tenant_3f4a02a6_f51b_41aa_b691_9cd481e224d0.users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE;
UPDATE tenant_3f4a02a6_f51b_41aa_b691_9cd481e224d0.users SET can_view_scoring = true, can_view_ai_match = true WHERE role = 'tenant_admin';
UPDATE tenant_3f4a02a6_f51b_41aa_b691_9cd481e224d0.users SET can_view_scoring = true WHERE can_run_scoring = true;
UPDATE tenant_3f4a02a6_f51b_41aa_b691_9cd481e224d0.users SET can_view_ai_match = true WHERE can_run_ai_match = true;

ALTER TABLE tenant_4cc5a2f2_b81b_4d15_b15d_3396c574d9f9.users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE;
ALTER TABLE tenant_4cc5a2f2_b81b_4d15_b15d_3396c574d9f9.users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE;
UPDATE tenant_4cc5a2f2_b81b_4d15_b15d_3396c574d9f9.users SET can_view_scoring = true, can_view_ai_match = true WHERE role = 'tenant_admin';
UPDATE tenant_4cc5a2f2_b81b_4d15_b15d_3396c574d9f9.users SET can_view_scoring = true WHERE can_run_scoring = true;
UPDATE tenant_4cc5a2f2_b81b_4d15_b15d_3396c574d9f9.users SET can_view_ai_match = true WHERE can_run_ai_match = true;

ALTER TABLE tenant_6935b278_a3c1_4dc2_baaa_c5fd2e293600.users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE;
ALTER TABLE tenant_6935b278_a3c1_4dc2_baaa_c5fd2e293600.users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE;
UPDATE tenant_6935b278_a3c1_4dc2_baaa_c5fd2e293600.users SET can_view_scoring = true, can_view_ai_match = true WHERE role = 'tenant_admin';
UPDATE tenant_6935b278_a3c1_4dc2_baaa_c5fd2e293600.users SET can_view_scoring = true WHERE can_run_scoring = true;
UPDATE tenant_6935b278_a3c1_4dc2_baaa_c5fd2e293600.users SET can_view_ai_match = true WHERE can_run_ai_match = true;

ALTER TABLE tenant_729f79b0_0452_4def_b8c6_821a86922932.users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE;
ALTER TABLE tenant_729f79b0_0452_4def_b8c6_821a86922932.users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE;
UPDATE tenant_729f79b0_0452_4def_b8c6_821a86922932.users SET can_view_scoring = true, can_view_ai_match = true WHERE role = 'tenant_admin';
UPDATE tenant_729f79b0_0452_4def_b8c6_821a86922932.users SET can_view_scoring = true WHERE can_run_scoring = true;
UPDATE tenant_729f79b0_0452_4def_b8c6_821a86922932.users SET can_view_ai_match = true WHERE can_run_ai_match = true;

ALTER TABLE tenant_84c5f56c_329b_40d0_a18f_cb508941f877.users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE;
ALTER TABLE tenant_84c5f56c_329b_40d0_a18f_cb508941f877.users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE;
UPDATE tenant_84c5f56c_329b_40d0_a18f_cb508941f877.users SET can_view_scoring = true, can_view_ai_match = true WHERE role = 'tenant_admin';
UPDATE tenant_84c5f56c_329b_40d0_a18f_cb508941f877.users SET can_view_scoring = true WHERE can_run_scoring = true;
UPDATE tenant_84c5f56c_329b_40d0_a18f_cb508941f877.users SET can_view_ai_match = true WHERE can_run_ai_match = true;

ALTER TABLE tenant_bfe21ba5_048d_41ca_bb67_23878e83ff88.users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE;
ALTER TABLE tenant_bfe21ba5_048d_41ca_bb67_23878e83ff88.users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE;
UPDATE tenant_bfe21ba5_048d_41ca_bb67_23878e83ff88.users SET can_view_scoring = true, can_view_ai_match = true WHERE role = 'tenant_admin';
UPDATE tenant_bfe21ba5_048d_41ca_bb67_23878e83ff88.users SET can_view_scoring = true WHERE can_run_scoring = true;
UPDATE tenant_bfe21ba5_048d_41ca_bb67_23878e83ff88.users SET can_view_ai_match = true WHERE can_run_ai_match = true;

ALTER TABLE tenant_c939628c_b489_429d_8319_c6c259656539.users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE;
ALTER TABLE tenant_c939628c_b489_429d_8319_c6c259656539.users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE;
UPDATE tenant_c939628c_b489_429d_8319_c6c259656539.users SET can_view_scoring = true, can_view_ai_match = true WHERE role = 'tenant_admin';
UPDATE tenant_c939628c_b489_429d_8319_c6c259656539.users SET can_view_scoring = true WHERE can_run_scoring = true;
UPDATE tenant_c939628c_b489_429d_8319_c6c259656539.users SET can_view_ai_match = true WHERE can_run_ai_match = true;

ALTER TABLE tenant_ced3c072_908d_452b_af53_b0f2738b0ae6.users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE;
ALTER TABLE tenant_ced3c072_908d_452b_af53_b0f2738b0ae6.users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE;
UPDATE tenant_ced3c072_908d_452b_af53_b0f2738b0ae6.users SET can_view_scoring = true, can_view_ai_match = true WHERE role = 'tenant_admin';
UPDATE tenant_ced3c072_908d_452b_af53_b0f2738b0ae6.users SET can_view_scoring = true WHERE can_run_scoring = true;
UPDATE tenant_ced3c072_908d_452b_af53_b0f2738b0ae6.users SET can_view_ai_match = true WHERE can_run_ai_match = true;

ALTER TABLE tenant_dbbf131c_2152_4c33_851d_05b3c38dd247.users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE;
ALTER TABLE tenant_dbbf131c_2152_4c33_851d_05b3c38dd247.users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE;
UPDATE tenant_dbbf131c_2152_4c33_851d_05b3c38dd247.users SET can_view_scoring = true, can_view_ai_match = true WHERE role = 'tenant_admin';
UPDATE tenant_dbbf131c_2152_4c33_851d_05b3c38dd247.users SET can_view_scoring = true WHERE can_run_scoring = true;
UPDATE tenant_dbbf131c_2152_4c33_851d_05b3c38dd247.users SET can_view_ai_match = true WHERE can_run_ai_match = true;

ALTER TABLE tenant_f6d9387b_6ea4_448c_b5cd_c633d094938b.users ADD COLUMN IF NOT EXISTS can_view_scoring BOOLEAN DEFAULT FALSE;
ALTER TABLE tenant_f6d9387b_6ea4_448c_b5cd_c633d094938b.users ADD COLUMN IF NOT EXISTS can_view_ai_match BOOLEAN DEFAULT FALSE;
UPDATE tenant_f6d9387b_6ea4_448c_b5cd_c633d094938b.users SET can_view_scoring = true, can_view_ai_match = true WHERE role = 'tenant_admin';
UPDATE tenant_f6d9387b_6ea4_448c_b5cd_c633d094938b.users SET can_view_scoring = true WHERE can_run_scoring = true;
UPDATE tenant_f6d9387b_6ea4_448c_b5cd_c633d094938b.users SET can_view_ai_match = true WHERE can_run_ai_match = true;
