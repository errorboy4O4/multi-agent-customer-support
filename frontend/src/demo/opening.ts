// The question a visitor picks on the wake screen, and how it reaches the chat (D31). It
// travels in the router's state to one page, addressed to the guided customer, and only ever
// fills the message box: nothing here can send it. Pure, so `npm test` checks it.
export type Person = { id: number; name: string }
export type Opening = { customer: string; text: string }

// What starting a chat needs from the page: make a session, keep it, open the chat page.
type Steps = {
  signal: AbortSignal // aborted when the visitor leaves the page before the session is made
  create: (customerId: number) => Promise<{ token: string; customer_name: string }>
  begin: (token: string, customerName: string) => void
  open: (state: { opening: Opening } | null) => void
}

export async function startChat(customer: Person, question: string | null, guided: Person, steps: Steps): Promise<void> {
  const created = await steps.create(customer.id)
  // They may be in another chat by now: don't replace its session (D32).
  if (steps.signal.aborted) return
  steps.begin(created.token, created.customer_name)
  // The questions are about the guided customer's orders, so they go to that session only.
  const theirs = customer.id === guided.id && created.customer_name === guided.name
  steps.open(question && theirs ? { opening: { customer: guided.name, text: question } } : null)
}

/** The text the message box starts with: the question, in the guided customer's chat only. */
export function openingText(state: unknown, customerName: string, guided: Person): string {
  const opening = (state as { opening?: Partial<Opening> | null } | null | undefined)?.opening
  if (customerName !== guided.name || opening?.customer !== guided.name) return ''
  return typeof opening.text === 'string' ? opening.text : ''
}
