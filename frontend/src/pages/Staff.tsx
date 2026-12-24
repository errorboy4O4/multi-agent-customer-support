// The staff screens (M6 plan, Task 7): refund approvals and the handoff inbox. Staff sign in
// with Google first (M8; D22); the API checks the allowlist, and each decision records who made it.
import { useCallback, useEffect, useState } from 'react'
import { NavLink, Route, Routes, useNavigate, useParams } from 'react-router-dom'
import { api, STAFF_SIGNED_OUT, staffSession, whenStaffSignedOut, type Handoff, type Refund } from '../api/client'
import { GoogleSignIn } from '../components/GoogleSignIn'
import { Transcript } from '../components/Transcript'
import type { Wake } from '../components/useWake'
import { WakeScreen } from '../components/WakeScreen'
import { Wordmark } from '../components/Wordmark'
import { decisionText, refundStatus } from './refundLabels'

const REASONS: Record<string, string> = {
  angry: 'Customer upset',
  two_failed: 'Two failed attempts',
  damaged: 'Damaged item',
  technical: 'Technical problem',
  complaint: 'Complaint',
  cancellation: 'Cancellation',
  human_requested: 'Asked for a person',
}
const METHODS: Record<string, string> = { original_payment: 'Original payment', store_credit: 'Store credit' }

// "1299.00" -> "₹1,299.00", grouped the Indian way. The API sends an exact string, never a float.
function rupees(amount: string): string {
  const [whole, paise = '00'] = amount.split('.')
  return `₹${Number(whole).toLocaleString('en-IN')}.${paise}`
}

const when = new Intl.DateTimeFormat('en-IN', {
  day: 'numeric',
  month: 'short',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
  timeZone: 'Asia/Kolkata',
})

type Loaded = { refunds: Refund[] | null; handoffs: Handoff[] | null; error: string | null }
// `refreshing`: a newer load is on its way, so what these lists say may be out of date.
type Lists = Loaded & { refreshing: boolean; reload: () => void }

const NOTHING: Loaded = { refunds: null, handoffs: null, error: null }

function useLists(ready: boolean): Lists {
  // Kept with the sign-in that loaded them, so the next person to sign in on this page never
  // sees the last person's lists while their own load (D32).
  const token = staffSession.token()
  const [loaded, setLoaded] = useState<(Loaded & { token: string | null; round: number }) | null>(null)
  const [round, setRound] = useState(0)
  useEffect(() => {
    if (!ready) return
    let live = true
    Promise.all([api.get('/api/staff/refunds'), api.get('/api/staff/handoffs')])
      .then(([refunds, handoffs]) => live && setLoaded({ token, round, refunds, handoffs, error: null }))
      .catch(
        (e: Error) =>
          live && setLoaded((last) => ({ ...(last?.token === token ? last : NOTHING), token, round, error: e.message })),
      )
    return () => {
      live = false
    }
  }, [ready, token, round])
  const { refunds, handoffs, error } = loaded?.token === token ? loaded : NOTHING
  const refreshing = loaded?.token !== token || loaded.round !== round
  return { refunds, handoffs, error, refreshing, reload: useCallback(() => setRound((n) => n + 1), []) }
}

export function Staff({ wake }: { wake: Wake }) {
  const [email, setEmail] = useState(staffSession.email())
  const [notice, setNotice] = useState<string | null>(null)
  const signedIn = email !== null && staffSession.token() !== null
  const lists = useLists(wake.status === 'awake' && signedIn)
  const waiting = lists.refunds?.filter((r) => r.status === 'pending').length ?? 0

  // A 401 on a staff route (expired, signed out elsewhere, removed from the list): back to
  // sign-in, saying so. The customer's chat session isn't touched.
  useEffect(
    () =>
      whenStaffSignedOut(() => {
        setEmail(null)
        setNotice(STAFF_SIGNED_OUT)
      }),
    [],
  )

  async function signOut() {
    const token = staffSession.token()
    try {
      await api.post('/api/staff/logout')
    } catch {
      // Signed out on this device either way: the token is dropped below.
    }
    if (staffSession.token() !== token) return // someone else signed in while this was sent
    staffSession.end()
    setEmail(null)
    setNotice(null)
  }

  return (
    <div className="staff">
      <header className="bar">
        <Wordmark size={22} />
        {signedIn && (
          <nav aria-label="Staff">
            <NavLink to="/staff" end>
              Refund requests{waiting > 0 && <span className="n">{waiting}</span>}
            </NavLink>
            <NavLink to="/staff/handoffs">
              Handoffs{lists.handoffs && lists.handoffs.length > 0 && <span className="n">{lists.handoffs.length}</span>}
            </NavLink>
          </nav>
        )}
        {signedIn && (
          <span className="bar-note">
            Signed in as {email}{' '}
            <button type="button" className="ghost" onClick={signOut}>
              Sign out
            </button>
          </span>
        )}
      </header>
      <main>
        {wake.status !== 'awake' ? (
          <div className="head">
            <WakeScreen wake={wake} />
          </div>
        ) : !signedIn ? (
          <SignIn
            notice={notice}
            onSignedIn={(signedInAs) => {
              setNotice(null)
              setEmail(signedInAs)
            }}
          />
        ) : lists.error ? (
          <div className="head">
            <div className="alert" role="alert">
              <p>{lists.error}</p>
              <button type="button" className="ghost" onClick={lists.reload}>
                Try again
              </button>
            </div>
          </div>
        ) : (
          <Routes>
            <Route index element={<Approvals refunds={lists.refunds} refreshing={lists.refreshing} reload={lists.reload} />} />
            <Route path="handoffs/:id?" element={<Inbox handoffs={lists.handoffs} />} />
          </Routes>
        )}
      </main>
    </div>
  )
}

function SignIn({ notice, onSignedIn }: { notice: string | null; onSignedIn: (email: string) => void }) {
  const [error, setError] = useState<string | null>(null)
  const [checking, setChecking] = useState(false)

  const onCredential = useCallback(
    async (credential: string) => {
      setChecking(true)
      setError(null)
      try {
        const signed = await api.post('/api/staff/login', { credential })
        staffSession.start(signed.token, signed.email)
        onSignedIn(signed.email)
      } catch (e) {
        setError((e as Error).message)
      } finally {
        setChecking(false)
      }
    },
    [onSignedIn],
  )

  return (
    <div className="head sign-in">
      <h1>Staff sign-in</h1>
      <p>Sign in with a Google account on the staff list to approve refunds and read the handoff inbox.</p>
      {notice && !error && (
        <p className="alert info" role="status">
          {notice}
        </p>
      )}
      {error && (
        <p className="alert" role="alert">
          {error}
        </p>
      )}
      {checking ? <p className="muted">Checking your sign-in…</p> : <GoogleSignIn onCredential={onCredential} />}
    </div>
  )
}

type ApprovalsProps = { refunds: Refund[] | null; refreshing: boolean; reload: () => void }

function Approvals({ refunds, refreshing, reload }: ApprovalsProps) {
  const [deciding, setDeciding] = useState<number | null>(null)
  const [result, setResult] = useState<{ text: string; failed: boolean } | null>(null)

  async function decide({ id, refund_method }: Refund, action: 'approve' | 'reject') {
    setDeciding(id)
    setResult(null)
    try {
      const made =
        action === 'approve'
          ? await api.post('/api/staff/refunds/{request_id}/approve', { request_id: id })
          : await api.post('/api/staff/refunds/{request_id}/reject', { request_id: id })
      setResult({ text: decisionText(made, refund_method), failed: false })
    } catch (e) {
      setResult({ text: (e as Error).message, failed: true })
    } finally {
      setDeciding(null)
      reload()
    }
  }

  // Until the list has caught up, a request that was just decided still reads as waiting.
  const locked = deciding !== null || refreshing

  if (!refunds) return <p className="head muted">Loading refund requests…</p>
  const waiting = refunds.filter((r) => r.status === 'pending').length
  return (
    <>
      <div className="head">
        <h1>Refund requests</h1>
        <p>
          {refunds.length === 0
            ? 'No refund requests yet. When the agent raises one, it appears here.'
            : `${refunds.length} ${refunds.length === 1 ? 'request' : 'requests'}, ${waiting} waiting. Approving issues the refund shown, once.`}
        </p>
      </div>
      {result && (
        <p className={`decision ${result.failed ? 'failed' : ''}`} role="status">
          {result.text}
        </p>
      )}
      {refunds.length > 0 && (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>Request</th>
                <th>Order</th>
                <th>Customer</th>
                <th>Items</th>
                <th>Reason</th>
                <th>Refund to</th>
                <th className="num">Amount</th>
                <th>Requested</th>
                <th>Status</th>
                <th>Decided by</th>
                <th>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {refunds.map((r) => {
                const s = refundStatus(r)
                return (
                  <tr key={r.id}>
                    <td>{r.id}</td>
                    <td className="nowrap">{r.order_id}</td>
                    <td className="nowrap">{r.customer_name}</td>
                    <td className="items">{r.items.map((i) => `${i.product} (${i.size})`).join(', ')}</td>
                    <td className="reason">{r.reason}</td>
                    <td className="nowrap">{METHODS[r.refund_method] ?? r.refund_method}</td>
                    <td className="num">{rupees(r.amount_inr)}</td>
                    <td className="nowrap muted">{when.format(new Date(r.created_at))}</td>
                    <td>
                      <span className={`label ${s.tone}`}>{s.label}</span>
                    </td>
                    <td className="nowrap muted">{r.decided_by ?? ''}</td>
                    <td>
                      {r.status === 'pending' && (
                        <div className="actions">
                          <button type="button" disabled={locked} onClick={() => decide(r, 'approve')}>
                            Approve
                          </button>
                          <button
                            type="button"
                            className="quiet"
                            disabled={locked}
                            onClick={() => decide(r, 'reject')}
                          >
                            Reject
                          </button>
                        </div>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}

// No Order column: create_handoff takes only a reason and a summary (D7), so v1 never sets a
// handoff's order; the summary names it. The detail line still shows one if it's ever set.
function Inbox({ handoffs }: { handoffs: Handoff[] | null }) {
  const { id } = useParams()
  const navigate = useNavigate()
  if (!handoffs) return <p className="head muted">Loading handoffs…</p>
  const open = handoffs.find((h) => h.id === id) ?? null

  return (
    <>
      <div className="head">
        <h1>Handoffs</h1>
        <p>
          {handoffs.length === 0
            ? 'No handoffs yet. When the agent passes a chat to the team, it appears here.'
            : `${handoffs.length} ${handoffs.length === 1 ? 'conversation' : 'conversations'} passed to the team. Pick one to read it.`}
        </p>
      </div>
      {handoffs.length > 0 && (
        <div className="inbox">
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Handoff</th>
                  <th>Customer</th>
                  <th>Reason</th>
                  <th>Received</th>
                </tr>
              </thead>
              <tbody>
                {handoffs.map((h) => (
                  <tr key={h.id} className={h.id === id ? 'selected' : undefined}>
                    <td>
                      <button
                        type="button"
                        className="link"
                        aria-current={h.id === id ? 'true' : undefined}
                        onClick={() => navigate(`/staff/handoffs/${h.id}`)}
                      >
                        {h.id}
                      </button>
                    </td>
                    <td className="nowrap">{h.customer_name}</td>
                    <td className="nowrap">{REASONS[h.reason] ?? h.reason}</td>
                    <td className="nowrap muted">{when.format(new Date(h.created_at))}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <section className="detail" aria-label="Selected handoff">
            {open ? (
              <>
                <h2>
                  {open.id}, {open.customer_name}
                </h2>
                <p className="muted">
                  {REASONS[open.reason] ?? open.reason}
                  {open.order_id ? `, about ${open.order_id}` : ''}. Received {when.format(new Date(open.created_at))}.
                </p>
                <h3>Summary</h3>
                <p className="summary">{open.summary}</p>
                <h3>Conversation</h3>
                {open.conversation_id === null ? (
                  <p className="muted">This handoff has no conversation attached.</p>
                ) : (
                  <Transcript key={open.conversation_id} conversationId={open.conversation_id} />
                )}
              </>
            ) : (
              <p className="muted">{id ? `There's no handoff ${id}.` : 'Pick a handoff to see its summary and conversation.'}</p>
            )}
          </section>
        </div>
      )}
    </>
  )
}
