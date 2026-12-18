-- Older reservations have no trustworthy origin. Preserve them with unknown scope.
ALTER TABLE pending_dispatch ADD COLUMN invocation_id TEXT;
ALTER TABLE pending_dispatch ADD COLUMN op_id TEXT;
ALTER TABLE pending_dispatch ADD COLUMN provider TEXT;
ALTER TABLE pending_dispatch ADD COLUMN usage_scope TEXT;
ALTER TABLE pending_dispatch ADD COLUMN attempt_no INTEGER;
ALTER TABLE pending_dispatch ADD COLUMN call_no INTEGER;
