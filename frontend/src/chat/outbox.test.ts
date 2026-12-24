// Run with `npm test` (Node's own test runner; Node strips the types). Pure logic only:
// no React, no DOM, no network (D12 has no component tests; D27).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { attempt, compose, failure, notInHistory, replyState, type Conversation, type Line, type Message } from './outbox.ts'

const said = (id: string, text: string): Line => ({ role: 'customer', text, message_id: id, reply_id: null })
const reply = (text: string, id = 1): Line => ({ role: 'agent', text, message_id: null, reply_id: id })
const network = Object.assign(new Error("Can't reach the demo server."), { status: 0 })
const refused = (status: number, message: string) => Object.assign(new Error(message), { status })

// A stand-in for the API: it saves a message once per ID, as customer.py does.
function server() {
  const messages: Line[] = []
  const posts: string[] = []
  const save = (id: string, text: string) => {
    if (messages.some((m) => m.message_id === id)) throw refused(409, 'Already received.')
    messages.push(said(id, text), reply(`Answer to ${text}`))
  }
  return {
    messages,
    posts,
    save,
    read: async (): Promise<Conversation> => ({ messages: [...messages], answering: false, closed: false }),
    post: async (m: { id: string; text: string }) => {
      posts.push(m.id)
      save(m.id, m.text)
      return `Answer to ${m.text}`
    },
  }
}

test('a message that arrives after the first check is not sent again by Retry', async () => {
  // The re-review's sequence: send, connection fails, the check finds nothing, the original
  // arrives, the customer clicks Retry.
  const api = server()
  const mine = { id: 'a', text: 'yes', in_reply_to: null }
  const lost = { read: api.read, post: async () => Promise.reject(network) }
  const first = await attempt(mine, lost, false)
  assert.equal(first.kind, 'unsent')
  api.save(mine.id, mine.text) // the original reaches the server only now
  const second = await attempt(mine, api, true)
  assert.equal(second.kind, 'saved')
  assert.deepEqual(api.posts, []) // Retry read the conversation and sent nothing
  assert.equal(api.messages.filter((m) => m.role === 'customer').length, 1)
})

test('a message that arrives between the check and the resend is still saved once', async () => {
  const api = server()
  const mine = { id: 'a', text: 'yes', in_reply_to: null }
  const race = {
    read: api.read,
    post: async (m: Message) => {
      if (api.posts.length === 0) api.save(m.id, m.text) // the original wins the race
      return api.post(m)
    },
  }
  const result = await attempt(mine, race, true)
  assert.equal(result.kind, 'saved')
  assert.deepEqual(api.posts, ['a']) // resent under the same ID, so the server refused it
  assert.equal(api.messages.filter((m) => m.role === 'customer').length, 1)
})

test('a message that never arrived is sent by Retry', async () => {
  const api = server()
  const result = await attempt({ id: 'a', text: 'yes', in_reply_to: null }, api, true)
  assert.deepEqual(result, { kind: 'answered', answer: 'Answer to yes' })
})

test('Retry discovers a handoff and keeps the unsent text without posting into a closed chat', async () => {
  const api = server()
  const history = { ...(await api.read()), closed: true }
  const result = await attempt({ id: 'a', text: 'yes', in_reply_to: null }, { ...api, read: async () => history }, true)
  assert.equal(result.kind, 'unsent')
  assert.ok(result.kind === 'unsent' && !result.failure.retry && !result.unconfirmed)
  assert.deepEqual(result.conversation, history)
  assert.deepEqual(api.posts, [])
})

test('an earlier message with the same words is not this one', async () => {
  const api = server()
  api.save('earlier', 'yes')
  const result = await attempt({ id: 'a', text: 'yes', in_reply_to: null }, api, true)
  assert.equal(result.kind, 'answered')
})

test('Retry sends nothing while the conversation cannot be read', async () => {
  const api = server()
  const offline = { post: api.post, read: async () => Promise.reject(network) }
  const result = await attempt({ id: 'a', text: 'yes', in_reply_to: null }, offline, true)
  assert.deepEqual([result.kind, result.kind === 'unsent' && result.unconfirmed], ['unsent', true])
  assert.deepEqual(api.posts, [])
})

test('a lost session is passed on, not turned into an unsent message', async () => {
  const gone = { read: async () => Promise.reject(refused(401, 'x')), post: async () => Promise.reject(refused(401, 'x')) }
  await assert.rejects(attempt({ id: 'a', text: 'yes', in_reply_to: null }, gone, false), { status: 401 })
  await assert.rejects(attempt({ id: 'a', text: 'yes', in_reply_to: null }, gone, true), { status: 401 })
})

test('a message over a cap was never saved and can be retried', () => {
  assert.deepEqual(failure(429, 'Server words.'), { saved: 'no', retry: true, problem: 'Server words.' })
})

test('a message the API rejects as invalid is kept, but retrying the same text would fail again', () => {
  const f = failure(422, 'Value error, the message is blank', 'value_error')
  assert.deepEqual([f.saved, f.retry, f.problem], ['no', false, 'The message is blank.'])
  assert.equal(failure(422, 'x', 'string_too_long').problem, 'Messages can be up to 1,000 characters.')
})

test('no answer, a server error or a 409 leaves delivery unknown', () => {
  for (const status of [0, 409, 500, 502, 503]) {
    const f = failure(status, 'whatever')
    assert.equal(f.saved, 'unknown', `status ${status}`)
    assert.equal(f.retry, true)
  }
})

test('a loaded conversation that ends with the customer shows whether a reply is coming', () => {
  // What a refresh shows: the same state the page had before it.
  const waiting = [said('a', 'Where is ORD-1064?')]
  assert.equal(replyState({ messages: waiting, answering: true, closed: false }), 'coming')
  assert.equal(replyState({ messages: waiting, answering: false, closed: false }), 'missing')
})

test('an answered or empty conversation is not waiting for a reply', () => {
  assert.equal(replyState({ messages: [], answering: false, closed: false }), null)
  assert.equal(replyState({ messages: [said('a', 'Hi'), reply('Hello')], answering: false, closed: false }), null)
  // The turn's last statements run after its reply is saved, so the lock can still be held.
  assert.equal(replyState({ messages: [said('a', 'Hi'), reply('Hello')], answering: true, closed: false }), null)
})

test('a closed chat never asks the customer to write again', () => {
  const waiting = [said('a', 'Get me a person')]
  assert.equal(replyState({ messages: waiting, answering: false, closed: true }), null)
  // The handoff's reply can still be on its way.
  assert.equal(replyState({ messages: waiting, answering: true, closed: true }), 'coming')
})

test('a message the history shows is no longer listed as unsent', () => {
  const lost = { id: 'a', text: 'yes' }
  const other = { id: 'b', text: 'yes' }
  assert.deepEqual(notInHistory([lost, other], [said('a', 'yes'), reply('Done')]), [other])
})

test('a message is tied to the last reply on screen when it is written, and Retry keeps that', async () => {
  const screen = [said('x', 'Refund it'), reply('Refund ₹499? Reply yes.', 7)]
  const mine = compose('yes', screen)
  assert.equal(mine.in_reply_to, 7)
  assert.equal(compose('Hi', []).in_reply_to, null)
  screen.push(said('y', 'Exchange it'), reply('Exchange for XL? Reply yes.', 9))
  const posted: unknown[] = []
  const api = {
    read: async () => ({ messages: screen, answering: false, closed: false }),
    post: async (m: typeof mine) => posted.push(m),
  }
  await attempt(mine, api, true)
  assert.deepEqual(posted, [mine]) // still 7, not 9: the server won't take it as a yes to 9
})
