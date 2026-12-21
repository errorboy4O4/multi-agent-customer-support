// What the wake screen says while GET /api/health keeps failing (22 Dec 2026 review; D27).
// Pure, so `npm test` checks it. The first message never guesses: "Connecting to the demo".
// Only after two failed checks does it say which side the problem is on.

// How a health check failed: no answer within its timeout (a sleeping Render service holds
// the request while it starts), an answer with an error status (Render's 502 page, or our
// 503 while the database starts), or a failure at once (no network, DNS).
export type CheckFailure = 'timeout' | 'http' | 'network'
export type Waiting = 'connecting' | 'offline' | 'starting'

export function waitingStatus(failures: readonly CheckFailure[], online: boolean): Waiting {
  if (failures.length < 2) return 'connecting'
  const latest = failures.slice(-2)
  if (!online || latest.every((f) => f === 'network')) return 'offline'
  return 'starting'
}
