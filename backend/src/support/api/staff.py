"""The staff routes: refund approvals and the handoff inbox (M6 plan, decision 10).

Every route needs a staff token (M8; D22): the router-wide require_staff, so a route added
here can't ship open. Each decision records the staff email in decided_by. Approve and
reject call support.approvals, the only code that writes a payout: one decision per
request, and the payout copies the request's amount (D3).
"""

from fastapi import APIRouter, Depends, HTTPException

from support.api.customer import visible_messages
from support.api.deps import Conn, StaffEmail, require_staff
from support.api.models import Decision, Handoff, Refund, RefundItem, Transcript
from support.approvals import Decision as Made
from support.approvals import approve_refund, reject_refund
from support.seed.build import STORE_NOW

router = APIRouter(prefix="/staff", dependencies=[Depends(require_staff)])

NO_REQUEST = "No such refund request."
NO_CONVERSATION = "No such conversation."

_REFUNDS = """
SELECT r.id, r.order_id, c.full_name, r.amount_paise, r.refund_method, r.reason, r.status,
       p.id IS NOT NULL, r.created_at, r.decided_at, r.decided_by
FROM store.refund_requests r
JOIN store.customers c ON c.id = r.customer_id
LEFT JOIN store.payouts p ON p.refund_request_id = r.id
ORDER BY r.created_at DESC, r.id DESC
"""

_ITEMS = """
SELECT ri.refund_request_id, ri.order_item_id, pr.name, v.size
FROM store.refund_request_items ri
JOIN store.order_items i ON i.id = ri.order_item_id
JOIN store.product_variants v ON v.id = i.variant_id
JOIN store.products pr ON pr.id = v.product_id
ORDER BY ri.refund_request_id, ri.order_item_id
"""


def rupees(paise: int) -> str:
    """Exact: 129900 -> "1299.00"."""
    return f"{paise // 100}.{paise % 100:02d}"


@router.get("/refunds")
def refunds(conn: Conn) -> list[Refund]:
    """Every refund request, newest first."""
    items: dict[int, list[RefundItem]] = {}
    for request_id, item_id, product, size in conn.execute(_ITEMS).fetchall():
        items.setdefault(request_id, []).append(
            RefundItem(item_id=item_id, product=product, size=size)
        )
    return [
        Refund(
            id=row[0],
            order_id=row[1],
            customer_name=row[2],
            items=items.get(row[0], []),
            amount_inr=rupees(row[3]),
            refund_method=row[4],
            reason=row[5],
            status=row[6],
            paid=row[7],
            created_at=row[8],
            decided_at=row[9],
            decided_by=row[10],
        )
        for row in conn.execute(_REFUNDS).fetchall()
    ]


@router.post("/refunds/{request_id}/approve", responses={404: {"description": NO_REQUEST}})
def approve(request_id: int, conn: Conn, staff: StaffEmail) -> Decision:
    """Approve and pay out once. A second click, or Approve after Reject, writes nothing and
    says what was already decided (M3)."""
    return _decision(approve_refund(conn, request_id, STORE_NOW, decided_by=staff))


@router.post("/refunds/{request_id}/reject", responses={404: {"description": NO_REQUEST}})
def reject(request_id: int, conn: Conn, staff: StaffEmail) -> Decision:
    return _decision(reject_refund(conn, request_id, STORE_NOW, decided_by=staff))


def _decision(made: Made) -> Decision:
    if made.outcome == "not_found":
        raise HTTPException(404, NO_REQUEST)
    return Decision(outcome=made.outcome, request_id=made.request_id, payout_id=made.payout_id)


@router.get("/handoffs")
def handoffs(conn: Conn) -> list[Handoff]:
    """Every handoff, newest first. Read-only in v1: no Close (decision 10)."""
    rows = conn.execute(
        "SELECT h.id, h.reason, h.summary, c.full_name, h.order_id, h.created_at,"
        " h.conversation_id FROM store.handoffs h"
        " JOIN store.customers c ON c.id = h.customer_id"
        " ORDER BY h.created_at DESC, h.id DESC"
    ).fetchall()
    return [
        Handoff(
            id=f"HO-{row[0]}",
            reason=row[1],
            summary=row[2],
            customer_name=row[3],
            order_id=row[4],
            created_at=row[5],
            conversation_id=row[6],
        )
        for row in rows
    ]


@router.get("/conversations/{conversation_id}", responses={404: {"description": NO_CONVERSATION}})
def transcript(conversation_id: int, conn: Conn) -> Transcript:
    """What the customer saw: the same rule as the chat's own history."""
    row = conn.execute(
        "SELECT c.full_name FROM log.conversations l"
        " JOIN store.customers c ON c.id = l.customer_id WHERE l.id = %s",
        (conversation_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, NO_CONVERSATION)
    return Transcript(customer_name=row[0], messages=[*visible_messages(conn, conversation_id)])
