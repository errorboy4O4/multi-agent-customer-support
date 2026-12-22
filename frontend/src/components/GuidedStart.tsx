// The guided demo's card while the server wakes (D31): pick a first question, see what it
// shows, and start. It stays in place once the server answers, so nothing moves under a tap.
import guided from '../demo/guided.json'

// Only the questions with an `about` line: "Ask for a person" would close the chat at once.
const OPENERS = guided.suggestions.filter((s) => s.about)

type Props = {
  question: string | null
  onPick: (question: string | null) => void
  onStart: () => void
  queued: boolean // start was pressed; the chat opens when the server is ready
  disabled: boolean
}

export function GuidedStart({ question, onPick, onStart, queued, disabled }: Props) {
  const picked = OPENERS.find((s) => s.text === question)
  return (
    <section className="guided" aria-labelledby="guided">
      <h2 id="guided">Guided demo</h2>
      <p>Pick a first question to ask as {guided.customer.name}. You can edit it before you send it.</p>
      <div className="suggest" role="group" aria-label="First question">
        {OPENERS.map((s) => (
          <button
            key={s.label}
            type="button"
            aria-pressed={s === picked}
            disabled={disabled}
            onClick={() => onPick(s === picked ? null : s.text)}
          >
            {s.label}
          </button>
        ))}
      </div>
      <div aria-live="polite">
        {picked && (
          <div className="preview">
            <p className="msg you">{picked.text}</p>
            <p>{picked.about}</p>
          </div>
        )}
      </div>
      <button type="button" className="send" disabled={disabled || queued} aria-busy={queued || disabled} onClick={onStart}>
        {queued ? 'Opens when the server is ready…' : picked ? 'Start with this question' : 'Start the guided demo'}
      </button>
    </section>
  )
}
