-- Keyword (full-text) search over chunks, used together with vector search ("hybrid" retrieval).
-- A generated column: Postgres fills it for existing rows too, so no re-ingest is needed.
ALTER TABLE chunks
    ADD COLUMN IF NOT EXISTS tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED;
CREATE INDEX IF NOT EXISTS idx_chunks_tsv ON chunks USING gin (tsv);
