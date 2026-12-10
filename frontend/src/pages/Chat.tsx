// The chat (M6 plan, Task 6). The customer and the conversation come from the session token;
// the page never names either.
import { useEffect, useRef, useState, type KeyboardEvent, type SubmitEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, ApiError, session, type HistoryMessage } from '../api/client'
import { DataNotice } from '../components/DataNotice'
import { Wordmark } from '../components/Wordmark'

const MAX_LENGTH = 1000 // the API's limit (MAX_MESSAGE_LENGTH)

// What to tell the customer when a message is refused. A refused message isn't saved (409, 422,
// 429), so it goes back into the box to send again.
function refusal(e: unknown): string {
  if (!(e instanceof ApiError)) return 'Something went wrong. Try sending again.'
  if (e.status === 422 && e.kind === 'string_too_long') return 'Messages can be up to 1,000 characters.'
  if (e.status === 422 && e.kind === 'string_unicode') return "The message contains a character that can't be stored."
  if (e.status === 422 && e.message.startsWith('Value error, ')) {
    const reason = e.message.slice('Value error, '.length)
    return reason.charAt(0).toUpperCase() + reason.slice(1) + '.'
  }
  return e.message // 409 and 429 carry the API's own words
}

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
  const [error, setError] = useState<string | null>(null)
  const end = useRef<HTMLDivElement>(null)
  const box = useRef<HTMLTextAreaElement>(null)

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
  }, [messages, busy, error]) // an error grows the composer, so scroll again

  useEffect(() => {
    if (loaded) box.current?.focus()
  }, [loaded])

  function leave() {
    session.end()
    navigate('/')
  }

  async function send(event?: SubmitEvent<HTMLFormElement>) {
    event?.preventDefault()
    const sent = text
    if (busy || !sent.trim()) return
    setBusy(true)
    setError(null)
    setText('')
    setMessages((m) => [...m, { role: 'customer', text: sent }])
    try {
      const answer = await api.post('/api/chat', { text: sent })
      setMessages((m) => [...m, { role: 'agent', text: answer.reply }])
      setClosed(answer.closed)
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return // App has gone back to the picker
      setMessages((m) => m.slice(0, -1))
      setText((current) => current || sent)
      setError(refusal(e))
    } finally {
      setBusy(false)
    }
  }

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
          {loaded && messages.length === 0 && <p className="empty">Ask about an order, a return or a refund.</p>}
          {messages.map((m, i) => (
            <p key={i} className={`msg ${m.role === 'customer' ? 'you' : 'agent'}`}>
              <span className="sr-only">{m.role === 'customer' ? 'You: ' : 'Support: '}</span>
              {m.text}
            </p>
          ))}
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
          {error && (
            <p className="alert" role="alert">
              {error}
            </p>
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
