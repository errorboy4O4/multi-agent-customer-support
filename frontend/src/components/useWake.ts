// The free backend sleeps when idle, and its first request can take a while (D13). The app asks
// GET /api/health every 5 s for up to 120 s before it shows anything that needs the API. While
// it waits, it says "connecting" first, and only after two failed checks whether the visitor
// looks offline or the server is still starting (D27).
import { useEffect, useState } from 'react'
import { ApiError, checkHealth } from '../api/client'
import { waitingStatus, type CheckFailure } from './wakeStatus'

const POLL_MS = 5_000
const LIMIT_MS = 120_000
const QUIET_MS = 800 // an awake server answers well within this, so a quick check shows no message

export type WakeStatus = 'checking' | 'connecting' | 'offline' | 'starting' | 'awake'
// `stopped`: the 120 s ran out; the screen offers a retry and says what the last checks showed.
export type Wake = { status: WakeStatus; stopped: boolean; retry: () => void }

const pause = (ms: number) => new Promise((done) => setTimeout(done, ms))

function kindOf(e: unknown): CheckFailure {
  if (e instanceof ApiError && e.status === 0) return e.reason ?? 'network'
  return 'http'
}

export function useWake(): Wake {
  const [status, setStatus] = useState<WakeStatus>('checking')
  const [stopped, setStopped] = useState(false)
  const [round, setRound] = useState(0)

  useEffect(() => {
    let done = false
    const started = Date.now()
    const failures: CheckFailure[] = []
    const quiet = setTimeout(() => !done && setStatus((s) => (s === 'checking' ? 'connecting' : s)), QUIET_MS)

    async function poll() {
      for (;;) {
        const tried = Date.now()
        try {
          await checkHealth(POLL_MS * 2)
          if (!done) setStatus('awake')
          return
        } catch (e) {
          failures.push(kindOf(e))
        }
        if (done) return
        setStatus(waitingStatus(failures, navigator.onLine))
        if (Date.now() - started + POLL_MS > LIMIT_MS) return setStopped(true)
        await pause(Math.max(0, POLL_MS - (Date.now() - tried)))
        if (done) return
      }
    }
    poll()
    return () => {
      done = true
      clearTimeout(quiet)
    }
  }, [round])

  return {
    status,
    stopped,
    retry: () => {
      setStopped(false)
      setStatus('connecting')
      setRound((r) => r + 1)
    },
  }
}
