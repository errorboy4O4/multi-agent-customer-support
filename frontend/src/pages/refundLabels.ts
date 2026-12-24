// What the approvals screen says about a refund. A COD refund is store credit, so it is
// "issued", never "paid" (D32). No React, so `npm test` can check it.
import type { components } from '../api/schema.d.ts'

type Decision = components['schemas']['Decision']
type Refund = components['schemas']['Refund']
type Method = Refund['refund_method']

export function refundStatus(r: Pick<Refund, 'status' | 'paid' | 'refund_method'>): { label: string; tone: string } {
  if (r.status === 'pending') return { label: 'Waiting for approval', tone: 'waiting' }
  if (r.status === 'rejected') return { label: 'Rejected', tone: 'rejected' }
  const tone = r.paid ? 'paid' : 'unpaid'
  if (r.refund_method === 'store_credit') {
    return { label: r.paid ? 'Store credit issued' : 'Approved, credit not issued', tone }
  }
  return { label: r.paid ? 'Approved, paid' : 'Approved, not paid', tone }
}

export function decisionText(d: Decision, method: Method): string {
  switch (d.outcome) {
    case 'approved':
      return method === 'store_credit'
        ? `Request ${d.request_id} approved. The store credit is issued (payout ${d.payout_id}).`
        : `Request ${d.request_id} approved. The refund is paid (payout ${d.payout_id}).`
    case 'rejected':
      return `Request ${d.request_id} rejected. Nothing was paid.`
    case 'already_approved':
      return `Request ${d.request_id} was already approved, so nothing changed.`
    case 'already_rejected':
      return `Request ${d.request_id} was already rejected, so nothing changed.`
  }
}
