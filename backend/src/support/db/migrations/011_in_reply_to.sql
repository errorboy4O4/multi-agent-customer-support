-- 011: which reply was the last one on the customer's screen when they wrote a message (D34).
-- The page sends it, and a resend keeps the original value, so a "yes" that arrives late can't
-- be taken as an answer to a newer question. It's what the page claimed, not a reference:
-- consent.py compares it with the reply that really came before. NULL when nothing had been
-- answered yet, and for messages that don't come from the page.

ALTER TABLE log.messages ADD COLUMN in_reply_to bigint;
