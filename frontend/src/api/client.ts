// The one place the app talks to the API (M6 plan, Task 6). Types come from schema.d.ts,
// which `npm run gen:api` generates from openapi.json, so a changed API breaks the build.
import type { components, paths } from './schema'

export type Customer = components['schemas']['Customer']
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

export const SESSION_LOST = 'The demo was reset. Pick a customer to start again.'
const UNREACHABLE = "Can't reach the demo server. Check your connection, then try again."

export class ApiError extends Error {
  readonly status: number // 0 when the request never got an answer
  readonly kind?: string // pydantic's error type on a 422, such as "string_too_long"

  constructor(status: number, message: string, kind?: string) {
    super(message)
    this.status = status
    this.kind = kind
  }
}

// App sets this once: a 401 anywhere means the session is gone (a reseed, a restart), so the
// token is cleared and the visitor goes back to the picker with SESSION_LOST.
let onSessionLost = () => {}
export function whenSessionLost(handler: () => void) {
  onSessionLost = handler
}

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
  const token = session.token()
  if (token) headers['X-Session-Token'] = token

  let response: Response
  try {
    response = await fetch(BASE + path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(timeoutMs),
    })
  } catch {
    throw new ApiError(0, UNREACHABLE)
  }

  if (response.status === 401) {
    session.end()
    onSessionLost()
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

// The wake screen's check has its own short timeout: a sleeping server can hold a request open.
export const checkHealth = (timeoutMs: number) => request<Result<GetOp<'/api/health'>>>('GET', '/api/health', undefined, timeoutMs)
