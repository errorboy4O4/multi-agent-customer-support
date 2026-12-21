// Run with `npm test` (Node's own test runner; Node strips the types). Pure logic only:
// no React, no DOM, no network (D12 has no component tests; D27).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { customerCount, failure, wasSaved, type Line } from './outbox.ts'

const history: Line[] = [
  { role: 'customer', text: 'Where is ORD-1064?' },
  { role: 'agent', text: 'It has shipped.' },
]

test('a refused message was never saved and can be retried', () => {
  for (const status of [409, 429]) {
    const f = failure(status, 'Server words.')
    assert.equal(f.saved, 'no')
    assert.equal(f.retry, true)
    assert.equal(f.problem, 'Server words.')
  }
})

test('a message the API rejects as invalid is kept, but retrying the same text would fail again', () => {
  const f = failure(422, "Value error, the message is blank", 'value_error')
  assert.deepEqual([f.saved, f.retry, f.problem], ['no', false, 'The message is blank.'])
  assert.equal(failure(422, 'x', 'string_too_long').problem, 'Messages can be up to 1,000 characters.')
})

test('no answer or a server error leaves delivery unknown, so it must be checked before a resend', () => {
  for (const status of [0, 500, 502, 503]) {
    const f = failure(status, 'whatever')
    assert.equal(f.saved, 'unknown', `status ${status}`)
    assert.equal(f.retry, true)
  }
})

test('customerCount counts only the customer side', () => {
  assert.equal(customerCount(history), 1)
  assert.equal(customerCount([]), 0)
})

test('wasSaved: the message is in the conversation after the ones counted before sending', () => {
  const after: Line[] = [...history, { role: 'customer', text: 'Can I return ORD-1002?' }]
  assert.equal(wasSaved(after, 'Can I return ORD-1002?', 1), true)
  assert.equal(wasSaved(after, '  Can I return ORD-1002?\n', 1), true) // spacing doesn't matter
})

test('wasSaved: an earlier message with the same words is not this one', () => {
  // "yes" sent twice: the first one is in the history, the second never arrived.
  const earlier: Line[] = [...history, { role: 'customer', text: 'yes' }, { role: 'agent', text: 'Submitted.' }]
  assert.equal(wasSaved(earlier, 'yes', 2), false)
  assert.equal(wasSaved(history, 'Where is ORD-1064?', 1), false)
})

test('wasSaved: nothing new in the conversation means it did not arrive', () => {
  assert.equal(wasSaved(history, 'Can I return ORD-1002?', 1), false)
})
