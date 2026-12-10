import type { Wake } from './useWake'

// What the landing screen shows in place of the customer list until the server answers.
export function WakeScreen({ wake }: { wake: Wake }) {
  if (wake.status === 'asleep') {
    return (
      <div className="wake" role="status">
        <p>The demo server is still waking up.</p>
        <button type="button" className="ghost" onClick={wake.retry}>
          Retry
        </button>
      </div>
    )
  }
  return (
    <div className="wake" role="status" aria-live="polite">
      {wake.status === 'waking' && (
        <p>Starting the demo server. It sleeps when nobody's using it, so the first visit takes longer.</p>
      )}
    </div>
  )
}
