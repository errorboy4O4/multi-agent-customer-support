-- 007: the live demo (M6 plan, decisions 5 and 7).
-- A session owns exactly one conversation, so the customer and the conversation both come
-- from the token. No foreign key: log rows outlive a store reset (D10), and a reset
-- truncates store.sessions anyway.
ALTER TABLE store.sessions ADD COLUMN conversation_id bigint;

-- The visitor's address, only as HMAC-SHA256 under IP_HASH_KEY, never raw (D13). NULL for
-- eval and CLI conversations, which have no address.
ALTER TABLE log.conversations ADD COLUMN ip_hash text;
