-- Batch 10a (multi-segment clips): a candidate clip may be the cut & join of
-- several source-time ranges (e.g. moment 1 + moment 3), not just one span.
-- JSON array of {"start_s", "end_s"}; NULL means the legacy single span
-- [start_s, end_s]. Additive, nullable (legacy rows read as NULL).
ALTER TABLE clips ADD COLUMN segments_json TEXT;
