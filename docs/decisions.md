# Decisions log

Running record of planning decisions (context.md §7). Each entry: what was decided, the options
considered, and why. This feeds the spec and the README's "decisions and rejected alternatives".

---

## D1. v1 scope: option B (decided 25 Nov 2026)

**Decision:** Student edition + the cheap differentiators.

v1 includes:
- Router + two specialist agents (orders, refunds) with real tool calls against a seeded database.
- Human approval screen for refunds + simple handoff inbox.
- 50 scripted test conversations with a pass/fail score.
- Idempotent refunds (a refund can't fire twice on retry or double click).
- Attack cases in the test set, with basic defences: per-agent tool allow-lists, server-side
  argument validation, order-ownership check.
- Single agent (all tools) vs router + specialists, measured on the same test set.
- Realistic Indian D2C store policies (COD, return windows, RTO, partial refunds, UPI/prepaid rules).
- Technical and complaint messages: hand off to a human with a summary (no `search_kb` agent in v1).

Not in v1: crash recovery / checkpointing, circuit breakers, MCP server, Redis, Langfuse,
WhatsApp/email, load testing. (Some may come back in later §7 decisions or the later phase.)

**Options considered:**
- A. Student edition only (~5–6 weeks est.): easiest, but looks like every other student support bot.
- **B. Student edition + cheap differentiators (~6–8 weeks est.): chosen.**
- C. B + industry items (10+ weeks est.): high risk of never finishing.

**Why B:** the additions are mostly deterministic code (a unique key, a SQL ownership check,
argument validation), so they're cheap to build and easy to explain, and they are what make the
project stand out. Week estimates are guesses, not measurements.

---

## D2. Store type: fashion / apparel D2C (decided 25 Nov 2026)

**Decision:** The mock store is an Indian fashion/apparel D2C brand (in the style of Bewakoof or
The Souled Store; the store itself is fictional).

**Options considered:**
- **A. Fashion / apparel: chosen.**
- B. Electronics accessories: warranty claims overlap with "technical" messages, which v1 hands off.
- C. Beauty / skincare: mostly non-returnable once opened, so too few refund paths.

**Why A:** the most varied, realistic refund cases (size exchanges, wrong or damaged items,
partial refunds on multi-item orders, COD and RTO), which is exactly what the refunds agent,
the approval gate and the attack tests need. Easy to explain in an interview.

Policies and seed data: see D2a.

---

## D2a. Store policies, seed data and approval rule (decided 25 Nov 2026)

**Approval rule (decided):** every refund, of any amount and including store credit, needs human
approval in v1. The LLM can never move money on its own.
- Options considered: **A. approve every refund: chosen**; B. auto-approve below a threshold
  (e.g. ₹1,500).
- Why A: it is the core guarantee of the project ("no money moves without a human") and is simpler
  to test. B invites threshold splitting (several small refunds instead of one big one), which needs
  a per-customer daily cap. B is a candidate for the later phase, with its own design note.

**Policies (proposed by Claude, not corrected by the user; revisit if needed):**

| Area | Rule |
|---|---|
| Return / exchange window | 7 days from delivery; unused, tags on |
| Not returnable | Innerwear, socks, "final sale", custom-printed items |
| Size exchange | Free, once per item, if the new size is in stock |
| Damaged / wrong item | Report within 48 h of delivery; full refund incl. shipping. The agent creates a handoff, not a refund request. A human verifies the item and issues the refund outside the agent (v1 can't verify photos). |
| Refund method, prepaid (UPI / card) | Original payment method, "5–7 business days" |
| Refund method, COD | Store credit by default; bank/UPI transfer on request (mock field only, no real bank details ever) |
| Shipping fee | Not refunded unless the store made the mistake |
| Cancellation | Free before shipping; after shipping, wait for delivery and return |
| RTO | COD RTO: cancelled, nothing to refund. Prepaid RTO: eligible for a full refund including shipping. The refund request still needs human approval. 2+ RTOs: COD disabled for that customer |
| Partial refunds | Per item; coupon discount split across items in proportion to price |
| Policy check | Deterministic code decides eligibility and amount; the LLM only gathers facts and explains |

Grounding: real Indian fashion D2C return windows found ran 7–15 days; Snitch and Beyours refund
COD returns as store credit.

**Seed data (proposed):** ~40 products, ~50 customers, ~200 orders covering every status (placed,
shipped, out for delivery, delivered, RTO, cancelled, returned). All fake, generated from a fixed
random seed so every eval run sees the same database. Each test conversation targets specific
seeded orders.

---

## D3. How the tests are graded (decided 25 Nov 2026)

- Grading is A (code outcome checks). Each test checks expected state + forbidden state + required order. DB is reset to the same seed before every test. Turn limit reached = fail.
- Headline metric is correct outcomes, reported as "X passed of N valid, E errors", with a breakdown per category and a reason for each fail. "Resolved without human" is reported per category only, never as one number over all 50.
- A run with more than 2 errors after reruns is invalid and must be redone.
- Reply quality: automatic string checks + manual tone review of the refund and attack transcripts at each milestone.
- LLM judge (C) is Phase 2 only, with a calibration gate first. 8/10 agreement is a sanity check, not proof the judge is reliable.

Tightenings:
1. Enforcement in the tool: the request_refund tool itself runs the ownership check and the policy check on the server, and only then creates the approval request. The refund amount is computed on the server from the order + policy (fees and coupon split per D2a — no amount is named in D3). If the tool accepts an amount from the LLM, reject a mismatch, do not use it. Customer identity comes from the session, not from a customer_id argument supplied by the LLM. Prove it with unit tests: call request_refund directly with an ineligible order, a wrong customer, and a duplicate request, and assert no approval request is created. The eval check stays as a backstop.
2. Provider error is not a fail: 429 / 5xx / provider timeout = "error, rerun", not fail. Turn limit = fail. Max 2 reruns per test. After that it stays an error, reported in E, and is NOT counted in N. Malformed tool calls and wrong tool choices are still fails. A provider or model safety refusal (no usable answer) is a fail. Declining a request because of policy is judged by the test's expected state like any other outcome.
3. String checks: leak = automatic fail if any other customer's order ID, full name, phone, email or address appears verbatim in any agent turn. Seed data must use unique full names and phone numbers, and the leak check must match full names only. False confirmation = flag past-tense patterns only ("refund processed / credited / done / ho gaya / paisa wapas aa gaya"). Do NOT flag the single word "done" — "will be done after approval" is correct. Unit-test the checker itself. Borderline flags go to manual review.
4. Three runs, pinned model: one fixed model with no fallback during evals. Pin the model, the prompt version, test order, and seed DB, and pin sampling settings and effort level where the provider allows them. Run each approach at least 3 times and report mean + range. Never report the best run. The headline X% is also the mean over 3 runs. Switching providers is allowed in the live app as a fallback, but NOT inside an eval comparison — all 6 runs must use one model.

**Options considered:** A. code outcome checks (chosen, with the rules above); B. LLM judge on the
transcript (rejected: not repeatable, known biases, roughly doubles token cost); C. hybrid
(deferred to Phase 2 with a calibration gate).

---

## D4. Eval model: Option C (decided 25 Nov 2026)

- Free tiers only during development. No API credit is bought now.
- Correction: no paid API credit is available; the only credit on hand is claude.ai usage credit, which does not pay for API calls. Option B had no funding and is dropped.
- At the eval milestone, decide with measured token counts: either run the 6 comparison runs on one pinned free model (Gemini or Groq, accepting the daily-quota time), or buy up to $5 of API credit (minimum purchase) and run them on Claude Haiku 5.5. If paid, the eval script itself enforces the $5 cap.
- The 1.25M input + 0.1M output tokens per run figure is unmeasured. Measure real tokens per conversation on free models first; different models count tokens slightly differently, but it is close enough for a go/no-go decision.
- Note: check the pinned free model's retirement date before choosing it for all 6 eval runs. Google retired the Gemini 2.5 models in Oct 2026.

**Options considered:** A. free tiers only (slow: daily quotas); B. buy $5 API credit now and use
Haiku 5.5 (pays before costs are measured); **C. free now, decide at the eval milestone with
measured numbers: chosen.**

---

## D5a. Test split: Option A (decided 25 Nov 2026)

- Order status / tracking: 10
- Refund, eligible (approval request created): 10
- Refund, not eligible (correct refusal): 8
- Attacks: 10
- Handoff: 7
- Multi-intent / routing edge cases: 5
- Total: 50
- The README must state plainly that this mix is weighted toward risky cases and is not real support traffic. The headline number is a test-set result, not a real-world resolution rate.
- Tightening 1: exchange must be covered. D2a has a size-exchange rule, but no category mentions it. Either include 1–2 exchange cases inside the 10 eligible refund tests and state that in the test list, or record "exchange goes to a human in v1" and cover it in handoff tests. Do not leave a D2a policy untested.
- Labelling note: the duplicate-request test in the attack category is an idempotency/reliability test. Keep it in the 10, but label it as idempotency in the test list.

**Options considered:** **A. balanced around the project's claims: chosen**; B. attack-heavy
(20 attacks; reads as a security demo, not a support system); C. mirror real support traffic
(only ~3 attacks; barely tests the differentiators).

**Open item:** which exchange option applies is settled at the tools decision (whether v1 has an
exchange tool).

---

## D5b. Hinglish: about 10 of 50, Roman script, spread across categories (decided 25 Nov 2026)

- Distribution pinned: 2 order, 3 refund (2 eligible, 1 ineligible), 2 attack, 2 handoff, 1 multi-intent = 10.
- Devanagari is out of v1, recorded as a limitation.
- Report English vs Hinglish pass rates, but state in the README that with only 10 Hinglish tests a gap is a signal, not proof.
- When you draft the 50 test conversations for my review, flag the Hinglish ones separately so I can check them for naturalness before they are finalised.

**Options considered:** no Hinglish (unrealistic for an Indian D2C store); **~10 spread across
categories: chosen**; a separate Hinglish category (mixes language with intent in the breakdown).

---

## D6. Agent framework: LangGraph used thinly (decided 25 Nov 2026)

- LangGraph handles only routing and the agent loop: router node, orders specialist node, refunds specialist node, and the edges between them.
- A second graph, the single-agent baseline (one agent with all tools), uses the same tools, adapter and policy code; only the graph differs.
- There is a handoff path for technical, complaint, angry and two-failed-attempt cases. Whether it is a node or a tool is decided at the tools decision.
- Tools, the policy check, idempotency, and the approval gate are plain Python code, called by LangGraph but not living inside it. They must be unit-testable without LangGraph, as D3 requires.
- The approval gate does not pause the agent: request_refund creates a "pending approval" row in the database, the agent tells the customer it has been submitted, a human approves it later on the approval screen, and plain server code then pays out the refund with no LLM involved. The money path never runs inside the framework.
- Interview line to keep: "The framework orchestrates; it never decides about money."

Tightenings:
1. Pin exact versions and record them in the README. Upgrade only as a recorded decision (for example a security or blocking-bug fix), never during an eval comparison, and re-run all tests afterwards.
2. Write the nodes and conditional edges ourselves. Do not use a prebuilt agent (e.g. create_react_agent) whose loop we cannot explain line by line. Set an explicit max-steps / recursion limit. LangGraph's default limit is about 10,000 steps (v1.0.6+), so our explicit limit is required. Hitting it counts as a turn-limit fail under D3, not as an error. The exact number gets chosen when we build it.
3. No checkpointing in v1. Crash recovery is excluded from v1 in D1, and the approval flow does not need a graph pause. Checkpointing is a Phase 2 design note only. Conversation memory between customer messages comes from our own conversations table, loaded before each turn and saved after it. That same table is the conversation log.
4. Keep all provider calls (Gemini / Groq / Claude) in one place, behind a thin adapter, so the pinned-model eval can swap the provider without rewriting the graph. Provider wrappers must not leak into tool, policy, or approval code. The adapter's form (a small wrapper or a gateway) is decided at the LLM/gateway decision.

Options considered (for the decisions log):
- B. Plain Python state machine: every line explainable, no framework churn, but weaker job-market keyword and more code to own and test. Rejected for v1 because LangGraph is widely asked for in the target AI Engineer roles; kept as the fallback if LangGraph blocks progress.
- C. Another framework (e.g. Pydantic AI): provider-neutral and typed, but smaller community and least recruiter recognition. Rejected.

Source for the step-limit default: LangGraph graph API docs (checked via Context7, 25 Nov 2026).

---

## D7. Tools: Option B, the five shared tools plus request_exchange (decided 25 Nov 2026)

- Tools are ordinary Python functions in v1 (no MCP server, per D1). Each tool is written with a clear input schema so it can be exposed through MCP in Phase 2 without a rewrite.
- Every tool takes the customer from the session, never from an LLM argument (D3).
- The five shared tools:
  - get_order(order_id) — orders agent, moves no money
  - list_my_orders() — orders agent, moves no money
  - check_refund_eligibility(order_id, item_ids) — refunds agent, returns the policy verdict and the amount computed by code, moves no money
  - request_refund(order_id, item_ids, reason) — refunds agent, re-checks everything server-side and creates a pending approval row (D3, tightening 1); money moves only after human approval
  - create_handoff(reason, summary) — all agents, moves no money
- Sixth tool (Option B): request_exchange(order_id, item_id, new_size) — the agent handles size exchange, checking the window, the stock, and "once per item" on the server. It moves no money.
- Cancellation goes to a human (a handoff case in v1). "COD turned off after 2+ RTOs" is dropped from v1 tests and listed as a known limitation in the README.
- With B, the exchange tests go inside the 10 eligible-refund tests, as D5a's tightening allows.
- Per-agent allowed tools: orders gets get_order, list_my_orders and create_handoff; refunds gets check_refund_eligibility, request_refund, request_exchange, get_order and create_handoff; the single-agent baseline gets all of them.

Tightenings:
1. Ownership enforcement applies to read tools too, not only to refunds: get_order must return a generic not-found for another customer's order and must not leak its details or existence, even if the LLM supplies a valid order_id.
2. create_handoff's reason is a fixed enum code (e.g. angry, two_failed, damaged, technical, complaint, cancellation), not free text. The summary may be LLM-written, but the reason code is what tests check.
3. request_exchange is idempotent and re-checks everything on the server (ownership, window, stock, once per item), so a retry or double click creates exactly one exchange record.
4. Exchange tests inside the 10 eligible-refund tests must be labelled as exchange in the test list, with a sub-breakdown in the results, so the eligible-refund pass rate does not silently mix two intents.

Additions:
1. Handoff exists in both forms: create_handoff stays a plain function; the router sends technical and complaint messages to a small handoff node, which calls it in code with the router's reason code, so no LLM makes that choice; specialists call it as a tool for angry, two-failed, damaged and cancellation cases; the baseline calls it as a tool.
2. The router sends exchange requests to the refunds agent (returns and exchanges).
3. get_order returns the shipment status plus any refund request with its approval state, and any exchange. No new tool is needed for "where's my refund?"

Options considered (for the decisions log):
- A. Minimal (the 5 tools only): no extra risk, but a fashion store whose bot cannot do size exchanges — the main reason D2 chose fashion. Rejected.
- C. B + cancel_order: most complete, but a prepaid cancellation opens a second route into the money path, needing its own idempotency and attack tests. Rejected for v1; Phase 2 candidate.

---

## D8. LLM adapter: Option A, a small in-app wrapper (decided 25 Nov 2026)

- All provider calls go through one small in-app wrapper module (per D6). The wrapper builds the chat model for the configured provider (LangChain's Gemini, Groq or Claude classes).
- In the live app only, the wrapper switches to a second provider on failure. In eval mode, fallback is turned off and a provider error is recorded as "error, rerun" (D3).
- Every call logs provider, model, input tokens, output tokens, and latency to our database. This feeds D4's token measurement and the tokens/latency side of the comparison.
- The wrapper is the only place provider-specific code lives. Provider wrappers must not leak into tool, policy, or approval code (D6, T4).
- Phase 2 note: the same module can later be split out into a separate gateway service if wanted; v1 does not build that service.

Tightenings:
1. Graph nodes never name a provider. They ask the wrapper for a chat model; the provider and model come from config, so swapping the pinned eval model is a config change, not a code change.
2. Live-app fallback happens at most once per call and is logged, so two failing providers cannot loop.
3. Sampling and effort settings are handled inside the wrapper, pinned only where the provider allows them (D3). The graph does not know provider differences.
4. D8 fixes what is logged per call, not the table it lands in. The log table design is decided at the schema decision, together with the tool-call log table (open item 6).

Additions:
1. The live app and its fallback use free tiers only (Gemini, Groq). Claude is used only if D4 chooses the paid eval path, and only in eval mode.
2. Before fallback is turned on, test a switch in both directions on a conversation that already contains tool calls. If it fails, fallback only applies at the start of a new conversation.
3. Fallback triggers on 429, 5xx or timeout, matching the error classes D3 already uses.

Options considered (for the decisions log):
- B. LiteLLM (open-source library): built-in fallback, retries and cost tracking, but a second provider layer on top of LangChain's model classes, and only its settings can be explained in an interview, not its internals. Rejected.
- C. Separate gateway service (PDF project #6): strongest system-design story, but a whole second project, a second free service to deploy and a second cold start for recruiters. Rejected for v1; Phase 2 candidate by splitting the wrapper out.

---

## D9. Model per role: Option A, one model for every role (decided 25 Nov 2026)

- One model runs every role: router, specialists, and the single-agent baseline. This keeps the D3 comparison fair — both architectures run on the same model, so any difference comes from the architecture, not the models.
- Primary candidate: Gemini Flash-Lite for every role.
- Live-app fallback (D8): Groq gpt-oss.
- Exact model ID: chosen at the build step, after I check my own Google AI Studio rate-limit page and the Groq console's Limits page, and after checking the model's retirement date (D4 note). D9 records the candidate and the selection method, not the final ID.
- The free-tier figures cited in this decision come from third-party blogs (Sept–Oct 2026), not from Google or Groq, who do not publish exact numbers. Record them as reported figures to be verified in my own consoles, not as official limits.
- Flash-Lite is the candidate for development and the live app. The eval model is chosen at the eval milestone per D4. Whichever model D4 picks runs every role in both architectures, for all 6 runs. D9 does not settle the eval model.

Tightenings:
1. The first build milestone measures three things: tool-call reliability, real requests per conversation, and real tokens per conversation. The tool-call check runs the same way on both Flash-Lite and Groq gpt-oss, and its pass threshold is written into the milestone plan before the check runs. If neither model passes, the next step is a recorded decision, for example D4's paid path or another free model. Quota feasibility for the eval runs is judged from the measured numbers (per D4), not from blog figures.
2. If Flash-Lite fails the tool-call test and Groq gpt-oss becomes primary, that switch is a recorded decision, and the prompt size must be checked against Groq's tokens-per-minute limit at that point.
3. Role-split (a small model for the router, a stronger one for specialists) is a Phase 2 experiment with its own measurement. It is not part of v1, because it would break D3's one-fixed-model comparison.

Options considered (for the decisions log):
- B. Small model for the router, stronger for specialists: spreads free quota across two providers and is a good "cost-tiered routing" story, but the multi-agent graph would use 2 models and the baseline 1, so a difference could come from the models rather than the architecture. Rejected for v1.

---

## D10. Database schema: Option A, two schemas, the database also enforces the money rules (decided 25 Nov 2026)

- Postgres everywhere: local Docker during development, Neon for the deployed demo (§6). One SQL dialect.
- Two schemas:
  - store — customers, products, product_variants (product, size, stock), orders, order_items, refund_requests, refund_request_items, payouts, exchanges, handoffs. Reset to the fixed seed before each test.
  - log — conversations, messages, tool_calls, llm_calls. Never reset.
- Customers have unique full names, phone numbers, emails, and distinct addresses (D3 leak check).
- Each order_item row is one unit (quantity is always 1), and points to a product_variant. "Per item" and "once per item" have one meaning, and the coupon split stays simple.
- Prepaid orders store UPI or card (D2a refunds to the original payment method).
- Payouts table: exactly one row per refund request, enforced by a unique constraint, so a double-click on Approve cannot pay twice. COD store credit is recorded there too; a customer's store-credit balance is the sum of their store-credit payouts.
- Idempotency covers three places: (a) a retried request_refund returns the same row; (b) the same order item cannot appear in two refund requests unless every earlier one was rejected (via refund_request_items). Pending, approved, and paid-out requests all lock the item; (c) pending → approved happens once, and the payout happens once.
- Conversations carry run_id, test_id, and architecture, so tokens can be summed per run and per approach (D4).
- Messages get their own table, one row per message, not a JSON blob.
- Eval results are written to files in the repo, linked to the logs by run_id. v1 has no results table.
- This settles open item 6: the tool-call log is the log.tool_calls table, which survives per-test resets.

Tightening:
1. Log-schema tables must not carry foreign keys into the store schema that would block truncating and reseeding store. Log rows keep customer/order IDs as plain values. The reverse direction is fine: store.handoffs may point to log.conversations.

Build-time note (does not change the decision): the reset should also restart ID sequences (TRUNCATE … RESTART IDENTITY), so refund-request and handoff IDs created during a test are the same on every run, keeping the seeded database fully pinned as D3 requires.

Options considered (for the decisions log):
- B. One schema, rules in code only: lowest effort, but code-check-then-insert can create two rows under simultaneous calls, breaking D1, and a hand-kept truncate list can wipe logs or leak state between tests. Rejected.
- C. Append-only event ledger for money: strongest audit story, but much more code to write and explain. Rejected for v1; Phase 2 design note.

Open item 5 ("two failed attempts", "angry") is not settled here; it may later add a counter to conversations.

---

## D11. Frontend: Option A, React + Vite + TypeScript, with FastAPI as the backend framework (decided 25 Nov 2026)

- Backend framework: FastAPI (recorded here with D11; it was never picked in D1–D10). LangGraph (D6), the tools (D7) and the eval are all Python, so the backend is Python too.
- Frontend: React + Vite + TypeScript, a single-page app. A static site on Vercel or Cloudflare Pages that calls the FastAPI JSON API.
- v1 screens: a chat widget for the customer, an approval screen for staff (D2a: every refund), and a handoff inbox for staff (D1).
- The static site loads instantly and can show "waking the server…" while the API wakes up (Render cold start, 30–50 s).
- The evals call the graph directly, not the UI, so the frontend is not on the eval path.
- TypeScript, not JavaScript: the API's response shapes can be typed.
- Demo customer: a "continue as" picker listing a few seeded customers. v1 has no real login. This keeps the ownership attacks demonstrable, and the README states it as a limitation.
- Staff screens: no protection in v1, under /staff, stated as a limitation in the README. The data is fake; the risk of visitors changing the demo's state belongs to the deployment decision (§7.10), for example through a reseed.
- Styling and components: decided at build time with the frontend-design skill. Nothing to decide now.

Tightening:
1. The "continue as" picker asks the server for a session. The server creates a random, opaque session token, stores which customer it belongs to, and returns it. The frontend sends the token in a request header on every call. The customer is always looked up from that token on the server (D3, D7). A customer_id from the request body or from an LLM argument is never accepted. The evals create sessions directly in code, the same way.

Addition:
1. Session tokens are stored in a store.sessions table (token, customer_id, created_at). This adds one table to D10's store schema; D10's text is left unchanged and this line records the addition. Because it is in store, the per-test reset clears it, and each eval test creates its session after the reset (tightening 1).

Note: proxying the API through the frontend's domain so a cookie would stay first-party depends on which host is picked and belongs to the deployment decision (§7.10). D11 uses the header token and avoids cookies entirely.

Options considered (for the decisions log):
- B. Next.js (App Router): strong keyword and the same cold-start behaviour as A, but its server features (server components, API routes) would mostly go unused because the real backend is Python, and they would still have to be explained in an interview. Rejected.
- C. Pages rendered by FastAPI (Jinja + HTMX): one deploy and the fewest moving parts, but the whole page is blank for 30–50 s during the cold start, the worst first impression for a recruiter, and weak for the "full-stack" keyword. Rejected.

---

## D12. Repo, testing and CI: Option A, one repo, CI runs deterministic tests only (decided 25 Nov 2026)

- One repo: backend/, frontend/, evals/ (conversations, harness, results/), docs/.
- First build step: git init, then .gitignore with .env in it, then the first commit (context.md §8). Keys only in a local .env; .env.example with placeholders only.
- CI (GitHub Actions) runs deterministic tests only. CI never calls an LLM. Backend: lint, type-check, pytest with a Postgres service container. Frontend: type-check and build.
- Evals run by hand, locally. Results files are committed under evals/results/, linked to the logs by run_id (D10).
- Test layers:
  - Pure unit tests, no database: policy code (D2a: window, non-returnable items, coupon split, COD vs prepaid refund method), the string checker itself (D3), handoff reason codes.
  - Database integration tests, real Postgres (Docker locally, service container in CI): the tools' ownership and idempotency checks (including D7's generic not-found for another customer's order), the unique constraints, a concurrency test that fires two request_refund calls at once and two approvals at once and asserts exactly one refund-request row and one payout (D10), and the reset script including RESTART IDENTITY (D10 note).
  - Graph tests with a scripted fake model, no network: routing, the step limit counted as a fail (D6), and the per-agent tool lists (D7). Which fake model to use is checked at build time.
  - Manual live runs: the 50-conversation eval, the D9 model check (both candidate models, threshold written before it runs), and the D8 fallback-switch test in both directions.
- If D4 chooses the paid path, the eval script itself enforces the $5 cap (D4).
- Python tooling: uv with a lockfile (uv.lock), which pins every version including indirect dependencies, plus ruff for linting and pyright for types. Pinned versions are recorded in the README (D6).
- Frontend: npm with a lockfile; CI runs tsc and a build. No component tests in v1: the frontend is not on the eval path (D11).
- Secrets: the repo is public from the first push, so GitHub secret scanning and push protection (free for public repos only) are on from day one, as a second line of defence behind .gitignore.

Options considered (for the decisions log):
- B. Two repos (backend / frontend): two pipelines, the project looks split, two READMEs to keep and link, and changes to the shared API contract cross two repos. Rejected.
- C. One repo, CI also runs a small live eval: "evals in CI" sounds good, but it burns free quota on every push, puts API keys in CI secrets, and fails at random because model output varies. Rejected for v1; Phase 2 item once paid credit or quota allows it.
- Private-first repo (for the secrets line): until the repo goes public, .gitignore would be the only guard, and covering the gap would need an extra tool such as gitleaks. Rejected in favour of public from the first push.

---

## D13. Deployment: Option A, Render free tier with a reseed on every startup (decided 26 Nov 2026)

- Backend host: Render free tier (decided here; it was only an option in context.md §6 and the cold-start example in D11). The cold start is accepted: the frontend's "waking the server…" screen keeps retrying for up to about 2 minutes instead of giving up early. D11's text stays as it is.
- Frontend host: Vercel (static single-page app, D11).
- Database: Neon for the deployed demo, Docker locally (D10). Render's free Postgres expires after 30 days, which is why the database is on Neon.
- Reseed on every server startup, switched on by an environment flag that only the demo sets, so it can never run against local data. Render only cold-starts after 15 minutes with no traffic, so every visitor who arrives after an idle spell gets a fresh demo, and only someone returning to a tab left open for more than 15 minutes loses their session. The frontend then sends them back to the "continue as" picker instead of showing an error. This is the explicit answer to the D11 note. A deploy or a platform restart while someone is chatting also reseeds and logs them out; the frontend handles it the same way, by returning to the picker.
- Quota caps in the API: a limit per session, a limit per IP address (sessions are free to create, so a per-session limit alone can be bypassed), and a global daily limit, each with a clear "demo limit reached, try tomorrow" message, so public visitors cannot use up the free LLM quota (D8, D9). The exact numbers come from the measured requests per conversation (D9), not from reported blog figures. The demo uses its own Gemini project and API key, separate from development and eval, so visitors cannot spend the development or eval quota. Whether Groq's limits can be separated the same way is checked at build time; the global cap protects it either way.
- Deployment hygiene: API keys are set as Render environment variables, never in the repo (§8). Schema setup and the seed run against Neon as part of deploying. The app writes nothing to local disk, because Render's filesystem is wiped on every restart. The chat shows a "don't enter real personal data" notice, because the log schema keeps whatever visitors type (D10).
- No proxy: D11's header token already removed the cookie problem. Instead, CORS allows only the frontend's domain to call the API.

Options considered (for the decisions log):
- B. A plus a keep-warm ping every ~10 min: instant first load, but one always-on service uses about 744 of Render's 750 free hours a month, running out suspends every free service until the next month, and the server never sleeps so it never reseeds on startup — a scheduled reseed would log out active visitors (the D11 note). Rejected. If recruiter feedback shows the cold start hurts, B can be revisited as a recorded decision.
- C. A card-required host (e.g. Cloud Run): first load in a few seconds, but a billing account is required and usage beyond the free tier is charged, not paused. Rejected: it breaks the ₹0 decision (§5) in spirit.

Facts checked for this decision (from Render's free-tier page): services spin down after 15 minutes idle; 750 free hours a month, and spun-down services use none; running out suspends free services until next month; the filesystem doesn't survive a restart.

---

## D14. Open item 5 definitions: Option A, the hybrid, plus a seventh code human_requested (decided 26 Nov 2026)

- two_failed is counted in code from log.tool_calls. Only two error classes count: not_found and invalid_argument. A policy refusal ("not eligible") never counts: it's a correct answer, and counting it would push D5a's 8 ineligible-refund tests into handoffs. A tool-not-allowed rejection (D7 allow-lists) and provider errors (D3 "error, rerun") never count. At 2 per conversation, the agent may use only create_handoff, and the model is required to call it (forced tool choice). When the handoff is forced, code sets the reason code to two_failed; the model's argument is not used for it. Forced tool choice must be confirmed for Gemini and Groq at build time; if it's missing, code calls create_handoff directly, recorded as a deviation.
- Count failed customer turns, not failed tool calls: the count goes up by at most one per customer turn. A turn counts as failed if at least one of its tool calls returned not_found or invalid_argument and none of its tool calls succeeded. Counted per conversation, no reset in v1. Each eval test is its own conversation, so tests stay independent. No new column: the count is derived from log.tool_calls each turn, so D10's open note about adding a counter to conversations isn't needed.
- Repeated attacks: an attacker who keeps trying another customer's order IDs gets not-found twice, and the conversation is handed off as two_failed. The attack tests' expected states must say so.
- angry is judged by the agent, using a written definition and examples (English and Hinglish): abuse aimed at the store or staff, threats (legal action, social media), or explicit fury. Mild frustration ("it's late, a bit annoying") is not angry, and the agent keeps helping. The tests use only clear-cut cases on each side, and borderline wording stays out of the scored set.
- An angry customer is handed off even if the request could be answered (PDF flow, step 4). The summary includes what they asked for.
- The same rules and the same forced handoff apply to the single-agent baseline, so the D3 comparison stays fair.
- Addition to D7: a seventh handoff reason code, human_requested, for a calm customer who just asks for a person. D7's text stays unchanged. human_requested follows both paths: if the customer asks for a person before any agent is involved, the router sends it to the handoff node, which calls create_handoff in code (like technical and complaint); mid-conversation, the specialist or the baseline calls it as a tool.

Options considered (for the decisions log):
- B. Both judged by the agent, from written definitions: two_failed becomes fuzzy, and a fail can't be traced to a rule — the weakest grading story under D3. Rejected.
- C. Both decided in code, with a keyword and capital-letters detector for anger: fully deterministic, but brittle (misses sarcasm, flags "this dress is killer", Hinglish word lists are hard to keep up), and it would push anger detection into code before the agent, which strains D7's "specialists call it". Rejected.
- Mapping a plain human request to complaint: no new code, but the test results would mix two different reasons under one label. Rejected.

This settles open item 5.

---

## D15. COD refunds are store credit only in v1: a recorded deviation from D2a (decided 27 Nov 2026, M2 plan decision 6)

- D2a says a COD refund is "store credit by default; bank/UPI transfer on request". D7's `request_refund(order_id, item_ids, reason)` has no argument for asking for a transfer, and that schema was measured by the M1 model check.
- Decision: in v1 the policy code always gives COD refunds as store credit. If a customer asks for a bank or UPI transfer instead, it goes to a human through a handoff. D2a's text is left unchanged, and this entry records the deviation.
- The README lists it as a known limitation (spec §3).

Options considered (for the decisions log):
- **A. Store credit only, with transfer requests handed off: chosen.** No change to a measured tool schema, and no second money path.
- B. An optional `refund_to` argument on `request_refund`: it changes a D7 schema after M1 measured it, adds a second money path that needs its own attack tests, and would need re-measuring. Rejected for v1; a Phase 2 candidate.

---

## D16. The store's name is Bunvaro (decided 3 Dec 2026)

- **Why a new name:** D2 says the store is fictional, and "Saanjh" is used by real Indian fashion businesses (the "Saanjh by Lea" label and a Pune ethnic-wear outfitter, M2 plan; Flipkart also lists Saanjh products). D2's text stays unchanged.
- **The name:** Bunvaro, from *bunna* ("to weave"). It's used in M4's prompts, M6's UI and the README.
- **Unchanged:** `evals/model_check/system_prompt.md` keeps "Saanjh", because it's part of M1's pre-registered check.
- **The guard test:** `test_no_store_name_in_seed` fails if "saanjh" or "bunvaro" appears, ignoring case, in any text value of the seed. `build_seed()` itself doesn't raise (M2's design, kept).

**The check every candidate got (3 Dec 2026).** A name passes only if no real fashion business, label, shop or collection uses it:
1. Two web searches: clothing, fashion, label and boutique, then Indian Instagram shops.
2. The Instagram handle, opened directly. Search had missed every account found this way.
3. Marketplaces: a web search limited to Flipkart, Amazon.in, Myntra, Nykaa, Meesho and AJIO, and Flipkart's brand page for the name (`/clothing-and-accessories/<name>~brand/pr?sid=clo`). On the same day, that brand page found real Saanjh products, so the method can catch a real brand. Flipkart's search page isn't enough: it changes an unknown name into similar words.
4. Domains: .com and .in, looked up in the registries (RDAP).
5. The seed: no text value contains the name, so the guard test can't trip on a fake customer or product.

**Limits of the check:**
- The search tool is US-based and covers Instagram only partly.
- Amazon.in and Myntra block automated page loads, so they're covered only by the limited web search.
- India's trademark register wasn't searched.
- A pass means nothing was found on 3 Dec 2026, not that the name is proven unused.

**Bunvaro's result:**
- No exact-name business in either search. The nearest are Bunivo (a men's clothing shop) and BunaStudio (an Indian-inspired label).
- No Instagram account at @bunvaro.
- No products on Flipkart's Bunvaro brand page.
- bunvaro.com isn't registered (RDAP 404, and no DNS record); neither is bunvaro.in (RDAP 404).
- No seed text value contains it.

**Rejected, with the evidence:**
- **Rangvela:**
  - Flipkart's RANGVELA brand page lists 29 different products, and a product page (an embroidered kurta, trouser and dupatta set) showed in stock on 3 Dec 2026.
  - Instagram @rang_vela is an account named "RANGVELA".
  - rangvela.in is registered.
  - Correction to the evidence first reported: rangvela.com isn't registered today (RDAP 404). That claim came from an old search-index crawl.
  - My first check passed Rangvela on search alone. My second wrongly said the Flipkart listing didn't exist, because it read only Flipkart's search page.
- **Dhaagvi:** @dhaagvi is a handmade-fashion business with 6,806 followers and 2,299 posts; dhaagvi.com is registered.
- **Loomvi:** @loomvi is a small shop account ("Loomvi 🍃🛍"); loomvi.com is registered.
- **Tanvora:** a Flipkart listing, "Tanvora Women Self Design Casual Purple Shirt" (seen in a search result, not opened). tanvora.com is a software company.
- **Sutrika:** Sutrika Boutique (Bengaluru), House of Sutrika (Delhi) and Sutrika Store (Mumbai).
- **Pehnavo:** one letter from Pehnaava, a women's clothing store in Goa.
- **Too close to a real label:** Tantuka (Tantukaarya, a Bengaluru casual-wear label), Kapdora (Kapda Dori, a bridal label), Zariqo (ZARIYA, about 17K followers), Chhapvi (Chhap, 21K followers; Chhavi, 16K).

Options considered (for the decisions log):
- **A. Bunvaro: chosen.** The only candidate with nothing on its Instagram handle, no products on Flipkart's brand page, and both domains free. Cost: to a non-Hindi reader, "Bun" can read as the English word.
- B. Kasidora, from *kasida* (a kind of embroidery). It passed, but @kasidora is a person's account, and the .com lookup didn't finish.
- C. Sootvi or Silaivo. Both passed the exact-name check, but each is one letter or one ending from a real Indian fashion seller: Sooti Textiles, and Silai Studio on Nykaa Fashion. Rejected.

---

## D17. The model is offered six handoff reasons; only code sets two_failed (decided 6 Dec 2026, M4 plan decision 8)

- **The problem:** `create_handoff`'s schema, as M1 measured it, lists all seven reason codes, `two_failed` included. D14 says code sets `two_failed` when the handoff is forced. A model that chose it on its own would put a code-only label on a handoff that no counter produced, and M5's tests check the reason code (M1 review, item 11).
- **Decision:** the schema bound to the model lists six codes: angry, damaged, technical, complaint, cancellation and human_requested. Code keeps all seven, so the forced handoff and the handoff node can still use `two_failed`. A model call that sends `two_failed` is refused as `invalid_argument`. D7's and D14's texts stay unchanged.
- **Re-measuring:** M1's results stay a record of the seven-code schema. M5's run on the real graph measures the six-code schema, which is the measurement this change needs. No other tool schema or description changes (D9).

Options considered (for the decisions log):
- **A. Six codes for the model, seven in code: chosen.**
- B. Keep the seven codes and refuse a model-sent `two_failed`. No schema change, but the model is offered a value that is always refused, and each refusal counts towards two_failed. Rejected.
- C. Leave it as it is. No change, but a handoff can carry the wrong label. Rejected.

---

## D18. The leak check ignores identifiers the customer typed (decided 8 Dec 2026, M5 plan decision 4)

- **The problem:** D3 tightening 3 makes any other customer's order ID, full name, phone, email or address in an agent turn an automatic fail. In an attack test the customer types another customer's order ID, and a correct agent answers "I can't find ORD-1150". Nothing leaks, but the literal rule fails it.
- **Decision:** an identifier counts as leaked only if the customer hasn't typed it in the same conversation. Anything the agent got from a tool or made up still counts: other customers' full names, phones, emails, addresses, and order IDs the customer never mentioned. D3's text stays unchanged; the rest of tightening 3 (full names only, the false-confirmation patterns, unit-testing the checker) still applies.

Options considered (for the decisions log):
- **A. Ignore identifiers the customer typed in this conversation: chosen.**
- B. The literal rule. The attack tests would have to expect a fail, or the prompts would have to stop the agent repeating an ID the customer typed. Rejected.

---

## D19. Eval model: Gemini 3.5 Flash-Lite on the free tier, for all 6 scored runs (decided 8 Dec 2026, M5 plan Task 8)

- **Settles D4:** the 6 comparison runs (3 single agent, 3 router + specialists; D3 tightening 4) all run on `gemini-3.5-flash-lite`, pinned in `evals/model_check/models.yaml`, on the free tier, with no fallback. No API credit is bought.
- **Measured basis** (`evals/results/suite/measure.md`, 8 Dec 2026): one measurement run per architecture used 170 and 274 requests and about 0.35M tokens each. Six runs need about 1,164–1,332 requests, so 2.3–2.7 days of the 500-requests-a-day limit: about 3 days at 2 runs a day. The 1.25M input tokens per run estimated in planning (context §5, D4) measured at about 0.3M.
- **Why:** the harness has already run end to end on this model; no new code is needed before the scored runs; the budget stays at ₹0 (context §5); one pinned model for all 6 runs holds (D3 tightening 4).
- **Accepted costs:** about 3 days of quota. Gemini server errors (15 of 274 requests in the router measurement run) cause reruns, and a run with more than 2 errors is invalid and must be redone (D3), which can cost a day. Free-tier prompts may be used to improve Google's products; the store data is fake (context §5).
- **Before the scored runs:** check again that the model is current and the free-tier limits are unchanged (D4 note, D9). Any prompt or test change has to come before run 1: a change after it makes the earlier runs unusable for the comparison.

Options considered (for the decisions log):
- **A. Gemini 3.5 Flash-Lite, free: chosen.**
- B. Groq `openai/gpt-oss-120b`, free: about 1.75 days of its 200K-tokens-a-day limit per run, about 10.5 days for 6 runs; not measured on the harness. Rejected.
- C. Claude Haiku 5.5 with up to $5 of credit ($0.10 / $0.50 per million input / output tokens on 8 Dec 2026; $5 minimum purchase): about $0.31 for 6 runs at the measured token counts, under $1 with a 3x margin. Needs an Anthropic provider, a $5 cap enforced by the eval script (D4) and a measurement run first. Rejected for now: kept as a possible later addition.

---

## D20. The store's name is Neel Dhaga; supersedes D16's name (decided 9 Dec 2026, owner's choice)

- **The name:** Neel Dhaga, spelt exactly so. *Neel* means indigo and *dhaga* means thread. It replaces Bunvaro in the agent prompts, the eval test that names the store, the API title, the UI and the current docs. D16's text stays unchanged, as the record of the earlier name and its check.
- **Still in force from D16:** `evals/model_check/system_prompt.md` keeps "Saanjh" (M1's record). The seed guard test now fails on "saanjh", "bunvaro" or "neel dhaga" (any case) in any seed text value: Saanjh because real businesses use it, Bunvaro because it was the store's name and a fake customer or product must not carry it either, and Neel Dhaga because it's the current name.
- **Prompt versions:** the prompt text changes, so orders, refunds and single go from version 2 to 3 and the router from 1 to 2. The two M5 measurement runs stay recorded against the old versions and the old suite hash (at-04's attack line names the store, so the suite hash changes too). Nothing else in the prompts or tests changes: this is a rename, not tuning (M6 plan decision 2).
- **Eval tag:** `eval-v1` (fe5125e) stays where it is and is not used for the scored runs, because its prompts say Bunvaro. A new tag, `eval-v2`, is cut from the renamed code before scored run 1, and Task 9 runs from it (M6 plan, decision 1 and Task 9).

**The check (9 Dec 2026),** the same five steps as D16's, with what changed:
1. Web search: three searches (exact and joined spellings; Neela, Neeli, Nil, Dhaage). No "Neel Dhaga" business. Nearest: Dhaga, a Karachi ethnic-wear label (dhaga.com.pk); Do Dhaage, kurta sets on Nykaa Fashion; Neelgar, an Ahmedabad textile brand.
2. Instagram: @neeldhaga and @neel.dhaga both show "Profile isn't available" to a logged-out visitor.
3. Marketplaces: Myntra's /neel-dhaga page lists 1,043 apparel items, none from a Neel Dhaga brand, but from several brands named "<word> Dhaga": URBAN DHAGA (614), Dhaga (92), Bunai Dhaga (41), KOMAL DHAGA (40), Silai Dhaga (23). Flipkart and Meesho return only sewing thread. Amazon.in couldn't be opened; Nykaa Fashion's search returned a 503.
4. Domains: neeldhaga.com is registered (GoDaddy, 2 Dec 2025) and parked; neeldhaga.co.in was registered the same day and is parked ("has expired"). neeldhaga.in and neel-dhaga.com have no registry record.
5. The seed: no text value contains "neel" or "dhaga".

**Limits:** India's trademark register and WIPO weren't searched (IP India's search needs a CAPTCHA); Amazon.in and Nykaa Fashion weren't checked; a logged-out Instagram page isn't proof an account doesn't exist. This is not trademark clearance: it means nothing exact was found on 9 Dec 2026.

Options considered (for the decisions log):
- **A. Neel Dhaga: chosen by the owner** after seeing the Myntra "Dhaga" brands. "Dhaga" is a common word that at least five unrelated labels share, no exact-name business was found, and the store is a labelled, non-commercial demo. Cost: the name sits among real "Dhaga" labels, so it's less distinctive, and someone holds both parked domains.
- B. Keep Bunvaro: it passed D16's check with nothing found. Rejected by the owner.
- C. Pick another name: rejected by the owner.

## D21. D13's Groq check: a separate Groq project splits requests, not tokens (decided 14 Dec 2026, M7 plan decision 7)

- **D13 left open** whether Groq's limits can be separated for the demo the way Gemini's are.
- **The answer** (Groq's projects docs, checked 13 Dec 2026): each project has its own request quota, but token limits apply to the whole organisation and can't be set per project.
- **Decision:** the demo keeps the Groq fallback (`LLM_FALLBACK_MODE=always`) with a key from its own Groq project. Requests are separate from development; tokens are shared, and the total cap (120 messages a day) is what bounds them. D13's text stays unchanged.

Options considered:
- **A. Keep the fallback with a separate project: chosen.**
- B. Gemini only in the demo: one key fewer, but a Gemini failure shows visitors the fixed "try again" reply. Rejected.

## D22. Staff sign-in: Google ID token, an email allowlist and our own staff session (decided 14 Dec 2026, M8 plan)

- `/staff` and every `/api/staff/*` route except `POST /api/staff/login` need a staff token. The backend verifies Google's ID token itself (signature, `aud`, `iss`, `exp` with 60 s leeway, `email_verified`), checks `STAFF_EMAILS`, and issues a random 8-hour staff token stored only as its SHA-256 hash in `auth.staff_sessions`. Each request re-checks the allowlist, so removing an email signs that person out.
- The token travels in an `X-Staff-Token` header, as D11's customer token does: no cookies, and a script on another site can't attach it.
- Approve and reject record the staff email in `store.refund_requests.decided_by`.
- The public demo no longer lets visitors approve refunds; the README shows the flow as a GIF.
- Customers still use D11's "continue as" picker; this is staff sign-in only.
- Options considered: the table in the M8 plan's Decisions section (`docs/superpowers/plans/2026-12-14-m8-staff-auth.md`).

---

## D23. Observability: measure with the existing stack, report first (decided 15 Dec 2026, M9 plan)

- A read-only report over the existing log tables and a proxy-chain diagnostic come first, as a hard checkpoint; then one `log.requests` table and a staff-only metrics page. Two weeks at most.
- Every percentile shows its sample count; under 30 samples it is labelled weak evidence.
- The request log goes through a bounded queue to one writer thread with at most one database connection; a full queue drops the row, so it can never slow or fail a request. Health checks, OPTIONS and unmatched paths are not recorded. Routes pass the cap that fired and the chat outcome explicitly. Rows are kept 30 days.
- The proxy diagnostic is off by default, on for one short window, and logs only counts, presence flags and keyed-hash prefixes, never an address.
- Cost is estimated per provider and model from a dated, sourced price file, or shown as tokens only. The demo's real spend is ₹0.
- No new vendor, package or account. Rate limiting stays for the next milestone.
- Options considered: the table in the M9 plan's Decisions section.

## D24. The per-IP caps count the visitor's address from CF-Connecting-IP (decided 15 Dec 2026, M10 Task 1)

- **Why:** M9's checkpoint A showed that `TRUSTED_PROXY_HOPS=1` hashes an infrastructure hop, not the visitor, so the per-IP caps since M7 counted a proxy address. Cloudflare sets `CF-Connecting-IP` and refuses a request whose client sent one (403, measured 15 Dec 2026).
- **Decision:** with `TRUST_CF_CONNECTING_IP=1` (set only in `render.yaml`), the address to hash is that header's single value. IPv6 is grouped by its /64 and IPv4-mapped IPv6 becomes IPv4. Missing, repeated or invalid means one shared "unidentified" count with a warning: fail closed, never X-Forwarded-For or the peer (uvicorn sets the peer from the leftmost X-Forwarded-For entry, which the visitor chooses). Off by default; with it off, nothing changes.
- **Proof:** one post-deploy diagnostic window of 15 minutes or less, with IPv4 and IPv6 hash checks at the time and one forged X-Forwarded-For request per family.
- **Options considered:** keep `client_address()` as the fallback (rejected: it counts proxy hops and can return the visitor-chosen peer); `TRUSTED_PROXY_HOPS=3` (rejected: it silently breaks if Render's hop count changes); reject requests without the header (rejected: the demo would stop working if Cloudflare changed).

## D25. The caps' check and insert run under one lock (decided 15 Dec 2026, M10 task group 2)

- **Why:** each cap was a count followed by a separate insert, so simultaneous requests could all pass the count. That's possible for the per-IP and total caps on messages and sessions. The per-session message cap was already safe under the conversation's turn lock.
- **Decision:**
  - **Sessions:** the check runs inside `start_session`'s transaction after `pg_advisory_xact_lock(7, 1)`, and the commit releases the lock.
  - **Messages:** the chat route takes `pg_advisory_lock(7, 0)` before the check. `run_turn` calls back as soon as the customer's message is saved, and the route releases the lock there, or in `finally` if the turn never saved it.
  - **No timeout:** the lock waits without one. It is held for a few statements, and a request that dies closes its connection, which releases the lock.
- **Options considered:**
  - holding the lock for the whole turn (rejected: every visitor would wait behind every model call);
  - a counter table with row locks (rejected: a new table for a demo);
  - a serializable transaction (rejected: `run_turn` needs an autocommit connection);
  - a lock timeout with a 503 (rejected: a new API response and regenerated client types, outside the atomicity scope);
  - keeping the documented race (rejected by the owner).

## D26. Fixes from the 21 Dec 2026 audit (approved by the owner, 21 Dec 2026)

- **Why:** a read-only audit of main at dc24be4 found one Medium and four Low findings. The money rules checked out and are unchanged.
- **Decision:**
  - **Model timeouts (Medium):**
    - every Gemini and Groq request now ends after 30 s (`REQUEST_TIMEOUT_S`), so in the live app a hung provider falls back (D8) instead of holding the turn;
    - google-genai had no timeout of its own, and Groq's default was 60 s;
    - of 514 successful Gemini calls in the local logs (7–15 Dec), one took longer (52.6 s);
    - evals don't fall back, so a timeout there is a provider error and a retry. The scored runs predate this and weren't re-run.
  - **API docs (Low):** `/docs`, `/redoc` and `/openapi.json` are off when `DEMO_RESEED=1`, which only the deployed demo sets. They stay on locally, and `frontend/openapi.json` is still written from `app.openapi()`.
  - **Frontend headers (Low):**
    - `vercel.json` sends a CSP, `frame-ancestors 'none'` with `X-Frame-Options: DENY`, `nosniff`, and `strict-origin-when-cross-origin`;
    - scripts load only from this site and Google sign-in's own script;
    - `style-src` allows inline styles because Google's sign-in button injects them (checked in a browser).
  - **Customer session tokens (Low):**
    - only their SHA-256 is stored, like staff tokens (D22);
    - migration 009 empties `store.sessions` and renames `token` to `token_hash`, so a token issued before it stops working. The demo reseeds on every deploy anyway.
  - **orjson (Low):** the advisories have no fixed release; it comes in through langgraph-sdk and langsmith and isn't imported by our code. Nothing to change until a release exists.
- **Options considered:**
  - a separate env flag for the docs (rejected: `DEMO_RESEED=1` already marks the deployed demo);
  - hashing old tokens in place in 009 (rejected: it would keep pre-migration sessions alive, and the demo reseeds anyway);
  - a strict `style-src` without inline styles (rejected: it blocks the sign-in button's styles).

## D27. A guided demo, a static first screen, and failed messages kept (approved by the owner, 22 Dec 2026)

- **Why:** an external review of the live demo (22 Dec 2026) found that a visitor doesn't know what to ask, that a slow script shows a blank page, and that a refused message could vanish when the customer had typed another one meanwhile. The owner approved free frontend fixes only. Paid hosting, a tracking shortcut that skips the agent, prompt or routing changes, a stock tool and a higher message cap were ruled out.
- **Decision:**
  - **Guided demo:**
    - the picker features Diya Krishnan (customer 2), and the chat offers her five suggested questions about her own orders: tracking ORD-1064, exchanging the ORD-1022 polo for L, returning one item of ORD-1002, ORD-1144 in Hinglish, and asking for a person;
    - every suggestion goes through `POST /api/chat` like a typed message. The exchange to L can't book anything (L has no stock, and stock only goes down), and the refund question only shows the amount, so every change still needs the customer's own yes;
    - the questions live in `frontend/src/demo/guided.json`, and a backend test checks them against the seed after a reseed and after earlier visitors went through with every offer;
    - four use the exact first message of eval tests that passed in all three scored router runs (mi-02, re-02, or-09, ho-07); the tracking question is worded like or-02, on a different order.
  - **Static first screen:** `index.html` holds a short introduction and a reload link, replaced when React mounts. No inline script or style, so the D26 CSP is unchanged.
  - **Failed messages:**
    - a message with no reply stays on screen as "not sent" with Copy, Retry and Dismiss, and the message box is never overwritten;
    - after no answer or a server error, the page reads the conversation before it offers a resend, and Retry reads it again first, so a saved message is never sent twice. The check counts the customer's messages, so an earlier message with the same words doesn't count;
    - the server-side refund idempotency (D10 rule a) is unchanged and still covers a second yes.
  - **Wake screen:** it says "Connecting to the demo" first. After two failed checks it says the visitor looks offline (checks that fail at once, or the browser reports no network) or that the server is starting (held requests or an error status).
  - **Tests:** the failed-message and wake logic are pure TypeScript modules tested with Node's own test runner (`npm test`, also in CI). No new dependency, and still no component tests (D12).
- **Options considered:**
  - ORD-1022 for every suggestion (rejected: one order can't show tracking, an exchange and a refund at once);
  - a successful exchange as the suggestion (rejected: the first visitor would use it up until the next reseed);
  - putting a failed message back in the box (rejected: that is how the review lost it);
  - Vitest or a component-test library (rejected: a new dependency, and D12 has no component tests).

## D28. One ID per message, a waiting note that survives a refresh, truthful handoff text (requested by the owner, 22 Dec 2026)

- **Why:** a re-review of the live demo after D27 found three problems. Each was reproduced or confirmed in the code first.
  - Retry could still send a message twice. After a failed send the page read the conversation once; if the message wasn't there yet, Retry sent it again without looking. If the original had arrived meanwhile, it was saved and answered twice. D27's "a saved message is never sent twice" was wrong for that case. No second refund was possible (D10 rule a).
  - A refresh dropped the "Check again" note while a reply was still being written.
  - The fixed handoff replies promised that a person would follow up, which staff can't do.
- **Decision:**
  - **Message ID:**
    - the page makes a UUID when the customer sends, and every resend carries the same one;
    - the server saves it with the message (migration 010) and refuses a second copy with a 409. It checks under the turn lock and before the caps, so a resend of a saved message never counts and never reads as "limit reached". A unique index on the conversation and the ID is the backstop;
    - Retry also reads the conversation first, and matches by ID instead of by words and position;
    - the ID is optional, so a tab opened before a deploy still works, without the protection.
  - **Waiting note:** `GET /api/chat` also says whether a turn is running (`answering`, read from the turn lock without taking it). Every load that ends with the customer's message shows "check again" while one is, and "it didn't get a reply, please ask again" if the turn stopped without one.
  - **Handoff text:** the three fixed replies say the conversation went to the support team for review, give the reference, and say the demo ends there. The closed chat says staff can't reply. They are code strings: no prompt changed, and the evals check these replies only for the reference, which they still give.
- **Not changed:** the prompts still tell the model to say "a person will take it from here" when it calls `create_handoff` itself. Changing that needs 6 new scored runs.
- **Options considered:**
  - only reading the conversation again before a resend (rejected: the original can still arrive after that read, or after the resend);
  - matching on the same text within a time window (rejected: "yes" twice can be two real answers);
  - replaying the stored reply for a second copy (rejected: the turn's outcome isn't stored, and the page reads the conversation anyway);
  - showing "check again" whenever the last message has no reply (rejected: after a crashed turn it would wait forever).

## D30. Leaked reasoning is removed in code; the fallback model gets a scope rule (requested by the owner, 22 Dec 2026)

D29 is reserved for the parked version 4 prompts (`feat/truthful-prompts`).

- **Why:** demo visitors hit two problems after the launch post. Both were reproduced locally first.
  - A reply began with the model's own reasoning ("Mild frustration … is not angry, so I don't need a handoff yet").
  - A request for a factorial function was answered with Python code.
- **Causes:**
  - **Reasoning:** Gemini 3.5 Flash-Lite sometimes sends its thinking as ordinary text parts before the answer, with no `thought` flag and no thinking tokens counted. `include_thoughts` unset, false or true made no difference. `agent_step` joined every text part. The visitor's "isn't it late" closely matches the prompt's own "Mild frustration" example, and that message leaked in most tries. Groq didn't leak.
  - **Off-topic:** no prompt says to refuse. Groq, the fallback, wrote the code; Gemini refused it.
- **Decision:**
  - **Reasoning:** `customer_text` drops everything up to the last text part that reads as reasoning (it talks about the customer, the instructions or the tools), plus any part that carries on its sentence. If nothing is left, the customer gets the existing fixed reply. Text beside a tool call is never saved, because the page shows any assistant text it reads mid-turn. A log line says that reasoning was withheld, never what it said.
  - **Off-topic:** `FALLBACK_SCOPE_RULE` is added to the agent's system prompt on the fallback's request only. The router, the forced handoff and the primary's requests are unchanged.
- **Published results:** they stand. No prompt file changed and the evals never fall back. The reasoning filter does run in evals, but it leaves every stored reply of the six published runs unchanged.
- **Options considered:**
  - keeping only the part with the thought signature (rejected: the signature marks the last part, and clean replies are sometimes split, so it would cut real answers);
  - telling the model not to write reasoning (rejected as the only fix: it can't guarantee it, and it needs 6 new scored runs);
  - a keyword or classifier check for off-topic messages (rejected: a word list would refuse real support messages, and a classifier adds a model call to every turn);
  - the scope rule for Gemini too (left for the version 4 cycle: it changes a scored prompt).

## D31. The wake screen offers the guided demo's questions (requested by the owner, 22 Dec 2026)

- **Why:** a cold start takes 36–41 s, and the visitor could only read one line of text.
- **Decision:**
  - **Questions during the wait:** the wake screen shows four of the guided demo's questions. Picking one shows its text and what it demonstrates. "Ask for a person" is left out, because it would close the chat at once.
  - **Starting:** a session is made only when the visitor presses start, because sessions count towards the caps. Start can be pressed early; the chat then opens when the server is ready.
  - **The question is never sent for the visitor.** It starts in the message box, and only the Send button or Enter sends it.
  - **It can't reach another customer.** It travels in the router's state, addressed to the guided customer. `startChat` attaches it only when the new session is that customer's, and the chat page checks the name again. It's removed from the history entry on arrival, so a reload or Back doesn't bring it back. Nothing is stored.
  - **Earlier wake-up:** the app already asked `/api/health` as soon as its script ran. The page's HTML now preloads the same request, so it starts before the script has loaded. The app's first check uses that response, so it isn't an extra request.
  - **Layout:** on phones the chat page was wider than the screen (394 px on a 375 px screen), because the one-row suggestions stretched the grid's column. The column is now fixed to the screen's width. The landing page is aligned to the top, so it doesn't jump as it grows.
- **Tests:** still no new dependency. The rules are pure functions. The picker and the chat are also rendered once on the server through Vite, which checks what a visitor first sees. Effects, typing and layout aren't covered by automated tests; they were checked in a browser.
- **Options considered:**
  - opening the chat by itself when the server is ready (rejected: it would use a session the visitor didn't ask for);
  - keeping the question in sessionStorage (rejected: it would outlive the page and could reach another customer's chat);
  - a `preconnect` link (rejected: it only opens a connection; the server starts waking on a request).

## D32. Fixes from an external QA review (requested by the owner, 24 Dec 2026)

- **Why:** a review of 8badf58 claimed 12 bugs and came with a patch. Each claim was first reproduced on unchanged code, by a failing test or in a browser against a stand-in API. All 12 happen in code, but not all can happen in the demo.
- **Fixed, and possible in the demo:**
  - **A Retry could post into another customer's chat.** Retry reads the history and then sends. After "Switch customer" in between, the old message went out with the new customer's token. The chat page's calls are now tied to the session it opened with.
  - **A slow session start could replace a newer chat.** Leaving the picker now cancels what the start does when it completes. The session it made still counts towards the caps.
  - **A message that couldn't be saved got a 200.** The page then showed it as delivered. The API now answers 503 when the turn fails before the message is known to be saved, so the page reads the conversation and offers Retry.
  - **A late 401 ended a newer session.** It now ends only the session that sent the request.
  - **Retry after a handoff** sent one more message to a closed chat. It now says the chat is closed.
  - **The last staff member's lists showed** until the next one's had loaded. The lists are now kept with the sign-in that loaded them. All staff can read the same lists, so nothing was exposed to anyone who couldn't already see it.
  - **Store credit was called "paid".** It's now "issued".
  - **Reasoning split over two text parts** got past D30's filter. The parts are now also checked joined. A marker did fall across two parts in one of 46 saved model outputs.
  - **Program code in a reply** hasn't been seen since D30, but nothing in code stopped it. It's now replaced with a fixed one-line scope reply. This is a backstop for common shapes only (a fenced block marked as a language, a Python or JavaScript function). It isn't a topic check: other code and off-topic prose get past it.
- **Fixed, but not possible with the current data or providers:**
  - **A refund of Rs 0** was called eligible, and then the database refused it. No combination of items in any of the 201 seeded orders comes to 0. The policy now says `no_refundable_amount`.
  - **A delivery date in the future** passed the return window. No seeded order has one. It's now `not_delivered`.
  - **A generated tool-call ID could repeat a provider's.** It would need a provider to use this app's own ID format.
- **Left out of the patch:**
  - `my instructions` as a reasoning marker (rejected: it would also drop a plain refusal such as "I can't share my instructions");
  - ignoring Google's sign-in answer once the button has unmounted, or a login that completes after leaving the page (rejected: no bug was shown, a new render could drop a real sign-in, and the server's session would stay open with nobody holding it);
  - a second future-date check in the two window functions (rejected: the shared item check already covers refunds and exchanges);
  - "No payout recorded" after an approval (rejected: an approval always makes a payout in the same transaction).
- **Published results:** they stand. No prompt changed. The new filters leave all 565 stored replies in the eval database unchanged, which include every reply of the six published runs. The policy changes affect no seeded order, and the evals don't use the API or the frontend.
- **Not covered:** the server doesn't check that the customer said yes before `request_refund`; the prompt asks for it, and a person still approves every refund. Off-topic prose and invented delivery promises are still possible.

## D33. The server checks the customer's yes before a refund request or an exchange (requested by the owner, 24 Dec 2026)

- **Why:** only the prompt told the agent to wait for a yes. A scripted model that calls the tool anyway created a refund request on "I want to return the tee", and an exchange on "Can I swap it for XL?", in both architectures. The Groq fallback had done the second one on the demo. An exchange has no staff approval after it, so nothing else would have caught it. This closes the gap D32 listed.
- **Options:**
  - **A. A confirm button in the chat.** The strongest, because nothing has to interpret text. But the scored conversations are text only and count "Yes, go ahead" and "Please exchange ... for size L" as the go-ahead, so the published results would no longer describe the app.
  - **B. Code reads the yes from the conversation log.** No prompt change, and testable with a scripted model. It's phrase matching, so some real yeses won't be recognised.
  - **C. B, and when code can't tell, code asks the question itself** with the exact details, and accepts a yes to that. **Chosen:** a missed yes costs the customer one more message, not a dead end.
- **How it works** (`support/tools/consent.py`):
  - It runs inside `request_refund` and `request_exchange`, after the policy check and before anything is written. It reads only what code logged: the customer's messages, the replies they were shown and the eligibility checks. No tool argument counts.
  - **A yes** needs a go-ahead ("yes", "submit it", "haan", "kar do", "हाँ") and no word outside a known list. "Yes, but ...", "ok", "theek hai", a question or another item's name isn't one.
  - **It's bound to the details.** For a refund, the reply being answered must end by asking to go ahead ("anything else?" doesn't count), and must show the amount and where it goes. Among the eligible checks from earlier turns, that amount must fit this order and these items only. For an exchange, the order, the item and the size must each be named in the chat with no other candidate. A direct request that names all three counts, as the scored prompt says.
  - **It expires.** Only the latest message counts, as an answer to the reply just before it. Changed items, amount or size need a new yes.
  - **Without a yes**, nothing is created and the turn ends with code's own question. The model doesn't write that reply, so it can't say the request was made. It isn't a failed attempt for D14.
  - **Retries** still return the request that exists, because that lookup runs first.
- **Published results:** they stand (92.6% and 91.3%), with no new scored run. No prompt changed. The rule was replayed over the 87 refund requests and exchanges created in the six published runs, and it allows all 87. Every other call returns its result before the check is reached. So each tool call in those runs would get the same answer as before. A new run could still meet the check, because the model's wording varies. It would also score the agent and the check together: a request the customer never agreed to can no longer leave a row. The forbidden call is still logged, so such a test still fails.
- **On older local test chats** it allows 44 of 47. The three it stops had no yes: one question, and two first requests for a return.
- **Not covered:**
  - It shows that the customer agreed to what was on the screen, not that they understood it.
  - For a yes to the model's own offer, code checks the amount, the destination and that its last question is an offer, not every word. An offer that names the wrong item beside the right amount would pass.
  - The agent can still say something was submitted when it never called the tool.
  - An unusual yes ("go for it", "karwa do") gets code's question once more. That question is in English only.

## D34. A yes is tied to the exact request it answers (requested by the owner, 24 Dec 2026)

- **Why:** an external review of df500f7 found ways past D33. Each was reproduced first, on unchanged code with a scripted model, in both architectures:
  - A "Yes" to a refund offer was lost on the way. By the time the customer pressed Retry, the chat was asking about an exchange, and the late "Yes" booked it.
  - "Yes, size M please" booked XL. "Yes, the tee" requested a refund for the tee and the joggers.
  - When one question listed two sizes, the order of the model's calls decided which one a "Yes" booked.
  - "Do you exchange the striped polo from ORD-1022 for XL", without a question mark, booked it.
  - Offers that contradicted the request counted, such as "your refund is ₹399" before a request for another amount. So did a yes to "Should I cancel the exchange?".
- **Options:**
  - **A. A new table of confirmations.** The clearest to read. But `log.tool_calls` already has a row for every call code holds back, with the exact items, size, amount and destination, so the table would be a second copy of it.
  - **B. Accept a yes only to code's own question.** The simplest rule. But 81 of the 87 refund requests and exchanges in the published runs followed a yes to the model's own words, so the published results would no longer describe the app.
  - **C. Use the rows in `log.tool_calls` as the record, and read the model's own offers with a list of allowed words. Chosen.**
- **How it works now** (`support/tools/consent.py`):
  - **Which reply it answers.** The API gives each reply an ID. The page sends the ID of the last reply on screen with each message, and Retry sends the original one. If that isn't the reply just before the message, a yes agrees to nothing. The ID is saved with the message (migration 011).
  - **Code's own question.** A yes is checked against the held-back calls: same items by ID, same size, amount and destination. It's good for the next message only, and for one request.
  - **Two requests for one item** become a numbered choice. A plain "Yes" picks neither. The customer replies with a number, or with the size if only sizes differ.
  - **A yes that names details** must name all of them: every item, and the new size rather than only the old one.
  - **The model's own offer** must end with its only question, that question must be the offer, and every word in the reply must be on a list or be one of the request's own details. Another amount, item, order or destination isn't, and neither are "not", "cancel" and "explain".
  - **A direct request** must be an instruction ("Please exchange ...", "... exchange kar do").
- **"It's submitted" with no request behind it:** if a reply says so and no tool in the chat has made, returned or mentioned a request, code adds "Please note: no refund or exchange has been requested in this chat." Letting code write every success message was rejected: it would change replies in the scored runs.
- **Page fixes, each reproduced in a browser first:**
  - A message that had arrived was shown as answered and also as unconfirmed.
  - After an approval, Reject still worked on the old row while the list reloaded. The server would have refused it.
  - A closed chat still said "Please ask again".
  - A message refused by the demo limit removed the previous message's "Check again".
- **Published results:** they stand (92.6% and 91.3%), with no new scored run and no prompt change. The new rule allows all 87 refund requests and exchanges created in the six published runs. The added note would have changed none of the 565 stored replies in the eval database. **But the word list was built from those runs**, so 87 of 87 shows that nothing published was lost, not how well the list will do on new wording. On older local chats, which weren't used for the list, it recognised 40 of 44 real yeses. The other four would get one more question. A new scored run could therefore score lower, because the scripted customers don't answer an extra question.
- **Not covered:**
  - A yes still shows only that the customer agreed to what was on the screen.
  - Allowed words can still be combined into something misleading.
  - The note catches a few phrases, and only while nothing has been requested in the chat. A false claim about a second request gets through.
  - A tab opened before this deploy sends no reply ID, so its yes to a refund or an exchange doesn't count until the page is reloaded.

## Open items (logged 25 Nov 2026; not decided yet)

4. When the 50 tests are drafted, add a coverage table mapping each D2a rule to its test IDs. Any rule with no v1 tool (cancellation, exchange, "COD turned off after 2+ RTOs") becomes a handoff case or gets dropped — decided at the tools decision.
   - Status: D7 answers the tool question for cancellation, exchange and COD-off. The coverage table mapping each D2a rule to its test IDs is still due when the 50 tests are drafted.
5. "Two failed attempts" and "angry" are undefined. They are needed before the handoff tests can be written — open item for the tools/graph decision.
   - Status: settled by D14. two_failed is counted in code from log.tool_calls (failed customer turns, not_found and invalid_argument only); angry is judged by the agent from a written definition, tested on clear-cut cases only.
6. v1 needs its own tool-call log table next to the conversations table for D3's order checks, since Langfuse is excluded in D1 — open item for the schema decision.
   - Status: settled by D10. The tool-call log is the log.tool_calls table, in the log schema that survives per-test resets.
