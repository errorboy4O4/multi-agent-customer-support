import assert from 'node:assert/strict'
import { test } from 'node:test'
import { decisionText, refundStatus } from './refundLabels.ts'

const approved = { request_id: 19, payout_id: 16, outcome: 'approved' } as const

test('store credit is issued, never called paid', () => {
  const credit = { status: 'approved', refund_method: 'store_credit' } as const
  assert.equal(refundStatus({ ...credit, paid: true }).label, 'Store credit issued')
  assert.equal(refundStatus({ ...credit, paid: false }).label, 'Approved, credit not issued')
  assert.equal(decisionText(approved, 'store_credit'), 'Request 19 approved. The store credit is issued (payout 16).')
})

test('a refund to the original payment still says paid, and a repeat changes nothing', () => {
  const money = { status: 'approved', refund_method: 'original_payment' } as const
  assert.equal(refundStatus({ ...money, paid: true }).label, 'Approved, paid')
  assert.equal(refundStatus({ ...money, paid: false }).label, 'Approved, not paid')
  assert.match(decisionText(approved, 'original_payment'), /The refund is paid/)
  assert.match(decisionText({ ...approved, outcome: 'already_approved' }, 'store_credit'), /nothing changed/)
})
