// How the chat sends a message, and what it does when no reply comes back (D27, D28). No React
// and no network of its own, so `npm test` can check it without a browser. The words are never
// dropped: a failed message stays on screen with Copy and Retry, and the composer keeps
// whatever the customer typed meanwhile.

export type Line = { role: 'customer' | 'agent'; text: string; message_id: string | null; reply_id: number | null }
export type Conversation = { messages: Line[]; answering: boolean; closed: boolean }

// The ID is made once, when the customer sends. Every resend carries the same one, and the
// server saves an ID once, so a copy that turns up late can't be answered twice (D28).
// `in_reply_to` is the last reply on screen when it was written, and a resend keeps that too: a
// "yes" that arrives late must not answer a question the customer hadn't seen (D34).
export type Message = { id: string; text: string; in_reply_to: number | null }

export function compose(text: string, screen: Line[]): Message {
  const last = screen.findLast((m) => m.role === 'agent')
  return { id: crypto.randomUUID(), text, in_reply_to: last?.reply_id ?? null }
}

// The unsent messages the server doesn't have. One that arrived after all is in the history, so
// listing it as unconfirmed too would show it twice.
export function notInHistory<M extends { id: string }>(unsent: M[], history: Line[]): M[] {
  return unsent.filter((u) => !history.some((m) => m.message_id === u.id))
}

export type Failure = {
  // 'no': the API refused it before saving anything. 'unknown': there was no answer, the
  // server failed, or it's busy with a message that may be this one, so the conversation has
  // to be read to find out.
  saved: 'no' | 'unknown'
  retry: boolean // false when the same text would be refused again
  problem: string
}

export function failure(status: number, message: string, kind?: string): Failure {
  // 429 (a cap) and 422 (an invalid message) come before the message is saved (customer.py,
  // models.py). A 409 means a turn is running or this message is already saved.
  if (status === 429) return { saved: 'no', retry: true, problem: message }
  if (status === 422) return { saved: 'no', retry: false, problem: invalid(message, kind) }
  return { saved: 'unknown', retry: true, problem: message }
}

function invalid(message: string, kind?: string): string {
  if (kind === 'string_too_long') return 'Messages can be up to 1,000 characters.'
  if (kind === 'string_unicode') return "The message contains a character that can't be stored."
  if (message.startsWith('Value error, ')) {
    const reason = message.slice('Value error, '.length)
    return reason.charAt(0).toUpperCase() + reason.slice(1) + '.'
  }
  return message
}

export type Attempt<A, C> =
  | { kind: 'answered'; answer: A }
  | { kind: 'saved'; conversation: C } // it's in the conversation, with or without a reply
  // `unconfirmed`: the conversation couldn't be read either, so it may have been saved.
  | { kind: 'unsent'; failure: Failure; unconfirmed: boolean; conversation: C | null }

// Send a message once, or find out that it already arrived. `recheck` is for a Retry: read the
// conversation first, and send nothing if the message is there or if it can't be read. The
// message can still arrive after that read; then the server refuses the second copy with a 409
// and the read below finds it. A chat handed to the team since then gets nothing more. A 401 is
// thrown: the session is gone.
export async function attempt<A, C extends Conversation>(
  mine: Message,
  api: { post: (mine: Message) => Promise<A>; read: () => Promise<C> },
  recheck: boolean,
): Promise<Attempt<A, C>> {
  const arrived = (c: C) => c.messages.some((m) => m.message_id === mine.id)
  if (recheck) {
    try {
      const conversation = await api.read()
      if (arrived(conversation)) return { kind: 'saved', conversation }
      if (conversation.closed) {
        const failure: Failure = { saved: 'no', retry: false, problem: 'This chat is closed.' }
        return { kind: 'unsent', failure, unconfirmed: false, conversation }
      }
    } catch (e) {
      return { kind: 'unsent', failure: asFailure(e), unconfirmed: true, conversation: null }
    }
  }
  try {
    return { kind: 'answered', answer: await api.post(mine) }
  } catch (e) {
    const failed = asFailure(e)
    if (failed.saved === 'no') return { kind: 'unsent', failure: failed, unconfirmed: false, conversation: null }
    try {
      const conversation = await api.read()
      if (arrived(conversation)) return { kind: 'saved', conversation }
      return { kind: 'unsent', failure: failed, unconfirmed: false, conversation }
    } catch (e) {
      asFailure(e) // passes a 401 on
      return { kind: 'unsent', failure: failed, unconfirmed: true, conversation: null }
    }
  }
}

function asFailure(e: unknown): Failure {
  const error = e as { status?: number; message?: string; kind?: string }
  if (error.status === 401) throw e
  return failure(error.status ?? 0, error.message ?? String(e), error.kind)
}

// Whether the customer's last message still has no reply: 'coming' while the server is writing
// one, 'missing' if it stopped without one. Used on every load, so a refresh keeps the note.
// 'missing' asks the customer to write again, which they can't do in a closed chat.
export function replyState(c: Conversation): 'coming' | 'missing' | null {
  if (c.messages.at(-1)?.role !== 'customer') return null
  if (c.answering) return 'coming'
  return c.closed ? null : 'missing'
}
