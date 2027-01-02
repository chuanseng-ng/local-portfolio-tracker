-- Markets are the owner's to add, rename, order, hide and remove. Each has a
-- name of its own, shown on tabs and rows; its code never changes.

ALTER TABLE markets ADD COLUMN label TEXT NOT NULL DEFAULT '';
ALTER TABLE markets ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0
    CHECK (hidden IN (0, 1));

-- The names the pages showed until now.
UPDATE markets SET label = CASE code WHEN 'GBP' THEN 'UK' ELSE code END;

CREATE UNIQUE INDEX markets_by_label ON markets (label COLLATE NOCASE);
