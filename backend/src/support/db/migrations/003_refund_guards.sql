-- 003_refund_guards: closes two ways around the item lock (D10 rule b; M2 review I2,
-- owner approved option A on 29 Nov 2026).
--
-- Still enforced in code, not here: the amount is at most what was paid for the items
-- (plus shipping for a prepaid RTO), and the refund method matches the payment (D15).
-- Both come from support.policy (D3 tightening 1); a copy of the coupon split in SQL
-- would be a second source of truth.

-- 1. Claim rows and payouts are permanent. Deleting a claim row, or moving it to another
-- item or request, would free a paid-out item for a second refund; repointing a payout
-- would leave its request unpaid again. A claim is ended by rejecting its request.
-- TRUNCATE doesn't fire row triggers, so the reset still works.
CREATE FUNCTION store.refuse_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% rows are permanent: reject the refund request instead', TG_TABLE_NAME
        USING ERRCODE = 'restrict_violation';
END;
$$;

CREATE TRIGGER refund_request_items_no_delete
    BEFORE DELETE ON store.refund_request_items
    FOR EACH ROW EXECUTE FUNCTION store.refuse_change();

-- Only request_status may change: the copy that ON UPDATE CASCADE keeps in sync.
CREATE TRIGGER refund_request_items_no_move
    BEFORE UPDATE ON store.refund_request_items
    FOR EACH ROW
    WHEN (OLD.refund_request_id IS DISTINCT FROM NEW.refund_request_id
          OR OLD.order_id IS DISTINCT FROM NEW.order_id
          OR OLD.order_item_id IS DISTINCT FROM NEW.order_item_id)
    EXECUTE FUNCTION store.refuse_change();

CREATE TRIGGER payouts_no_change
    BEFORE UPDATE OR DELETE ON store.payouts
    FOR EACH ROW EXECUTE FUNCTION store.refuse_change();

-- 2. Every refund request has at least one item row, checked at commit, so the request
-- and its items can be inserted in either order within one transaction. A request with
-- no items would lock nothing.
CREATE FUNCTION store.require_refund_items() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM store.refund_request_items WHERE refund_request_id = NEW.id
    ) THEN
        RAISE EXCEPTION 'refund request % has no items', NEW.id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$;

CREATE CONSTRAINT TRIGGER refund_requests_have_items
    AFTER INSERT ON store.refund_requests
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION store.require_refund_items();
