-- Migration: Add unsuspended_at column to tenants table
-- Date: 2026-01-05
-- Issue: Column tenants.unsuspended_at was defined in SQLAlchemy model but missing from database

ALTER TABLE tenants ADD COLUMN IF NOT EXISTS unsuspended_at TIMESTAMP;
