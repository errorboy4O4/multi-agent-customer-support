// The free backend sleeps when idle, and its first request can take a while (D13). The app asks
// GET /api/health every 5 s for up to 120 s before it shows anything that needs the API.
import { useEffect, useState } from 'react'
import { api } from '../api/client'

const POLL_MS = 5_000
const LIMIT_MS = 120_000
const QUIET_MS = 800 // an awake server answers well within this, so a quick check shows no message

export type WakeStatus = 'checking' | 'waking' | 'asleep' | 'awake'
export type Wake = { status: WakeStatus; retry: () => void }

const pause = (ms: number) => new Promise((done) => setTimeout(done, ms))

export function useWake(): Wake {
  const [status, setStatus] = useState<WakeStatus>('checking')
  const [round, setRound] = useState(0)

  useEffect(() => {
    let stopped = false
    const started = Date.now()
    const quiet = setTimeout(() => !stopped && setStatus((s) => (s === 'checking' ? 'waking' : s)), QUIET_MS)

    async function poll() {
      for (;;) {
        const tried = Date.now()
        try {
          await api.get('/api/health', POLL_MS * 2)
          if (!stopped) setStatus('awake')
          return
        } catch {
          // Not up yet (no answer, or 503 while the database starts): try again.
        }
        if (stopped) return
        if (Date.now() - started + POLL_MS > LIMIT_MS) return setStatus('asleep')
        setStatus('waking')
        await pause(Math.max(0, POLL_MS - (Date.now() - tried)))
        if (stopped) return
      }
    }
    poll()
    return () => {
      stopped = true
      clearTimeout(quiet)
    }
  }, [round])

  return {
    status,
    retry: () => {
      setStatus('waking')
      setRound((r) => r + 1)
    },
  }
}
