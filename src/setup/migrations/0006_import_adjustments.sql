-- What an import changed or left out, by the owner's rules for awkward rows.

ALTER TABLE import_runs ADD COLUMN adjustments TEXT NOT NULL DEFAULT '[]'; -- JSON
