-- 008: staff sign-in (M8 plan, Task 2; D22).
-- Staff sessions live in their own schema: the demo reseed truncates only `store`, so a
-- restart doesn't sign staff out. Only the token's SHA-256 is kept, never the token.
CREATE SCHEMA auth;

CREATE TABLE auth.staff_sessions (
    token_hash  text PRIMARY KEY,
    email       text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    expires_at  timestamptz NOT NULL DEFAULT now() + interval '8 hours'
);

-- Who approved or rejected each refund. Nullable: the seed's decided rows predate sign-in.
ALTER TABLE store.refund_requests ADD COLUMN decided_by text;
