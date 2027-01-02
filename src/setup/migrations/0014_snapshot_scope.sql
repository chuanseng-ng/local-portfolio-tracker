-- What a row's cost and value count: 'all' is holdings, other holdings and
-- cash; 'holdings' is a row from before the app added the other two. NULL is
-- not yet worked out, which is done when the app starts.
ALTER TABLE snapshots ADD COLUMN scope TEXT CHECK (scope IN ('all', 'holdings'));
