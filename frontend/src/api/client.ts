// The one place the app talks to the API (M6 plan, Task 6). Types come from schema.d.ts,
// which `npm run gen:api` generates from openapi.json, so a changed API breaks the build.
import type { components, paths } from './schema'

export type Customer = components['schemas']['Customer']
export type ChatMessage = components['schemas']['ChatMessage']
export type HistoryMessage = components['schemas']['HistoryMessage']
export type Refund = components['schemas']['Refund']
export type Handoff = components['schemas']['Handoff']
export type Decision = components['schemas']['Decision']

const BASE = (import.meta.env.VITE_API_URL ?? 'http://localhost:8000').replace(/\/$/, '')

// The token lives in sessionStorage: it survives a reload but not a closed tab, and two tabs
// don't share a conversation (M6 plan, the frontend rules).
const TOKEN = 'neel-dhaga.token'
const NAME = 'neel-dhaga.customer'

export const session = {
  token: () => sessionStorage.getItem(TOKEN),
  customerName: () => sessionStorage.getItem(NAME),
  start(token: string, customerName: string) {
    sessionStorage.setItem(TOKEN, token)
    sessionStorage.setItem(NAME, customerName)
  },
  end() {
    sessionStorage.removeItem(TOKEN)
    sessionStorage.removeItem(NAME)
  },
}

// The staff token (M8; D22) is kept apart from the customer's: a tab can hold both, and
// losing one must not end the other.
const STAFF_TOKEN = 'neel-dhaga.staffToken'
const STAFF_EMAIL = 'neel-dhaga.staffEmail'

export const staffSession = {
  token: () => sessionStorage.getItem(STAFF_TOKEN),
  email: () => sessionStorage.getItem(STAFF_EMAIL),
  start(token: string, email: string) {
    sessionStorage.setItem(STAFF_TOKEN, token)
    sessionStorage.setItem(STAFF_EMAIL, email)
  },
  end() {
    sessionStorage.removeItem(STAFF_TOKEN)
    sessionStorage.removeItem(STAFF_EMAIL)
  },
}

export const SESSION_LOST = 'The demo was reset. Pick a customer to start again.'
export const STAFF_SIGNED_OUT = 'Your staff session ended. Sign in again.'
const UNREACHABLE = "Can't reach the demo server. Check your connection, then try again."

export class ApiError extends Error {
  readonly status: number // 0 when the request never got an answer
  readonly kind?: string // pydantic's error type on a 422, such as "string_too_long"
  // With status 0: 'timeout' if the request was held past its timeout, 'network' if it failed
  // at once (no connection). The wake screen tells them apart (D27).
  readonly reason?: 'timeout' | 'network'

  constructor(status: number, message: string, kind?: string, reason?: 'timeout' | 'network') {
    super(message)
    this.status = status
    this.kind = kind
    this.reason = reason
  }
}

// App sets this once: a 401 anywhere means the session is gone (a reseed, a restart), so the
// token is cleared and the visitor goes back to the picker with SESSION_LOST.
let onSessionLost = () => {}
export function whenSessionLost(handler: () => void) {
  onSessionLost = handler
}

// The staff page sets this: a 401 on a staff route ends only the staff session.
let onStaffSignedOut = () => {}
export function whenStaffSignedOut(handler: () => void) {
  onStaffSignedOut = handler
}

const STAFF_PATH = '/api/staff/'
const LOGIN_PATH = '/api/staff/login' // its 401 means "that Google sign-in didn't work", shown as is

type Json<R> = R extends { content: { 'application/json': infer T } } ? T : never
type GetPath = { [P in keyof paths]: paths[P]['get'] extends never | undefined ? never : P }[keyof paths]
type PostPath = { [P in keyof paths]: paths[P]['post'] extends never | undefined ? never : P }[keyof paths]
type GetOp<P extends GetPath> = NonNullable<paths[P]['get']>
type PostOp<P extends PostPath> = NonNullable<paths[P]['post']>
type Result<Op> = Op extends { responses: { 200: infer R } } ? Json<R> : never
// A route with {request_id} in its path takes its values as an argument; other routes take none.
type PathArgs<Op> = Op extends { parameters: { path: infer T } } ? [params: T] : []
type BodyArgs<Op> = Op extends { requestBody: infer B } ? [body: Json<B>] : []

// Fill in {name} parts of a path, so ids never reach the URL unescaped.
function fill(path: string, params?: Record<string, string | number>): string {
  return path.replace(/\{(\w+)\}/g, (_, name: string) => encodeURIComponent(String(params?.[name])))
}

async function request<T>(method: 'GET' | 'POST', path: string, body?: unknown, timeoutMs = 60_000): Promise<T> {
  const headers: Record<string, string> = {}
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const staff = path.startsWith(STAFF_PATH)
  const token = staff ? staffSession.token() : session.token()
  if (token) headers[staff ? 'X-Staff-Token' : 'X-Session-Token'] = token

  let response: Response
  try {
    response = await fetch(BASE + path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(timeoutMs),
    })
  } catch (e) {
    const held = e instanceof DOMException && e.name === 'TimeoutError'
    throw new ApiError(0, UNREACHABLE, undefined, held ? 'timeout' : 'network')
  }

  if (response.status === 401 && staff && path !== LOGIN_PATH) {
    // Only the session that sent the request ends: a late 401 can arrive after someone has
    // signed out and in again (D32).
    if (token === staffSession.token()) {
      staffSession.end()
      onStaffSignedOut()
    }
    throw new ApiError(401, STAFF_SIGNED_OUT)
  }
  if (response.status === 401 && !staff) {
    if (token === session.token()) {
      session.end()
      onSessionLost()
    }
    throw new ApiError(401, SESSION_LOST)
  }
  if (!response.ok) throw await asError(response)
  return (await response.json()) as T
}

// The API's errors are {"detail": "<message>"}, or a list of field errors on a 422.
async function asError(response: Response): Promise<ApiError> {
  const fallback = `The demo server answered with an error (${response.status}). Try again.`
  try {
    const { detail } = (await response.json()) as { detail?: unknown }
    if (typeof detail === 'string') return new ApiError(response.status, detail)
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0] as { msg?: string; type?: string }
      return new ApiError(response.status, first.msg ?? fallback, first.type)
    }
  } catch {
    // Not JSON (a proxy's error page, say): the fallback says what happened.
  }
  return new ApiError(response.status, fallback)
}

export const api = {
  get: <P extends GetPath>(path: P, ...args: PathArgs<GetOp<P>>) =>
    request<Result<GetOp<P>>>('GET', fill(path, args[0] as Record<string, number> | undefined)),
  post: <P extends PostPath>(path: P, ...args: [...PathArgs<PostOp<P>>, ...BodyArgs<PostOp<P>>]) => {
    const hasParams = path.includes('{')
    const params = (hasParams ? args[0] : undefined) as Record<string, number> | undefined
    return request<Result<PostOp<P>>>('POST', fill(path, params), hasParams ? undefined : args[0])
  },
}

// The chat page's two calls, tied to the session the page opened with (D32). A send makes several
// calls in a row, and each one reads the stored token: without this, a Retry still running after
// "Switch customer" would post the old customer's message into the new customer's chat.
export function chatSession() {
  const token = session.token()
  const check = () => {
    if (token === null || session.token() !== token) throw new ApiError(401, SESSION_LOST)
  }
  return {
    read: async () => {
      check()
      return api.get('/api/chat')
    },
    post: async (mine: { id: string; text: string; in_reply_to: number | null }) => {
      check()
      // Left out when there's none, so this page also works with a server from before D34.
      const answers = mine.in_reply_to === null ? {} : { in_reply_to: mine.in_reply_to }
      return api.post('/api/chat', { text: mine.text, message_id: mine.id, ...answers })
    },
  }
}

// The wake screen's check has its own short timeout: a sleeping server can hold a request open.
export const checkHealth = (timeoutMs: number) => request<Result<GetOp<'/api/health'>>>('GET', '/api/health', undefined, timeoutMs)
