-- What a trade's cash entry is for: the trade itself, or the money put in to
-- pay for it. NULL for the entries that stand on their own.
ALTER TABLE cash_entries ADD COLUMN link_role TEXT CHECK (
    link_role IN ('trade', 'injection')
);

CREATE INDEX cash_entries_by_date ON cash_entries (date, id);
CREATE INDEX cash_entries_by_transaction ON cash_entries (transaction_id);
