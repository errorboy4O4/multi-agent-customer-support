// Where the site opens: the wordmark, the guided demo's customer (D27), then all the demo
// customers (M6 plan, Task 6).
import { useEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { api, session, type Customer } from '../api/client'
import { DataNotice } from '../components/DataNotice'
import { WakeScreen } from '../components/WakeScreen'
import type { Wake } from '../components/useWake'
import { Wordmark } from '../components/Wordmark'
import guided from '../demo/guided.json'

export function Picker({ wake }: { wake: Wake }) {
  const navigate = useNavigate()
  const location = useLocation()
  // The reset notice arrives once in the router state. Keep it for this visit, then drop it
  // from the history entry: the browser keeps that state, so a reload would show it again.
  const [notice] = useState((location.state as { notice?: string } | null)?.notice)
  useEffect(() => {
    if (location.state) navigate(location.pathname, { replace: true, state: null })
  }, [location.state, location.pathname, navigate])
  const [customers, setCustomers] = useState<Customer[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [round, setRound] = useState(0)
  const [starting, setStarting] = useState<number | null>(null)

  useEffect(() => {
    if (wake.status !== 'awake') return
    let live = true
    api
      .get('/api/customers')
      .then((list) => live && setCustomers(list))
      .catch((e: Error) => live && setError(e.message))
    return () => {
      live = false
    }
  }, [wake.status, round])

  // Shown only if the API still lists that customer under that name.
  const featured = customers?.find((c) => c.id === guided.customer.id && c.name === guided.customer.name)

  async function start(customer: Customer) {
    setStarting(customer.id)
    setError(null)
    try {
      const created = await api.post('/api/sessions', { customer_id: customer.id })
      session.start(created.token, created.customer_name)
      navigate('/chat')
    } catch (e) {
      setError((e as Error).message)
      setStarting(null)
    }
  }

  return (
    <main className="landing">
      <div className="landing-inner">
        <h1 className="landing-mark">
          <Wordmark size={64} animate />
        </h1>
        <p className="lede">
          Customer support for a fictional Indian fashion store. Start the guided demo, or pick any demo customer to chat
          as.
        </p>
        {notice && (
          <p className="alert info" role="status">
            {notice}
          </p>
        )}
        {wake.status !== 'awake' ? (
          <WakeScreen wake={wake} />
        ) : error ? (
          <div className="alert" role="alert">
            <p>{error}</p>
            <button
              type="button"
              className="ghost"
              onClick={() => {
                setError(null)
                if (!customers) setRound((r) => r + 1)
              }}
            >
              {customers ? 'Dismiss' : 'Try again'}
            </button>
          </div>
        ) : null}
        {wake.status === 'awake' && !customers && !error && <p className="muted">Loading customers…</p>}
        {featured && (
          <section className="guided" aria-labelledby="guided">
            <h2 id="guided">Guided demo</h2>
            <p>
              Chat as {featured.name}. The chat suggests questions to try: tracking an order, a size exchange, a refund,
              Hinglish and asking for a person.
            </p>
            <button
              type="button"
              className="send"
              disabled={starting !== null}
              aria-busy={starting === featured.id}
              onClick={() => start(featured)}
            >
              Start the guided demo
            </button>
          </section>
        )}
        {customers && (
          <section aria-labelledby="chat-as">
            <h2 id="chat-as">{featured ? 'Or chat as any demo customer' : 'Chat as'}</h2>
            <div className="people">
              {customers.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  disabled={starting !== null}
                  aria-busy={starting === c.id}
                  onClick={() => start(c)}
                >
                  {c.name}
                </button>
              ))}
            </div>
          </section>
        )}
        <DataNotice />
      </div>
    </main>
  )
}
