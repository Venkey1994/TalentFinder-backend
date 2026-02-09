-- Migration: Add embedding columns to job_descriptions table
-- These columns store JD vector embeddings for AI Talent Match reuse
-- Embeddings are cached to avoid regeneration when JD content hasn't changed

-- Embedding vector stored as JSONB (array of floats)
-- Model: bge-small-en-v1.5, Dimension: 384
ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS embedding JSONB;

-- Embedding model metadata (for tracking and future model upgrades)
ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS embedding_model_name VARCHAR(100) DEFAULT 'bge-small-en-v1.5';
ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS embedding_model_version VARCHAR(20) DEFAULT '1.5';
ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS embedding_created_at TIMESTAMP;

-- Hash of the text used to generate embedding (for cache invalidation)
ALTER TABLE job_descriptions ADD COLUMN IF NOT EXISTS embedding_text_hash VARCHAR(64);

-- ============================================================
-- INDEXES for efficient JD embedding retrieval
-- ============================================================

-- Index on text hash for quick cache validation lookup
CREATE INDEX IF NOT EXISTS idx_job_descriptions_embedding_text_hash ON job_descriptions(embedding_text_hash);

-- Index on tenant_id for tenant-scoped queries
CREATE INDEX IF NOT EXISTS idx_job_descriptions_tenant_id ON job_descriptions(tenant_id);

-- Composite index on (id, tenant_id) for efficient JD retrieval by ID within tenant
CREATE INDEX IF NOT EXISTS idx_job_descriptions_id_tenant ON job_descriptions(id, tenant_id);

-- Index on status for filtering published JDs during AI Talent Match
CREATE INDEX IF NOT EXISTS idx_job_descriptions_status ON job_descriptions(status);
