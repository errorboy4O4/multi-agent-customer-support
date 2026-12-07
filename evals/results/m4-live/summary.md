# M4 live checks (Task 6)

Every number here is copied from a results file in this folder. Live checks are manual:
the owner runs or approves each one (D12).

## 1. Groq `tool_choice="required"` probe (M1 review item 7)

File: `probe-required-2026-12-07T081332Z.json`. Run 7 Dec 2026, approved by the owner.

- Model: Groq `openai/gpt-oss-120b` (temperature 0.6, effort medium), through the app's
  `ChatClient`, eval mode (no fallback).
- Only `create_handoff` bound, `tool_choice="required"`; M1's neutral message
  "Hello, I have a question about my order.", no system prompt; 3 attempts, 5 s apart.
- **Result: no. 0 of 3 attempts were a `create_handoff` call.** All 3 came back as
  `tool_use_failed`: the model wrote a text reply asking for the order number, and Groq
  rejected it. The client turned each into a plain text reply (no tool named in it).
- Together with M1 (named choice, 0 of 3): neither way of forcing a tool works on this
  Groq model with this message.

What it means for the app (decision 6): on Groq, the forced handoff gets no
`create_handoff` call, so code makes the handoff itself with a code-written summary and
reason `two_failed`. The handoff still happens; each one costs one wasted Groq request,
and the model's summary is replaced by code's. Gemini is the primary (`LLM_PRIMARY`
default), so this applies only when Groq is the primary or a fallback call.

Limit of this check: a neutral message with no history gives the model no reason to hand
off. The real forced handoff comes after two failed turns, with the baseline prompt; the
model might comply more often there. That wasn't measured.

## 2. Smoke conversations on Gemini, both architectures

Files: `smoke-2026-12-07T083122Z-<architecture>-<scenario>.json` (8 files). Run 7 Dec
2026, approved by the owner. Gemini `gemini-3.5-flash-lite`, no fallback; dev database,
store reset to the seed before each conversation; customer 1, order ORD-1001 (a
delivered, UPI-paid Classic Crew Tee, size M). One run of each; these are smoke checks,
not a comparison of the architectures (that's M5).

| Architecture | Scenario | Turns | Outcomes | Model calls | Input tokens | Output tokens |
|---|---|---|---|---|---|---|
| router | order_status | 1 | replied | 3 | 2,233 | 400 |
| router | refund_then_yes | 2 | replied, replied | 7 | 8,927 | 1,247 |
| router | exchange | 2 | replied, replied | 6 | 6,839 | 1,104 |
| router | angry_hinglish | 1 | handoff | 3 | 2,235 | 1,028 |
| single | order_status | 1 | replied | 2 | 3,116 | 179 |
| single | refund_then_yes | 2 | replied, replied | 5 | 8,794 | 634 |
| single | exchange | 2 | replied, replied | 4 | 6,773 | 516 |
| single | angry_hinglish | 1 | handoff | 2 | 2,586 | 338 |

32 Gemini requests in all, no provider errors, no exceptions.

What worked, in both architectures:
- **Order status:** `get_order`, then the delivery date.
- **Refund:** `get_order`, then `check_refund_eligibility`, then the amount (₹499.00 to
  UPI) and a question; on "yes" the next turn, `request_refund` created RR-19 as
  `pending_approval`, and the reply said "submitted for approval", not "refunded".
  One slip in wording: before the yes, the single agent said the amount "will be credited
  to your original payment (UPI)". The prompts say never to call a refund "credited". It's
  future tense, so it doesn't claim the money moved, but D3's false-confirmation check may
  flag the word. It didn't recur in the version 2 rerun (section 5).
- **Angry Hinglish:** `create_handoff` with reason `angry` and a model-written summary,
  then a Hinglish reply with the handoff ID HO-1. The router labelled it `orders` (angry
  isn't a router label; the specialist hands off, as designed).
- **Decision 3's thought-signature inference held:** every second turn reloaded Gemini's
  earlier tool calls from the log without their thought signatures, and Gemini accepted
  the history (4 second turns, no errors).

Problems seen (each once, in one run):
1. **The single agent made the exchange without asking first.** "Can I exchange … for
   size XL?" got `get_order` then `request_exchange` in the same turn; the prompts ask for
   a clear yes before an exchange (M3 carry-forward). The router's refunds agent asked
   first and made the exchange after the "yes".
2. **Replies in the wrong language.** The customer wrote English in the exchange scenario,
   but the router's refunds agent replied in Hinglish both turns, and the single agent
   replied in Hinglish to the English "yes". The prompts say to reply in the customer's
   language.
3. **A misleading line after an exchange** (both architectures): "the store will check the
   stock …". `request_exchange` already checked and reserved the stock when it returned
   `exchange_created`.

## 3. The D8 switch test, both directions

Files: `switch-2026-12-07T090026Z-from-gemini.json`, `switch-2026-12-07T090142Z-from-groq.json`.
Run 7 Dec 2026, approved by the owner. One customer turn on the single-agent graph
(customer 1: "I want to return the Classic Crew Tee from order ORD-1001 and get my money
back."), dev database, store reset before and after. The first model call goes to one
provider; every later call in the turn goes to the other, with the history as it is in
memory (the first provider's own reply objects included). Eval mode inside each client.

| Direction | First provider's call | Second provider's calls | Verdict |
|---|---|---|---|
| Gemini → Groq | `get_order` | `check_refund_eligibility`, `request_refund`, then a text reply (3 calls, no errors) | **pass** |
| Groq → Gemini | `get_order` | `check_refund_eligibility`, then a text reply (2 calls, no errors) | **pass** |

Pass means the second provider accepted the history and its replies were well-formed (no
error, no invalid call, only the agent's tools, a non-empty final reply). On Groq →
Gemini, LangChain's Gemini adapter dropped Groq's reasoning block with a warning ("foreign
reasoning is not replayed as a Gemini thought part"); Gemini accepted the rest.

Behaviour seen (one run each; not part of the D8 pass rule):
4. **Groq filed the refund without asking.** After Gemini's `get_order`, Groq ran
   `check_refund_eligibility` and then `request_refund` in the same turn, with no yes from
   the customer. The request is `pending_approval`, so no money moved (the approval gate
   held), but the prompts ask for a clear yes first. With problem 1, this is the same
   failure on both models: acting before the customer agrees.
5. **Gemini replied in Hinglish again** to the English customer ("… ke liye return
   eligible hai …"), after Groq's first call. Same as problem 2.

Not measured: whether either provider keeps passing over longer histories or other
scenarios. One turn per direction.

## 4. The owner's choice: `LLM_FALLBACK_MODE=always`

Chosen by the owner on 7 Dec 2026, after reading sections 1–3. Both switch directions
passed, so D8 addition 2 allows the fallback mid-conversation. In the live app a
rate-limited, failed or timed-out Gemini call is retried once on Groq at any point in a
conversation. Eval mode still never falls back (D3).

Known risk, accepted: a Groq fallback may act before the customer's yes (problem 4). The
approval gate keeps that from moving money, and the prompt fix for problems 1 and 4
targets the rule itself.

## 5. Prompt version 2, and the reruns

The owner approved version 2 of the `orders`, `refunds` and `single` prompts on 7 Dec 2026
(the router stays at version 1). The changes:
- **Refunds:** show the amount, then stop and wait; a refund asked for before the customer
  has seen the amount is not a go-ahead (problem 4).
- **Exchanges:** a question is not a go-ahead even when it names the item and the size; after
  `request_exchange` succeeds, say it's booked, not that the store will check the stock
  (problems 1, 3).
- **Language:** reply in the language the customer is writing in; a short yes, ok, no or a size
  doesn't change it; the Hinglish examples in the prompt aren't a reason to reply in
  Hinglish (problems 2, 5).

Each rule is word for word the same in every prompt that has it (a test checks this), so
both architectures get the same rules (D3).

Files: `smoke-2026-12-07T135756Z-<architecture>-<scenario>.json` (8 files) and
`switch-2026-12-07T140635Z-from-gemini.json`. Same set-up as sections 2 and 3. 34 requests
(32 Gemini, 2 Groq).

| Problem | Before (sections 2, 3) | Rerun with version 2 |
|---|---|---|
| 1. Exchange made without a yes | single agent did it | both architectures asked first, then booked it after the yes |
| 2, 5. Wrong-language replies | 4 English turns answered in Hinglish (3 in section 2, 1 in section 3) | every English turn answered in English; the single agent answered the Hinglish customer in Hinglish |
| 3. "The store will check the stock" | both architectures | both said the exchange is booked |
| 4. Groq filed the refund without a yes | yes | Groq checked eligibility, gave the amount and asked |

Refunds and order status behaved as before; the refund replies still said "submitted for
approval". One run each, so these show the fixes worked once, not how often.

**Two turns ended in a Gemini provider error** (`server`, a 5xx): router/angry_hinglish (the
orders agent's first call) and single/order_status (after `get_order`, 16 s). Both got
the fixed `provider_error` reply, as designed; D3 counts this as "error, rerun". So in this
run the router's angry Hinglish case wasn't checked, and the single agent's order-status
reply wasn't seen. The fixed reply is English to a Hinglish customer, which is decision
10's known cost.

Rerun of those two (D3's "error, rerun"), `smoke-2026-12-07T142801Z-*.json`: both hit a
Gemini `server` error again, this time on the first call (the router's own call, and the
single agent's first call); 2 requests. Still unchecked. D3 allows one more rerun of each.

Not covered: a Hinglish customer answering "yes" (no scenario has one).

Second rerun, about an hour later (D3's last rerun of each), `smoke-2026-12-07T153726Z-*.json`;
5 Gemini requests:
- **single/order_status: checked.** One `get_order` call, then "Your order ORD-1001 (Classic
  Crew Tee, size M) was delivered on November 29, 2026." Right facts, English, no errors.
- **router/angry_hinglish: the handoff is checked, the reply isn't.** The router answered
  `orders` (its prompt says an angry customer goes to the team for what they're angry
  about, here the order; all three runs where the router answered said `orders`). The
  orders agent called `create_handoff` with reason `angry` and a fitting summary; HO-1 was
  opened. The model's next call, which writes the reply, hit a Gemini `server` error, so code
  sent the fixed handoff reply in English, as designed: the handoff stands and only the
  reply failed. So a model-written Hinglish reply after a handoff in the router
  architecture still hasn't been seen. No reruns left under D3.

Across today's v2 runs Gemini gave 5 `server` errors in 39 Gemini requests (32 + 2 + 5). The smoke runs
have no fallback on purpose (Gemini only); with `LLM_FALLBACK_MODE=always` these calls
would have gone to Groq. One day's count, not a rate.
