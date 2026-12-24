// The real wake screen and chat, rendered once on the server by Vite, which is already a
// dependency (D31). This checks what a visitor first sees. Effects and typing don't run here.
import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import { createElement, type ComponentType } from 'react'
import { renderToString } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { createServer, type ViteDevServer } from 'vite'

const QUESTION = 'Has my order ORD-1064 shipped yet?'
const store = new Map<string, string>()
const requests: string[] = []
let vite: ViteDevServer
let Chat: ComponentType
let Picker: ComponentType<{ wake: unknown }>

before(async () => {
  const storage = {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => store.set(k, v),
    removeItem: (k: string) => store.delete(k),
  }
  Object.defineProperty(globalThis, 'sessionStorage', { value: storage, configurable: true })
  globalThis.fetch = (async (url: unknown) => {
    requests.push(String(url))
    throw new Error('no request is expected')
  }) as typeof fetch
  vite = await createServer({
    server: { middlewareMode: true, hmr: false, ws: false },
    appType: 'custom',
    logLevel: 'error',
    // Its own cache and no pre-bundling, or a running `npm run dev` would break.
    cacheDir: 'node_modules/.vite-test',
    optimizeDeps: { noDiscovery: true, include: [] },
  })
  ;({ Chat } = await vite.ssrLoadModule('/src/pages/Chat.tsx'))
  ;({ Picker } = await vite.ssrLoadModule('/src/pages/Picker.tsx'))
})
after(() => vite?.close())

function chatAs(customer: string): string {
  store.set('neel-dhaga.token', 'token')
  store.set('neel-dhaga.customer', customer)
  const entry = { pathname: '/chat', state: { opening: { customer: 'Diya Krishnan', text: QUESTION } } }
  return renderToString(createElement(MemoryRouter, { initialEntries: [entry] }, createElement(Chat)))
}
const box = (html: string) => /<textarea([^>]*)>([^<]*)<\/textarea>/.exec(html)!

test('the picked question waits in the message box, editable and not sent', () => {
  const html = chatAs('Diya Krishnan')
  const [, attributes, value] = box(html)
  assert.equal(value.trim(), QUESTION)
  assert.doesNotMatch(attributes, /readonly/i)
  assert.doesNotMatch(html, /class="msg you"/) // no customer message
  assert.doesNotMatch(html, /Replying/)
  assert.deepEqual(requests, [])
})

test('another customer’s chat never shows the question', () => {
  const html = chatAs('Kabir Verma')
  assert.equal(box(html)[2].trim(), '')
  assert.doesNotMatch(html, /ORD-1064/)
})

function wakeScreen(status: string, path = '/'): string {
  const wake = { status, stopped: false, retry: () => {} }
  return renderToString(createElement(MemoryRouter, { initialEntries: [path] }, createElement(Picker, { wake })))
}

test('the wake screen offers the questions while the server starts', () => {
  const html = wakeScreen('starting')
  for (const label of ['Track an order', 'Exchange a size', 'Ask about a refund', 'Ask in Hinglish']) {
    assert.ok(html.includes(label), label)
  }
  assert.doesNotMatch(html, /Ask for a person/)
  assert.match(html, /The demo server is starting/)
  assert.deepEqual(requests, [])
})

test('no questions for a server that answers at once, or a visitor reloading their own chat', () => {
  assert.doesNotMatch(wakeScreen('checking'), /Track an order/)
  assert.doesNotMatch(wakeScreen('starting', '/chat'), /Track an order/)
})

test('switching customer during a Retry history check prevents the old chat from resending', async () => {
  const { chatSession, session } = await vite.ssrLoadModule('/src/api/client.ts')
  const { attempt } = await vite.ssrLoadModule('/src/chat/outbox.ts')
  const original = globalThis.fetch
  const calls: string[] = []
  try {
    session.start('old', 'Diya Krishnan')
    globalThis.fetch = async (_url, init) => {
      calls.push(init?.method ?? 'GET')
      return Response.json({ messages: [], answering: false, closed: false })
    }
    const retry = attempt({ id: 'original', text: QUESTION, in_reply_to: null }, chatSession(), true)
    session.start('new', 'Kabir Verma')
    await assert.rejects(retry, { status: 401 })
    assert.deepEqual(calls, ['GET'])
    assert.equal(session.token(), 'new')
  } finally {
    globalThis.fetch = original
  }
})

test('a late 401 cannot sign out a newer session, but still ends the session that sent it', async () => {
  const { api, session, staffSession } = await vite.ssrLoadModule('/src/api/client.ts')
  const original = globalThis.fetch
  try {
    for (const [owner, path] of [[session, '/api/chat'], [staffSession, '/api/staff/handoffs']]) {
      owner.start('old', 'Original')
      globalThis.fetch = async () => new Response(null, { status: 401 })
      const stale = api.get(path)
      owner.start('new', 'Replacement')
      await assert.rejects(stale, { status: 401 })
      assert.equal(owner.token(), 'new')
      await assert.rejects(api.get(path), { status: 401 })
      assert.equal(owner.token(), null)
    }
  } finally {
    globalThis.fetch = original
  }
})

test('the chat sends the reply it answers, and leaves the field out when there is none', async () => {
  const { chatSession, session } = await vite.ssrLoadModule('/src/api/client.ts')
  const original = globalThis.fetch
  const bodies: unknown[] = []
  try {
    session.start('token', 'Diya Krishnan')
    globalThis.fetch = async (_url, init) => {
      bodies.push(JSON.parse(String(init?.body)))
      return Response.json({})
    }
    await chatSession().post({ id: 'a', text: 'yes', in_reply_to: 7 })
    await chatSession().post({ id: 'b', text: 'Hi', in_reply_to: null })
    assert.deepEqual(bodies, [{ text: 'yes', message_id: 'a', in_reply_to: 7 }, { text: 'Hi', message_id: 'b' }])
  } finally {
    globalThis.fetch = original
  }
})
