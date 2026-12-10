// The one place the app talks to the API (M6 plan, Task 6). Types come from schema.d.ts,
// which `npm run gen:api` generates from openapi.json, so a changed API breaks the build.
import type { components, paths } from './schema'

export type Customer = components['schemas']['Customer']
export type HistoryMessage = components['schemas']['HistoryMessage']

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
type GetResult<P extends GetPath> = Json<NonNullable<paths[P]['get']>['responses'][200]>
type PostResult<P extends PostPath> = Json<NonNullable<paths[P]['post']>['responses'][200]>
type PostBody<P extends PostPath> = Json<NonNullable<NonNullable<paths[P]['post']>['requestBody']>>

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
  get: <P extends GetPath>(path: P, timeoutMs?: number) => request<GetResult<P>>('GET', path, undefined, timeoutMs),
  post: <P extends PostPath>(path: P, body: PostBody<P>) => request<PostResult<P>>('POST', path, body),
}
