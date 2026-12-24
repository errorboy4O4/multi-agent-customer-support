// The question a visitor picks while the server wakes (D31). Run with `npm test`.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { openingText, startChat, type Person } from './opening.ts'

const guidedFile = new URL('./guided.json', import.meta.url)
const { customer: guided, suggestions } = JSON.parse(readFileSync(guidedFile, 'utf8')) as {
  customer: Person
  suggestions: { label: string; text: string; about?: string }[]
}
const other: Person = { id: 3, name: 'Kabir Verma' }
const QUESTION = suggestions[0].text

// Every call startChat makes, in order. It is given nothing that could send a message.
function recorder(names: Record<number, string>) {
  const calls: unknown[][] = []
  return {
    calls,
    steps: {
      signal: new AbortController().signal,
      create: async (id: number) => {
        calls.push(['create', id])
        return { token: 'token', customer_name: names[id] }
      },
      begin: (token: string, name: string) => void calls.push(['begin', token, name]),
      open: (state: unknown) => void calls.push(['open', state]),
    },
  }
}

test('starting with a question makes a session and opens the chat, and sends nothing', async () => {
  const { calls, steps } = recorder({ 2: 'Diya Krishnan' })
  await startChat(guided, QUESTION, guided, steps)
  assert.deepEqual(calls, [
    ['create', 2],
    ['begin', 'token', 'Diya Krishnan'],
    ['open', { opening: { customer: 'Diya Krishnan', text: QUESTION } }],
  ])
})

test('a picked question is dropped when the visitor chats as someone else', async () => {
  const { calls, steps } = recorder({ 3: 'Kabir Verma' })
  await startChat(other, QUESTION, guided, steps)
  assert.deepEqual(calls.at(-1), ['open', null])
})

test('the session decides who the customer is, not the button', async () => {
  const { calls, steps } = recorder({ 2: 'Somebody Else' })
  await startChat(guided, QUESTION, guided, steps)
  assert.deepEqual(calls.at(-1), ['open', null])
})

test('a failed session opens nothing', async () => {
  const { calls, steps } = recorder({})
  const create = () => Promise.reject(new Error('Demo limit reached, try again tomorrow.'))
  await assert.rejects(startChat(guided, QUESTION, guided, { ...steps, create }), /limit reached/)
  assert.deepEqual(calls, [])
})

test('a session made after the visitor left the page starts nothing', async () => {
  const { calls, steps } = recorder({ 2: guided.name })
  const leaving = new AbortController()
  const pending = startChat(guided, QUESTION, guided, { ...steps, signal: leaving.signal })
  leaving.abort()
  await pending
  assert.deepEqual(calls, [['create', 2]])
})

test('the chat takes the question only in the guided customer’s session', () => {
  const state = { opening: { customer: guided.name, text: QUESTION } }
  assert.equal(openingText(state, guided.name, guided), QUESTION)
  assert.equal(openingText(state, other.name, guided), '')
  // Addressed to someone else, even if that is whose session it is.
  assert.equal(openingText({ opening: { customer: other.name, text: QUESTION } }, other.name, guided), '')
})

test('anything else in the history entry leaves the box empty', () => {
  for (const state of [null, undefined, 'x', {}, { notice: 'reset' }, { opening: null }, { opening: { customer: guided.name, text: 7 } }]) {
    assert.equal(openingText(state, guided.name, guided), '')
  }
})

test('the wake screen offers four openers; asking for a person would close the chat', () => {
  const offered = suggestions.filter((s) => s.about).map((s) => s.label)
  assert.deepEqual(offered, ['Track an order', 'Exchange a size', 'Ask about a refund', 'Ask in Hinglish'])
})
