import type { Wake } from './useWake'

// What the landing screen shows in place of the customer list until the server answers. It
// says "connecting" first and names a cause only after repeated failed checks (D27).
const WAITING = {
  checking: null,
  connecting: 'Connecting to the demo…',
  offline: "Can't reach the demo server. Check your internet connection; this page keeps trying.",
  starting:
    "The demo server is starting. It sleeps after 15 minutes without visitors, so this can take 30–40 seconds.",
  awake: null,
} as const

const STOPPED = {
  offline: "Still can't reach the demo server. Check your internet connection, then retry.",
  other: "The demo server isn't answering yet. Try again in a minute.",
}

export function WakeScreen({ wake }: { wake: Wake }) {
  if (wake.stopped) {
    return (
      <div className="wake" role="status">
        <p>{wake.status === 'offline' ? STOPPED.offline : STOPPED.other}</p>
        <button type="button" className="ghost" onClick={wake.retry}>
          Retry
        </button>
      </div>
    )
  }
  const message = WAITING[wake.status]
  return (
    <div className="wake" role="status" aria-live="polite">
      {message && <p>{message}</p>}
    </div>
  )
}
