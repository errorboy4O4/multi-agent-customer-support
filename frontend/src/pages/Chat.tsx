// The chat (M6 plan, Task 6). The customer and the conversation come from the session token;
// the page never names either. A message that gets no reply stays on screen as "not sent"
// with Copy and Retry, and the guided demo's customer gets suggested questions (D27). A question
// picked while the server woke starts in the message box, for the customer to send (D31).
import { useEffect, useRef, useState, type KeyboardEvent, type SubmitEvent } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { ApiError, chatSession, session, type ChatMessage } from '../api/client'
import { attempt, compose, notInHistory, replyState, type Message } from '../chat/outbox'
import { DataNotice } from '../components/DataNotice'
import { Wordmark } from '../components/Wordmark'
import guided from '../demo/guided.json'
import { openingText } from '../demo/opening'

const MAX_LENGTH = 1000 // the API's limit (MAX_MESSAGE_LENGTH)

const UNCONFIRMED = 'Delivery unconfirmed. Retry will check whether your message was received before sending it again.'
const WAITING = {
  coming: 'Your last message reached us. The reply is not in yet; check again in a moment.',
  missing: "Your last message reached us, but it didn't get a reply. Please ask again.",
}

// A message that didn't get a reply. It keeps its ID, so Retry can't have it saved twice (D28).
type Unsent = Message & { problem: string; retry: boolean; unconfirmed: boolean }

export function Chat() {
  const navigate = useNavigate()
  const location = useLocation()
  const name = session.customerName() ?? 'a demo customer'
  const [chat] = useState(chatSession)
  // The question arrives once in the router state, like the picker's notice: keep it for this
  // visit, then drop it from the history entry, or a reload would fill the box again.
  const [opening] = useState(() => openingText(location.state, name, guided.customer))
  useEffect(() => {
    if (location.state) navigate(location.pathname, { replace: true, state: null })
  }, [location.state, location.pathname, navigate])
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [loaded, setLoaded] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [round, setRound] = useState(0)
  const [closed, setClosed] = useState(false)
  const [text, setText] = useState(opening)
  const [busy, setBusy] = useState(false)
  const [unsent, setUnsent] = useState<Unsent[]>([])
  const [waiting, setWaiting] = useState<ReturnType<typeof replyState>>(null) // the last message has no reply
  const [copied, setCopied] = useState<string | null>(null)
  const end = useRef<HTMLDivElement>(null)
  const box = useRef<HTMLTextAreaElement>(null)
  // `busy` only changes on the next render, so two quick Enters could both pass it; a ref can't.
  const sending = useRef(false)

  useEffect(() => {
    let live = true
    chat
      .read()
      .then((history) => {
        if (!live) return
        show(history)
        setLoaded(true)
        setLoadError(null)
      })
      .catch((e: ApiError) => live && e.status !== 401 && setLoadError(e.message))
    return () => {
      live = false
    }
  }, [chat, round])

  useEffect(() => {
    end.current?.scrollIntoView({ block: 'end' })
  }, [messages, busy, unsent, waiting])

  useEffect(() => {
    if (!loaded || !box.current) return
    box.current.focus()
    box.current.setSelectionRange(box.current.value.length, box.current.value.length)
  }, [loaded])

  function leave() {
    session.end()
    navigate('/')
  }

  // Show the conversation as the server has it, on a load, a refresh or a check.
  function show(history: Awaited<ReturnType<typeof chat.read>>) {
    setMessages(history.messages)
    setClosed(history.closed)
    setWaiting(replyState(history))
    setUnsent((u) => notInHistory(u, history.messages))
  }

  // One message through the normal agent path. The composer is never touched here, so what the
  // customer typed while waiting stays in the box, and a failed message stays on screen.
  async function deliver(mine: Message, recheck = false) {
    if (sending.current || !mine.text.trim()) return
    sending.current = true
    setBusy(true)
    setUnsent((u) => u.filter((x) => x.id !== mine.id))
    setMessages((m) => [...m, { role: 'customer', text: mine.text, message_id: mine.id, reply_id: null }])
    try {
      const result = await attempt(mine, chat, recheck)
      if (result.kind === 'answered') {
        const { reply, reply_id, closed } = result.answer
        setMessages((m) => [...m, { role: 'agent', text: reply, message_id: null, reply_id }])
        setClosed(closed)
        setWaiting(null) // not before: a message that fails leaves the last one's note up
        return
      }
      if (result.conversation) show(result.conversation)
      else setMessages((m) => m.filter((x) => x.message_id !== mine.id)) // only this bubble
      if (result.kind === 'unsent') {
        const { failure, unconfirmed } = result
        const problem = unconfirmed ? UNCONFIRMED : `Not sent. ${failure.problem}`
        setUnsent((u) => [...u, { ...mine, problem, retry: failure.retry, unconfirmed }])
      }
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 401)) throw e // on a 401 App goes to the picker
    } finally {
      sending.current = false
      setBusy(false)
    }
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
      show(await chat.read())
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
    deliver(compose(sent, messages))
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
              {opening
                ? 'Your question is in the box below. Edit it if you like, then press Send.'
                : suggestions.length > 0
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
          {waiting && !busy && (
            <p className="unsent-why info" role="status">
              <span>{WAITING[waiting]}</span>
              {waiting === 'coming' && (
                <button type="button" className="ghost" onClick={checkReply}>
                  Check again
                </button>
              )}
            </p>
          )}
          {unsent.map((u) => (
            <div key={u.id} className="unsent">
              <p className="msg you failed">
                <span className="sr-only">You ({u.unconfirmed ? 'delivery unconfirmed' : 'not sent'}): </span>
                {u.text}
              </p>
              <p className="unsent-why" role="alert">
                <span>{u.problem}</span>
                <span className="unsent-actions">
                  <button type="button" className="ghost" onClick={() => copy(u)}>
                    {copied === u.id ? 'Copied' : 'Copy'}
                  </button>
                  {u.retry && (
                    <button type="button" className="ghost" onClick={() => deliver(u, true)} disabled={busy || closed}>
                      Retry
                    </button>
                  )}
                  <button
                    type="button"
                    className="ghost"
                    onClick={() => setUnsent((list) => list.filter((x) => x.id !== u.id))}
                    aria-label={`Dismiss this ${u.unconfirmed ? 'unconfirmed' : 'unsent'} message`}
                  >
                    Dismiss
                  </button>
                </span>
              </p>
            </div>
          ))}
          {busy && <p className="msg agent pending">Replying…</p>}
          <div ref={end} />
        </div>
      </main>

      {closed ? (
        <div className="composer closed">
          <p>This chat is closed. Staff can review it but can't reply.</p>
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
                  onClick={() => deliver(compose(s.text, messages))}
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
