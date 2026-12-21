// What the chat does with a message that didn't get a reply (22 Dec 2026 review; D27). Pure
// functions, so `npm test` can check them without a browser. The words are never dropped: a
// failed message stays on screen with Copy and Retry, and the composer keeps whatever the
// customer typed meanwhile.

export type Line = { role: 'customer' | 'agent'; text: string }

export type Failure = {
  // 'no': the API refused it before saving anything. 'unknown': there was no answer, or the
  // server failed, so the turn may have run; the conversation must be read before a resend.
  saved: 'no' | 'unknown'
  retry: boolean // false when the same text would be refused again
  problem: string
}

export function failure(status: number, message: string, kind?: string): Failure {
  // 409 (a reply is still being written), 429 (a cap) and 422 (an invalid message) all come
  // before the message is saved (customer.py, models.py).
  if (status === 409 || status === 429) return { saved: 'no', retry: true, problem: message }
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

export const customerCount = (lines: readonly Line[]) => lines.filter((l) => l.role === 'customer').length

// Did a message reach the server? `before` is how many customer messages the conversation had
// when it was sent, so an earlier message with the same words ("yes") doesn't count.
export function wasSaved(history: readonly Line[], text: string, before: number): boolean {
  const mine = text.trim()
  return history
    .filter((l) => l.role === 'customer')
    .slice(before)
    .some((l) => l.text.trim() === mine)
}
