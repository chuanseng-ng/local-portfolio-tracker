-- Whether an instrument is listed on an exchange, and what an entry under
-- other holdings is. Files 0010 and 0011 belong to other changes; migrations
-- are recorded by name, so the order they arrive in does not matter.

ALTER TABLE instruments
    ADD COLUMN unlisted INTEGER NOT NULL DEFAULT 0 CHECK (unlisted IN (0, 1));

UPDATE instruments SET unlisted = 1 WHERE trim(ifnull(ticker, '')) = '';

ALTER TABLE manual_holdings
    ADD COLUMN kind TEXT NOT NULL DEFAULT 'fund' CHECK (
        kind IN (
            'fund',
            'private_shares',
            'property',
            'fixed_deposit',
            'insurance',
            'crypto',
            'other'
        )
    );
