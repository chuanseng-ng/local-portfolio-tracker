-- A position that ran out at no value, as an expired option does. The day it
-- did is on the instrument; the entry that closed it is marked, so that it is
-- not shown or changed as a sale.
ALTER TABLE transactions ADD COLUMN closing TEXT CHECK (closing IN ('expiry'));

ALTER TABLE instruments ADD COLUMN expired_on TEXT CHECK (
    expired_on GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
);
