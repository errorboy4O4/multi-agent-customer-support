// The chat (M6 plan, Task 6). The customer and the conversation come from the session token;
// the page never names either. A message that gets no reply stays on screen as "not sent"
// with Copy and Retry, and the guided demo's customer gets suggested questions (D27).
import { useEffect, useRef, useState, type KeyboardEvent, type SubmitEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, ApiError, session, type HistoryMessage } from '../api/client'
import { customerCount, failure, wasSaved } from '../chat/outbox'
import { DataNotice } from '../components/DataNotice'
import { Wordmark } from '../components/Wordmark'
import guided from '../demo/guided.json'

const MAX_LENGTH = 1000 // the API's limit (MAX_MESSAGE_LENGTH)

// With no answer at all (status 0), or a server error, the turn may still have run. The page
// reads the conversation before it offers a resend, so a refund's "yes" isn't sent twice.
const UNCONFIRMED = "We couldn't tell whether this reached us. Retry checks the conversation first."
const ARRIVED = 'Your last message reached us. The reply is not in yet; check again in a moment.'

// A message that didn't get a reply. `before` is how many customer messages the conversation
// had when it was sent; `check` means delivery is unknown, so Retry reads the chat first.
type Unsent = { id: number; text: string; problem: string; retry: boolean; check: boolean; before: number }

export function Chat() {
  const navigate = useNavigate()
  const name = session.customerName() ?? 'a demo customer'
  const [messages, setMessages] = useState<HistoryMessage[]>([])
  const [loaded, setLoaded] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [round, setRound] = useState(0)
  const [closed, setClosed] = useState(false)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [unsent, setUnsent] = useState<Unsent[]>([])
  const [pendingReply, setPendingReply] = useState(false) // saved, but the reply isn't in yet
  const [copied, setCopied] = useState<number | null>(null)
  const nextId = useRef(0)
  const end = useRef<HTMLDivElement>(null)
  const box = useRef<HTMLTextAreaElement>(null)
  // `busy` only changes on the next render, so two quick Enters could both pass it; a ref can't.
  const sending = useRef(false)

  useEffect(() => {
    let live = true
    api
      .get('/api/chat')
      .then((history) => {
        if (!live) return
        setMessages(history.messages)
        setClosed(history.closed)
        setLoaded(true)
        setLoadError(null)
      })
      .catch((e: ApiError) => live && e.status !== 401 && setLoadError(e.message))
    return () => {
      live = false
    }
  }, [round])

  useEffect(() => {
    end.current?.scrollIntoView({ block: 'end' })
  }, [messages, busy, unsent, pendingReply])

  useEffect(() => {
    if (loaded) box.current?.focus()
  }, [loaded])

  function leave() {
    session.end()
    navigate('/')
  }

  // Read the saved conversation and say whether `text` is in it after the first `before`
  // customer messages. null: the conversation couldn't be read either.
  async function arrived(text: string, before: number): Promise<boolean | null> {
    try {
      const history = await api.get('/api/chat')
      setMessages(history.messages)
      setClosed(history.closed)
      const saved = wasSaved(history.messages, text, before)
      // Saved with no reply after it: the turn may still be running on the server.
      setPendingReply(saved && history.messages.at(-1)?.role === 'customer')
      return saved
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) throw e
      return null
    }
  }

  // One message through the normal agent path. The composer is never touched here, so what the
  // customer typed while waiting stays in the box, and a failed message stays on screen.
  async function deliver(sent: string) {
    if (sending.current || !sent.trim()) return
    sending.current = true
    setBusy(true)
    setPendingReply(false)
    const before = customerCount(messages)
    const mine: HistoryMessage = { role: 'customer', text: sent }
    setMessages((m) => [...m, mine])
    try {
      const answer = await api.post('/api/chat', { text: sent })
      setMessages((m) => [...m, { role: 'agent', text: answer.reply }])
      setClosed(answer.closed)
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return // App has gone back to the picker
      setMessages((m) => m.filter((x) => x !== mine)) // only this bubble, never a reply
      const f = e instanceof ApiError ? failure(e.status, e.message, e.kind) : failure(0, String(e))
      let check = false
      if (f.saved === 'unknown') {
        const found = await arrived(sent, before).catch(() => true) // a 401 has left the page
        if (found === true) return // it was saved: the conversation now shows it
        check = found === null
      }
      const id = nextId.current++
      setUnsent((u) => [...u, { id, text: sent, problem: check ? UNCONFIRMED : f.problem, retry: f.retry, check, before }])
    } finally {
      sending.current = false
      setBusy(false)
    }
  }

  async function retry(item: Unsent) {
    if (sending.current) return
    if (item.check) {
      // Delivery was never confirmed: read the conversation before sending anything again.
      sending.current = true
      setBusy(true)
      const found = await arrived(item.text, item.before)
        .catch(() => true)
        .finally(() => {
          sending.current = false
          setBusy(false)
        })
      if (found === null) return // still can't tell; the bubble stays as it is
      setUnsent((u) => u.filter((x) => x.id !== item.id))
      if (found) return
    } else {
      setUnsent((u) => u.filter((x) => x.id !== item.id))
    }
    await deliver(item.text)
  }

  async function copy(item: Unsent) {
    try {
      await navigator.clipboard.writeText(item.text)
      setCopied(item.id)
      setTimeout(() => setCopied((c) => (c === item.id ? null : c)), 2000)
    } catch {
      // No clipboard access (an old browser, a denied permission): the text is still on screen.
    }
  }

  async function checkReply() {
    if (sending.current) return
    sending.current = true
    setBusy(true)
    try {
      const history = await api.get('/api/chat')
      setMessages(history.messages)
      setClosed(history.closed)
      setPendingReply(history.messages.at(-1)?.role === 'customer')
    } catch {
      // Leave the note up; the customer can check again.
    } finally {
      sending.current = false
      setBusy(false)
    }
  }

  function send(event?: SubmitEvent<HTMLFormElement>) {
    event?.preventDefault()
    const sent = text
    if (sending.current || !sent.trim()) return
    setText('')
    deliver(sent)
  }

  const suggestions = name === guided.customer.name && !closed ? guided.suggestions : []

  function onKey(event: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter sends; Shift+Enter starts a new line.
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      send()
    }
  }

  return (
    <div className="chat">
      <header className="top">
        <div className="top-inner">
          <Wordmark size={26} />
          <div className="who">
            <span>
              <span className="as">Chatting as </span>
              <strong>{name}</strong>
            </span>
            <button type="button" className="ghost" onClick={leave} aria-label="Switch customer">
              Switch<span className="long"> customer</span>
            </button>
          </div>
        </div>
      </header>

      <main className="log" aria-label="Conversation">
        <div className="log-inner" role="log" aria-live="polite">
          {loadError && (
            <div className="alert" role="alert">
              <p>{loadError}</p>
              <button type="button" className="ghost" onClick={() => setRound((r) => r + 1)}>
                Try again
              </button>
            </div>
          )}
          {loaded && messages.length === 0 && (
            <p className="empty">
              {suggestions.length > 0
                ? 'Pick a question below to see the agents at work, or type your own.'
                : 'Ask about an order, a return or a refund.'}
            </p>
          )}
          {messages.map((m, i) => (
            <p key={i} className={`msg ${m.role === 'customer' ? 'you' : 'agent'}`}>
              <span className="sr-only">{m.role === 'customer' ? 'You: ' : 'Support: '}</span>
              {m.text}
            </p>
          ))}
          {unsent.map((u) => (
            <div key={u.id} className="unsent">
              <p className="msg you failed">
                <span className="sr-only">You (not sent): </span>
                {u.text}
              </p>
              <p className="unsent-why" role="alert">
                <span>Not sent. {u.problem}</span>
                <span className="unsent-actions">
                  <button type="button" className="ghost" onClick={() => copy(u)}>
                    {copied === u.id ? 'Copied' : 'Copy'}
                  </button>
                  {u.retry && (
                    <button type="button" className="ghost" onClick={() => retry(u)} disabled={busy || closed}>
                      Retry
                    </button>
                  )}
                  <button
                    type="button"
                    className="ghost"
                    onClick={() => setUnsent((list) => list.filter((x) => x.id !== u.id))}
                    aria-label="Dismiss this unsent message"
                  >
                    Dismiss
                  </button>
                </span>
              </p>
            </div>
          ))}
          {pendingReply && !busy && (
            <p className="unsent-why info" role="status">
              <span>{ARRIVED}</span>
              <button type="button" className="ghost" onClick={checkReply}>
                Check again
              </button>
            </p>
          )}
          {busy && <p className="msg agent pending">Replying…</p>}
          <div ref={end} />
        </div>
      </main>

      {closed ? (
        <div className="composer closed">
          <p>This chat is closed.</p>
          <button type="button" className="send" onClick={leave}>
            Start a new chat
          </button>
        </div>
      ) : (
        <form className="composer" onSubmit={send}>
          <DataNotice />
          {suggestions.length > 0 && (
            <div className="suggest" role="group" aria-label="Suggested questions">
              {suggestions.map((s) => (
                <button
                  key={s.label}
                  type="button"
                  title={s.text}
                  disabled={busy || !loaded}
                  onClick={() => deliver(s.text)}
                >
                  {s.label}
                </button>
              ))}
            </div>
          )}
          <div className="row">
            <textarea
              ref={box}
              rows={1}
              value={text}
              maxLength={MAX_LENGTH}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={onKey}
              aria-label="Your message"
              placeholder="Type your message"
              disabled={!loaded}
            />
            <button type="submit" className="send" disabled={busy || !loaded || !text.trim()}>
              Send
            </button>
          </div>
          {text.length > MAX_LENGTH - 100 && (
            <p className="count">
              {text.length} of {MAX_LENGTH.toLocaleString('en-IN')} characters
            </p>
          )}
        </form>
      )}
    </div>
  )
}
