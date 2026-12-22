-- 010: the ID the chat page gives each customer message (D28). A resend carries the same ID,
-- so a message is saved once however many times it arrives. NULL for every other row, and for
-- a message sent without one. The API checks the ID under the turn lock; the index is the
-- backstop. An ID counts only within its own conversation.

ALTER TABLE log.messages ADD COLUMN client_message_id uuid;

CREATE UNIQUE INDEX messages_client_message_id_key
    ON log.messages (conversation_id, client_message_id);
