-- Phase 9 (clip editor): persist per-clip style + word edits so reopening the
-- editor restores the last state. Additive, nullable (legacy rows read as NULL).
ALTER TABLE clips ADD COLUMN style_overrides_json TEXT;
ALTER TABLE clips ADD COLUMN words_override_json TEXT;