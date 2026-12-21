CREATE INDEX CONCURRENTLY flowguard_active_order ON events(rowid)
WHERE status IN ('pending', 'processing');
