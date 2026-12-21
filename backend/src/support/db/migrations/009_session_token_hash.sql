-- 009: customer session tokens are stored only as their SHA-256, like staff tokens
-- (audit, 21 Dec 2026). Every session made before this kept its raw token, so they all
-- end here; the demo's reseed on every deploy empties this table anyway.
TRUNCATE store.sessions;
ALTER TABLE store.sessions RENAME COLUMN token TO token_hash;
