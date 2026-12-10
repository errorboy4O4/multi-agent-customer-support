// One conversation as the customer saw it (the API applies the chat's own history rule).
// The parent keys it by conversation, so a new selection starts from a fresh, empty state.
import { useEffect, useState } from 'react'
import { api, type HistoryMessage } from '../api/client'

export function Transcript({ conversationId }: { conversationId: number }) {
  const [messages, setMessages] = useState<HistoryMessage[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    api
      .get('/api/staff/conversations/{conversation_id}', { conversation_id: conversationId })
      .then((t) => live && setMessages(t.messages))
      .catch((e: Error) => live && setError(e.message))
    return () => {
      live = false
    }
  }, [conversationId])

  if (error) return <p className="alert" role="alert">{error}</p>
  if (!messages) return <p className="muted">Loading the conversation…</p>
  if (messages.length === 0) return <p className="muted">This conversation has no messages.</p>
  return (
    <ol className="transcript">
      {messages.map((m, i) => (
        <li key={i} className={`msg ${m.role === 'customer' ? 'you' : 'agent'}`}>
          <span className="sr-only">{m.role === 'customer' ? 'Customer: ' : 'Agent: '}</span>
          {m.text}
        </li>
      ))}
    </ol>
  )
}
