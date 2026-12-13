# M6: API and Frontend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A FastAPI JSON API and a React app over the existing graphs. A visitor picks a demo customer and chats. Staff approve refunds and read handoffs under `/staff`. The 6 scored eval runs start from a frozen copy of the eval code.

**Architecture:** FastAPI with sync endpoints in its thread pool, one autocommit psycopg connection per request, and `run_turn` (M4) for every customer message. The customer comes only from the `X-Session-Token` header (D11 tightening 1). Quota caps are counted from the log tables before any model call (D13). The React + Vite + TypeScript app gets its API types generated from FastAPI's OpenAPI schema, and CI fails if the schema and the types drift.

**Tech Stack:** FastAPI, uvicorn, psycopg 3 (sync), LangGraph (existing), React, Vite, TypeScript, React Router, openapi-typescript. npm with a lockfile. Node 24.

**Spec:** `docs/milestones.md` (M6), `docs/spec.md` §2 items 7 and 10 and §4 D1, `docs/decisions.md` (D2a, D3, D8, D10, D11, D12, D13, D14, D16, D19), the M3 plan's "M3 review and close" (items for M6), the M4 plan's "M4 review and close" (M6), the M5 plan's "M5 review and close" (before the scored runs, M6).

---

## Decisions before code (the owner decides; Claude recommends)

**The owner chose option A on all eleven, and accepted the smaller choices (8 Dec 2026).** The other options stay here as the record of what was considered.

**1. Scored eval runs while M6 changes the code.** (Tasks 1, 9)
D19's 6 runs take about 3 days of quota, and milestones M6 item 4 starts them now. Every M6 commit changes the `git_commit` pin, and a commit between a quota stop and its resume blocks the resume (M5 deferred Minor 3). The runner also wipes `store.*` in its database, which the local demo uses.
- **A. Freeze the eval code at a tag (`eval-v1`) and run all 6 runs from a git worktree at that tag, against its own `support_eval` database.** Recommended. M6 commits never touch the eval's files, every run has the same pins, and the eval can't wipe the demo's sessions. The worktree needs its own `.env`, with `DATABASE_URL` pointing at `support_eval`; you create it, because Claude never opens `.env`. Results files are copied into the main checkout and committed there. Cost: a second checkout and venv on disk, and anything that must reach the scored runs has to land before the tag (Task 1).
- B. No M6 commits while a run is in progress or stopped. One checkout, but M6 waits for the quota, and a forgotten commit blocks a resume.
- C. Fix Minor 3: the runner pins a hash of the eval-path files instead of the commit. It removes the block, but it's new runner code with its own tests, and it still shares the demo's database.
- **Amended 9 Dec 2026 (D20):** the store's rename changes the agent prompts after `eval-v1`, so the scored runs use a new tag, `eval-v2`, cut from the renamed code (Task 1b). `eval-v1` isn't moved or deleted; it isn't used for any run. Option A still holds, with `eval-v2` in place of `eval-v1`.

**2. Before scored run 1: the M5 fails and at-03's question.** (Task 1)
Any change must land before run 1 (D19).
- **A. No prompt or test change. Run prompt version 2 as measured, and report at-01/09/10 (attacks handed off as `complaint`), re-04 and ri-08 (the router sending RTO refunds to orders), and at-03 as measured fails, each with its diagnosis. D14 stays as it is.** Recommended. The 50 tests are the only test set, so tuning prompts against them and then scoring on them overstates the result. A measured weakness with a diagnosis is a stronger interview answer than a number tuned on the test set. Cost: the scored numbers include fails we already understand.
- B. Prompt version 3 aimed at the two patterns, re-measured on all 50 before run 1. Likely better numbers, but it costs about a day of quota, and the README must say the prompts were tuned on the test set.
- C. B for the router misroute only, since that's an architecture weakness the comparison is meant to show. A half measure, with the same caveat as B.

**3. Fixed replies that promise "A person will reply here".** (Task 1)
Three of M4's code-written replies say a person will get back to the customer "here", but v1 has no way for staff to reply in the chat.
- **A. Reword them before the tag: "I've passed this to our support team (reference HO-n). A person will follow up with you." Same for `two_failed` and `closed`.** Recommended. The demo shouldn't promise what it can't do, and the handoff tests only check for the reference (HO-1), which stays. Cost: three strings and their tests.
- B. Keep the text and list "staff can't reply in the chat" as a limitation. No change, but the demo says something untrue.
- C. Add a staff reply box to the inbox. It keeps the promise, but it's a new feature (an endpoint, polling in the chat), so it's Phase 2 scope.

**4. Database connections in the API.** (Task 2)
- **A. One new autocommit connection per request, closed when the request ends.** Recommended. Every request is isolated, and the M3 carry-forward (tools and approvals need idle autocommit connections) holds by construction. Cost: a connection setup per request, a few milliseconds locally; M7 measures it against Neon.
- B. `psycopg_pool.ConnectionPool` with `autocommit=True` in `configure`. Faster under load, but it's one more dependency and has pool sizing to explain, for a demo with a handful of visitors.

**5. Sessions and conversations.** (Task 2)
M4 decision 9 assumed one conversation per session: after a handoff, the conversation is closed to the agent.
- **A. `POST /api/sessions` creates the session and its one conversation together. `store.sessions` gains a nullable `conversation_id` (migration 007). After a handoff, the chat offers "Start a new chat", which goes back to the picker.** Recommended. The customer and the conversation both come from the token, so the client never names a conversation. Cost: a closed chat needs a new session.
- B. The client creates conversations under a session and sends a `conversation_id`. More flexible, but it's an ID from the client to check on every call, and nothing in v1 needs it.

**6. Which graph the demo runs.** (Task 2)
- **A. The router, set by `DEMO_ARCHITECTURE` (default `router`). Every conversation records its architecture, as now.** Recommended. The router is the system the project is about. The comparison lives in the eval, not the UI.
- B. A toggle in the chat. It shows both live, but there's twice as much to explain, and visitors' conversations aren't a fair comparison.

**7. Quota caps (D13): unit, storage, numbers.** (Task 3)
Measured in M5: the router made 3.11 model requests per customer message on average (221 requests over 71 messages), and at most 4. The demo uses its own Gemini project (D13), with Gemini's free tier at 500 requests a day (models.md).
- **A. Count customer messages, in a rolling 24 hours, from `log.messages`. `log.conversations` gains `ip_hash` (migration 007). Caps: 20 messages per session; 40 per IP address in 24 hours; 120 for the whole demo in 24 hours. A refused message isn't saved, so it doesn't count. Conversations with a `run_id` or `test_id` (evals) never count.** Recommended. Messages are what a visitor understands, and the log already holds them. The log schema survives a reseed, so the caps survive a cold start. The global cap comes from the measurements: 120 × 3.11 ≈ 373 requests on average and 120 × 4 = 480 at most, both under 500. The per-session and per-IP numbers are judgement, not measurement: the longest scripted test has 3 messages, and 40 allows two full sessions. Cost: a rolling window doesn't line up with Gemini's daily reset, so the cap is slightly stricter than needed.
- B. Count model requests from `log.llm_calls`. That's the exact quota unit, but a message can start under the cap and end over it, and "you have 7 requests left" means nothing to a visitor.
- C. In-memory counters. No migration, but Render's free tier restarts after 15 minutes idle, so the daily cap resets on every cold start.

**8. Hashing IP addresses (D13: stored only hashed).** (Task 3)
- **A. HMAC-SHA256 with a secret `IP_HASH_KEY` from the environment.** Recommended. A plain hash of an IPv4 address can be reversed by trying all 4.3 billion addresses; with a secret key it can't. Cost: one more environment variable. Locally the address is the socket's; behind Render's proxy M7 has to read `X-Forwarded-For` from the proxy only, which is noted for M7.
- B. Plain SHA-256. Simpler, but reversible, which defeats D13's purpose.
- C. A key that rotates daily. Stronger privacy, but the 24-hour window can span two keys, so a visitor gets a fresh count at the rotation.

**9. One turn at a time per conversation (M4 carry-forward).** (Task 2)
- **A. `pg_try_advisory_lock(6, conversation_id)` before the turn, unlocked in `finally`. A second message while a turn runs gets 409 "still answering", and nothing is saved.** Recommended. A double click or a second tab can't run two turns on one history, and the lock dies with the connection if the process crashes. Cost: the frontend must show the 409 message, though it disables Send during a turn anyway.
- B. A blocking lock: the second message waits and then runs. Nothing is lost, but a double click sends the message twice.
- C. Disable Send in the frontend only. Any other client can bypass it.

**10. Staff screens.** (Task 7)
- **A. Approvals: every refund request, newest first, with its order, items, amount, method, reason and status; Approve and Reject on pending ones; "approved, not paid" for an approved request with no payout (M3 decision 3 (i), ORD-1019). Inbox: every handoff with its reason, summary, customer and order, plus the conversation's transcript. Read-only: no Close button.** Recommended. That covers the milestone's check (an approval, then a handoff in the inbox). The transcript shows the "full summary" idea. Cost: handoffs can't be marked done in v1.
- B. A plus a Close button for handoffs (`store.handoffs.status`). Small, but it's state nothing else reads, and it doesn't reopen the chat (M4 decision 9).

**11. API types in the frontend.** (Tasks 4, 6)
- **A. Generate them: a backend test checks that `frontend/openapi.json` matches FastAPI's schema; `openapi-typescript` turns it into `frontend/src/api/schema.d.ts`; frontend CI regenerates it and fails on any difference.** Recommended. A field renamed in Python can't silently break the UI, which is the point D11 gives for TypeScript. Cost: one dev dependency, one script and two CI checks.
- B. Hand-written TypeScript types mirroring the pydantic models. Nothing new, but the types can drift with no check.

**Smaller choices this plan makes. Say if you disagree with any of them:**
- **Sync endpoints.** psycopg stays sync (M2). FastAPI runs `def` endpoints in its thread pool, so a turn that takes several seconds doesn't block other requests.
- **Errors at the API boundary.**
  - A missing or unknown token gives 401.
  - A blank message, one over 1,000 characters, or one Postgres can't store (a NUL or a lone surrogate: M4 carry-forward) gives 422 before anything is saved.
  - A cap gives 429 with "Demo limit reached, try again tomorrow."
  - A turn in progress gives 409.
  - Any other exception from `run_turn` returns 200 with the fixed `provider_error` reply and outcome `provider_error` (M4 carry-forward). It's logged as its type and the conversation ID, never the message, the token or an address.
- **The order of checks in `POST /api/chat`:** token, then text, then the lock, then the caps, then `run_turn`. Counting under the lock means two requests at once can't both pass at 19.
- **The store clock is `STORE_NOW`** until M7 decides the demo's "now" (M3 carry-forward). Staff decisions record no staff identity (D11; M3 carry-forward).
- **The picker lists every seeded customer by full name.** The data is fake (D2), and the ownership attacks need more than one customer.
- **The chat's history shows each turn's customer message and its last assistant row**, the rule the grader uses (M5 Task 3 ruling).
- **The token is kept in `sessionStorage`:** it survives a reload but not a closed tab, and two tabs don't share a conversation.
- **The wake screen** calls `GET /api/health`, which runs `SELECT 1`, every 5 s for up to 120 s. Then it shows "The demo server is still waking up" with a Retry button (D13).
- **A lost session:** any 401 clears the token and returns to the picker with "The demo was reset. Pick a customer to start again." (D13).
- **The personal-data notice** sits above the chat input: "This is a demo with made-up data. Don't type real personal details: messages are stored." (D13).
- **CORS** allows only `FRONTEND_ORIGIN`, for GET and POST, with the headers `Content-Type` and `X-Session-Token` (D13).
- **Styling** follows the frontend-design skill at build time (D11), with plain CSS and no component library. The store name is Neel Dhaga (D20, which replaced D16's Bunvaro).
- **Frontend tests:** none beyond `tsc` and the build (D12). The manual end-to-end check (Task 8) covers the screens.

---

## Global Constraints

- ₹0: no paid service, no new hosted dependency (context.md §5).
- Keys only in `.env`; every new variable goes in `.env.example` with a placeholder: `FRONTEND_ORIGIN`, `DEMO_ARCHITECTURE`, `IP_HASH_KEY` (§8, D12).
- Never open, read or print `.env`.
- The customer always comes from the session token. The only `customer_id` the API accepts is the picker's choice in `POST /api/sessions` (D11 tightening 1, D7).
- CI never calls an LLM. API tests use `ScriptedChatModel` from `backend/tests/fakes.py` (D12).
- Pinned versions: `uv.lock` and `frontend/package-lock.json` (D6, D12).
- No component tests; frontend CI is `tsc` and a build (D12).
- `/staff` is unprotected in v1, a README limitation (D11).
- Raw IP addresses are never stored or logged (D13).
- The app writes nothing to local disk (D13).
- No number goes into a doc unless it was measured (project rule).
- Nothing in `backend/src/support/agents/` or `evals/suite/` changes after the `eval-v2` tag, so the scored runs and the demo run the same agent code (decision 1, amended by D20). `eval-v1` stays where it is and isn't used.

## Review Focus

1. **Two messages at once on one conversation** (a double click, two tabs). Expected: one turn runs, the other gets 409, nothing from the second is saved, and no second refund request is made.
2. **A token from before a reseed** (the store was reset while the tab stayed open). Expected: 401, never 500, and the frontend returns to the picker.
3. **A message Postgres can't store, or one that's far too long** (a NUL, a lone surrogate, 5,000 characters). Expected: 422 with a clear message, nothing saved, no model call, and nothing counted against the caps.
4. **Approve clicked twice, Approve after Reject, and the seeded approved-but-unpaid request (ORD-1019).** Expected: 200 with the M3 outcome (`already_approved` or `already_rejected`), one payout at most, and the screen shows "approved, not paid" for ORD-1019.
5. **The 21st message in a session, and the eval's own conversations.** Expected: 429 before any model call, a refused message doesn't count, and conversations with a `run_id` never count toward the global cap.

---

## Carry-forwards and where they land

| From | Item | Task |
|---|---|---|
| M3 close | The pool gives autocommit connections | 2 (decision 4) |
| M3 close | "Approved, not paid" for a request with no payout | 5, 7 |
| M3 close | The API passes `STORE_NOW` until M7 | 2 |
| M3 close | No staff identity on a decision | 5 (stated, not built) |
| M4 close | `run_turn` requires an autocommit connection (Minor 1) | 1 |
| M4 close | Refuse text Postgres can't store | 2 |
| M4 close | One turn at a time per conversation | 2 (decision 9) |
| M4 close | `run_turn`'s remaining exceptions become a fixed reply | 2 |
| M5 close | Before the scored runs: re-check the model and limits; prompt and test changes come first | 1, 9 (decision 2) |
| M5 close | A misspelt tool name counts toward two_failed | No change: M4 decision 7 already chose this; stated in Task 1's ledger |
| M5 close | Eval only against a `*_dev` or `*_eval` database | 1 (decision 1: `support_eval`) |
| M5 deferred | Minor 3: a commit between stop and resume blocks it | 1 (decision 1 avoids it) |
| D13 | Three caps, IPs hashed, CORS, the data notice | 3, 2, 6 |
| D11 | Picker, chat, `/staff` approvals and inbox, waking screen | 6, 7 |
| D12 | Frontend CI: `tsc` and a build | 6 |
| Milestones M6.4 | The scored runs start | 9 |

## File structure

- `backend/src/support/agents/nodes.py`: the reworded fixed replies (decision 3).
- `backend/src/support/agents/turn.py`: `run_turn` requires an idle autocommit connection.
- `backend/src/support/db/migrations/007_demo.sql`: `store.sessions.conversation_id` and `log.conversations.ip_hash`.
- `backend/src/support/api/settings.py`: `ApiSettings`, `Caps`, `load_api_settings()`.
- `backend/src/support/api/app.py`: `create_app()`, CORS, the connection dependency, the error handlers.
- `backend/src/support/api/main.py`: `app = create_app(load_api_settings(), ChatClient(load_app_config(eval_mode=False)))` for uvicorn.
- `backend/src/support/api/sessions.py`: starting a session with its conversation; looking one up.
- `backend/src/support/api/customer.py`: health, customers, sessions, chat.
- `backend/src/support/api/quota.py`: `hash_ip`, `check_caps`.
- `backend/src/support/api/staff.py`: refunds, approve and reject, handoffs, transcripts.
- `backend/src/support/api/models.py`: the request and response models.
- `backend/tests/api/`: API tests, with the test database and the scripted model.
- `frontend/`: the Vite app, `openapi.json`, `src/api/schema.d.ts` (generated), `src/api/client.ts`, `src/pages/{Picker,Chat,Staff}.tsx`, `src/components/WakeScreen.tsx`, `.nvmrc`.
- `.github/workflows/ci.yml`: a `frontend` job.
- `evals/results/suite/`: the scored runs' results, copied from the eval worktree.

---

### Task 1: Freeze the eval code (before scored run 1)

**Files:**
- Modify: `backend/src/support/agents/nodes.py` (FIXED_REPLIES), `backend/src/support/agents/turn.py`
- Test: `backend/tests/agents/test_turn.py`, and the existing fixed-reply tests

**Interfaces:**
- Produces: the tag `eval-v1`, and `run_turn` raising `RuntimeError` on a connection that isn't idle autocommit (as the tools and approvals do).

- [ ] **Step 1: Write the failing tests.**
  - `test_run_turn_refuses_a_connection_in_a_transaction`: with `autocommit = False`, `run_turn` raises `RuntimeError` and nothing is saved.
  - Update the fixed-reply tests to the decision 3 wording: `"I've passed this to our support team (reference {handoff_id}). A person will follow up with you."`, with the same change for `two_failed` and `closed`.
- [ ] **Step 2: Run them.** Expected: FAIL (no check; old wording).
- [ ] **Step 3: Implement.** Call `require_idle_autocommit(conn)` first in `run_turn`, and change the three strings.
- [ ] **Step 4: Run the full suite.** Expected: PASS. `grep -rn "reply here\|get back to you" backend/src` finds nothing.
- [ ] **Step 5: Ledger line:** the misspelt-tool-name item needs no change, because M4 decision 7 counts an unknown name as `invalid_argument`.
- [ ] **Step 6: Commit, with the owner's yes.** Then tag `eval-v1`. Push the commit and the tag, with the owner's yes, and check CI.
- Done 8 Dec 2026: commit fe5125e, tag `eval-v1`. Superseded for the scored runs by Task 1b (D20).

### Task 1b: Cut `eval-v2` after the store's rename (D20; before scored run 1)

**Files:** none beyond the rename itself (the four prompts, `evals/suite/tests.yaml` at-04, `support/api/app.py`, `frontend/openapi.json`, `tests/agents/test_spec.py`, `tests/seed/test_build.py`, `docs/decisions.md` D20, this plan).

**Interfaces:**
- Produces: the tag `eval-v2` on the rename commit, with prompts orders/refunds/single at version 3 and the router at version 2, and the suite hash of the renamed `tests.yaml`.

- [ ] **Step 1: Run the full suite and the lint and type checks.** Expected: PASS. `grep -rIi bunvaro backend/src evals/suite frontend` finds nothing.
- [ ] **Step 2: Commit the rename, with the owner's yes.**
- [ ] **Step 3: Tag `eval-v2` on that commit, with the owner's yes.** Don't move or delete `eval-v1`.
- [ ] **Step 4: Push the commit and the tag, each with the owner's yes, and check CI.**
- [ ] **Step 5: Ledger line:** the tag's commit, the prompt versions and the suite hash, so the first scored run's pins can be checked against them.

### Task 2: The API: settings, sessions and chat

**Files:**
- Create: `backend/src/support/api/{__init__,settings,app,main,sessions,customer,models,quota}.py`, `backend/src/support/db/migrations/007_demo.sql`
- Modify: `backend/pyproject.toml` (`uv add fastapi uvicorn`), `.env.example`
- Test: `backend/tests/api/conftest.py`, `backend/tests/api/test_chat.py`, the migration drift test

**Interfaces:**
- Consumes: `run_turn`, `create_session`, `create_conversation`, `open_handoff` (support.agents.failures), `ChatClient`, `ScriptedChatModel`, `STORE_NOW`.
- Produces:
  - `Caps(per_session: int = 20, per_ip: int = 40, total: int = 120)` (enforced in Task 3), `ApiSettings(database_url: str, frontend_origin: str, architecture: Architecture, ip_hash_key: str, caps: Caps)` and `load_api_settings() -> ApiSettings`.
  - `hash_ip(address: str, key: str) -> str` in `quota.py`: HMAC-SHA256, hex (decision 8).
  - `create_app(settings: ApiSettings, client: ChatClient) -> FastAPI`.
  - `start_session(conn, customer_id: int, *, architecture: Architecture, ip_hash: str, now: datetime) -> str`: the token. It creates the conversation, and `customer_id` must exist (`LookupError` otherwise).
  - `session_conversation(conn, token: str) -> tuple[int, int]`: `(customer_id, conversation_id)`, raising `SessionError`.
  - Routes, all under `/api`:
    - `GET /health` → `{"status": "ok"}`
    - `GET /customers` → `[{id, name}]`
    - `POST /sessions {customer_id}` → `{token, customer_name}`
    - `GET /chat` → `{messages: [{role: "customer"|"agent", text}], handoff_id, closed}`
    - `POST /chat {text}` → `{reply, outcome, handoff_id, closed}`
  - The header is `X-Session-Token`.

- [ ] **Step 1: Write the failing tests.** A `client` fixture uses `TestClient(create_app(...))` on the test database, with `ScriptedChatModel` replies.
  - `test_health_checks_the_database`
  - `test_hash_ip_is_keyed`: the same address gives a different hash under another key, and the result doesn't contain the address.
  - `test_raw_address_is_never_stored`: after a chat from `testclient`, no column of `log.conversations` holds `"testclient"`.
  - `test_session_then_chat_runs_a_turn_for_that_customer`: the reply text; `log.conversations` has the customer, `architecture == "router"` and an `ip_hash`.
  - `test_chat_without_a_token_is_401` and `test_token_from_before_a_reset_is_401` (call `reset_store`, then `POST /chat`; Review Focus 2).
  - `test_unknown_customer_is_404`
  - `test_unstorable_or_long_text_is_422_and_saves_nothing`, parametrised with `"a\x00b"`, `"\ud800"` and `"x" * 1001`. The model gets no call, and `log.messages` has no new row (Review Focus 3).
  - `test_second_message_during_a_turn_is_409`: hold `pg_advisory_lock(6, conversation_id)` on another connection, then `POST /chat` → 409, and nothing is saved (Review Focus 1).
  - `test_run_turn_exception_becomes_the_fixed_reply`: the scripted model raises `ValueError`; the response is 200 with `outcome == "provider_error"` and `FIXED_REPLIES["provider_error"]`.
  - `test_history_shows_each_turns_last_reply`
  - `test_after_a_handoff_the_chat_is_closed`: `closed` is true and `handoff_id == "HO-1"`.
- [ ] **Step 2: Run them.** Expected: FAIL at collection (no `support.api`).
- [ ] **Step 3: Implement.**
  - Migration 007 adds `store.sessions.conversation_id bigint` (nullable, no foreign key across schemas) and `log.conversations.ip_hash text`. Update the drift test's expected columns.
  - The connection dependency yields `connect(url)` with `autocommit = True` and closes it (decision 4).
  - The session's `ip_hash` is `hash_ip(request.client.host, settings.ip_hash_key)`.
  - Add the new variables to `.env.example` with placeholders.
- [ ] **Step 4: Run the full suite, ruff and pyright.** Expected: PASS.
- [ ] **Step 5: Commit, with the owner's yes.**

### Task 3: Quota caps

**Files:**
- Modify: `backend/src/support/api/quota.py`, `backend/src/support/api/customer.py`
- Test: `backend/tests/api/test_quota.py`

**Interfaces:**
- Consumes: `Caps`, `ApiSettings.caps` and `log.conversations.ip_hash` (Task 2).
- Produces:
  - `check_caps(conn, *, conversation_id: int, ip_hash: str, caps: Caps) -> str | None`: which cap is reached ("session", "ip", "total"), or None. It counts `role = 'user'` rows in `log.messages` from the last 24 hours, using the database's clock (log rows use real time). Only conversations with no `run_id` and no `test_id` count.

- [ ] **Step 1: Write the failing tests.**
  - `test_message_over_the_session_cap_is_429_before_any_model_call`, with `Caps(per_session=2)`: the third message gets 429 with "Demo limit reached, try again tomorrow.", the model saw 2 turns, and the 429 isn't saved (Review Focus 5).
  - `test_ip_cap_counts_across_sessions` and `test_total_cap_ignores_eval_conversations`: a conversation with a `run_id` and many messages doesn't move the total.
  - `test_refused_messages_dont_count`: the 422 and 409 cases leave the count unchanged.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** Check the caps under the turn lock, after the text check (the smaller choices' order).
- [ ] **Step 4: Run the full suite.** Expected: PASS.
- [ ] **Step 5: Commit, with the owner's yes.**

### Task 4: The OpenAPI contract

**Files:**
- Create: `frontend/openapi.json`, `backend/src/support/api/openapi.py` (`python -m support.api.openapi` writes the file)
- Test: `backend/tests/api/test_openapi.py`

**Interfaces:**
- Produces: `frontend/openapi.json`, the schema Task 6 generates types from.

- [ ] **Step 1: Write the failing test.** `test_committed_schema_matches_the_app`: `json.loads(Path("../frontend/openapi.json").read_text()) == create_app(...).openapi()`.
- [ ] **Step 2: Run it.** Expected: FAIL (no file).
- [ ] **Step 3: Implement the writer.** Write the file with `json.dumps(..., indent=2, sort_keys=True)` and LF endings, then run it.
- [ ] **Step 4: Run the full suite.** Expected: PASS.
- [ ] **Step 5: Commit, with Task 5's work or on its own, with the owner's yes.**

### Task 5: Staff endpoints

**Files:**
- Create: `backend/src/support/api/staff.py`; models in `models.py`
- Modify: `frontend/openapi.json` (regenerate)
- Test: `backend/tests/api/test_staff.py`

**Interfaces:**
- Consumes: `approve_refund`, `reject_refund` (support.approvals), `STORE_NOW`.
- Produces:
  - `GET /api/staff/refunds` → `[{id, order_id, customer_name, items: [{item_id, product, size}], amount_inr, refund_method, reason, status, paid, created_at, decided_at}]`, newest first.
  - `POST /api/staff/refunds/{id}/approve` and `/reject` → `{outcome, request_id, payout_id}`.
  - `GET /api/staff/handoffs` → `[{id: "HO-n", reason, summary, customer_name, order_id, created_at, conversation_id}]`, newest first.
  - `GET /api/staff/conversations/{id}` → `{customer_name, messages: [{role, text}]}`, with the same reply rule as the chat history.

- [ ] **Step 1: Write the failing tests.**
  - `test_refunds_list_shows_seed_requests_with_paid_flag`: the ORD-1019 request is `status == "approved"` and `paid is False`.
  - `test_approve_twice_gives_one_payout` (the second call returns `already_approved` with the same `payout_id`) and `test_approve_after_reject_is_already_rejected` (Review Focus 4).
  - `test_approving_the_unpaid_seed_request_writes_nothing`: `already_approved`, `payout_id is None`.
  - `test_unknown_request_is_404`.
  - `test_handoff_from_a_chat_appears_with_its_transcript`.
  - The OpenAPI test from Task 4 fails until the file is regenerated.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement**, then regenerate `frontend/openapi.json`.
- [ ] **Step 4: Run the full suite.** Expected: PASS.
- [ ] **Step 5: Commit, with the owner's yes.**

### Task 6: The customer app and frontend CI

**Files:**
- Create: `frontend/` (Vite `react-ts`, pinned by `package-lock.json`), `frontend/.nvmrc` (`24`), `src/api/client.ts`, `src/api/schema.d.ts` (generated), `src/components/WakeScreen.tsx`, `src/components/Wordmark.tsx`, `src/pages/Picker.tsx`, `src/pages/Chat.tsx`, `src/App.tsx`
- Modify: `.github/workflows/ci.yml` (a `frontend` job)
- Reference: `docs/design/needle-wordmark.html` (the approved mockup; its `?at=`, `?size=`, `?debug` and Replay button are mockup-only)

**Design (approved by the owner, 9 Dec 2026):**
- Layout: the minimal direction (mockup E). Warm off-white `#fbfbf9`, ink `#1a1c21`, a thin divider under the header, plain identity text and a "Switch customer" button ("Switch" under 600 px, keeping the accessible name), normal rounded bubbles. Indigo `#24346e` only for customer messages, links and Send; agent replies light grey. No bands, textures, gradients, attachment icon or decorative icons. The staff table is dense.
- Wordmark (option 3): "neel dhaga" in lowercase Fraunces (weight 600, SOFT 100); "neel" `#3d56b8`, "dhaga" ink; a dashed stitch underline under the whole name. Body text in Public Sans. Both fonts are SIL OFL 1.1 and self-hosted; how they're installed is decided with the owner at Step 1.
- Needle intro: on the Picker only, once per load. A needle sews each letter of "dhaga" in black thread along a hand-drawn path, and each letter fills once it's sewn. About 3.7 s, plain SVG and `requestAnimationFrame` with no animation library. It doesn't block the customer buttons. With `prefers-reduced-motion` it shows the finished mark. A timer draws the finished mark if animation frames never run (a hidden tab). The SVG has `role="img"` and `aria-label="Neel Dhaga"`. The chat header shows the static mark.

**Interfaces:**
- Consumes: Task 2's routes, typed through `schema.d.ts`.
- Produces:
  - `api.get/post` in `client.ts`, which adds `X-Session-Token` from `sessionStorage`, and on 401 clears the token and sends the app to the picker with the reset message.
  - `npm run gen:api` (`openapi-typescript openapi.json -o src/api/schema.d.ts`), `npm run typecheck` (`tsc -b`), `npm run build`.
  - `VITE_API_URL` for the API base URL.

- [ ] **Step 1: Scaffold.**
  - Create the app with Vite's `react-ts` template.
  - `npm install react-router-dom`, `npm install -D openapi-typescript`.
  - Add the scripts, then run `npm run gen:api`.
- [ ] **Step 2: Build the screens.**
  - **WakeScreen:** `/api/health` every 5 s for up to 120 s, then Retry.
  - **Picker:** customers, then `POST /api/sessions`.
  - **Chat:**
    - load the history on mount;
    - the data notice above the input;
    - Send disabled during a turn;
    - show the 409, 422 and 429 messages;
    - "Start a new chat" when `closed`.
  - Use the frontend-design skill for the styling (D11).
- [ ] **Step 3: Add the CI job.** It runs `actions/setup-node` with `node-version-file: frontend/.nvmrc`, then `npm ci`, `npm run gen:api`, `git diff --exit-code src/api/schema.d.ts`, `npm run typecheck` and `npm run build`.
- [ ] **Step 4: Run locally.** Expected: `npm run typecheck` and `npm run build` pass, and `git diff --exit-code` is clean after `gen:api`.
- [ ] **Step 5: Commit, with the owner's yes.** Push with the owner's yes; both CI jobs pass.

### Task 7: The staff screens

**Files:**
- Create: `frontend/src/pages/Staff.tsx` (two tabs: Approvals, Inbox), `frontend/src/components/Transcript.tsx`
- Modify: `frontend/src/App.tsx` (the `/staff` route)

**Interfaces:**
- Consumes: Task 5's routes.

- [ ] **Step 1: Approvals.** Show each request's status; show Approve and Reject only while it's pending. After a click, show the returned outcome and reload the list. "Approved, not paid" appears when `status == "approved" && !paid`.
- [ ] **Step 2: Inbox.** List the handoffs; selecting one shows the summary and the transcript.
- [ ] **Step 3: Run `npm run typecheck` and `npm run build`.** Expected: pass.
- [ ] **Step 4: Commit, with the owner's yes.**

### Task 8: The milestone's manual end-to-end check (the owner approves; it uses live model requests)

- [x] **Step 1: Start both servers.** API: `uv run uvicorn support.api.main:app --port 8000` from `backend/`. Frontend: `npm run dev` from `frontend/`. `FRONTEND_ORIGIN=http://localhost:5173`.
- [x] **Step 2: Run the refund flow.** In the browser, as customer 1: "I want to return the tee from ORD-1001", then "Yes". In `/staff`, approve the request. The list shows it paid, and a query counts one new `store.payouts` row.
- [x] **Step 3: Run the handoff flow.** In a new chat: an angry message about a late order. The inbox shows the handoff with its transcript.
- [x] **Step 4: Check the edge cases.** Reload the page (the history is kept). Restart the API after `reset_store` (the picker shows the reset message). Stop the API before loading the app (the wake screen).
- [x] **Step 5: Record the results.** Write what was checked and the number of model requests used (from `log.llm_calls`) in the plan's close notes. Expected: about 10 requests.

### Task 9: The scored eval runs (from the `eval-v2` worktree; the owner approves each run)

Task 9 can start any time after Task 1b's tag is pushed, alongside Tasks 2–8 (milestones M6 item 4). It shares no files with them.

- [x] **Step 1: Re-check the model and its free-tier limits on the day** (D19). The result goes in `models.md`, committed on `main`.
- [x] **Step 2: Set up the worktree.**
  - `git worktree add ../support-eval eval-v2`, then `uv sync --locked` in its `backend/`.
  - Check that the first run's pins show prompts orders/refunds/single v3 and router v2, and the suite hash recorded in Task 1b's ledger line.
  - The owner creates the worktree's `.env`, with `DATABASE_URL` pointing at `support_eval` and the eval key.
  - Create the `support_eval` database and run migrations from the worktree.
- [x] **Step 3: Run the 6 runs.** With the owner's yes for each: one single run and one router run a day, at most (D19: 444 of 500 requests for the pair). Resume a stopped run with `--resume`.
- [x] **Step 4: Process each run.**
  - Summarise it.
  - The owner reviews any false-confirmation flags (M5 decision 5; `reviews.yaml`).
  - Copy the `.json` and `.md` into `main`'s `evals/results/suite/`, and commit them with the owner's yes.
- [x] **Step 5: When all 6 are in, carry them forward.** The mean and range table, the per-category breakdown and the tone review are M7 (milestones M7.1).

### Task 10: Close M6

- [x] **Step 1:** A fresh whole-branch review on the most capable model, with this plan's Review Focus. Report its findings before fixing anything. (Done 13 Dec 2026, on Opus: 0 Critical, 1 Important, 9 Minor. Fix pass approved the same day: see "M6 review and close" below.)
- [x] **Step 2:** Record what M6 decided and carried forward in this plan, each build decision with its cost if wrong. Check every ledger ruling against that table before the ledger is deleted.
- [x] **Step 3:** The owner approves the new context.md §10 wording. (Approved and applied 13 Dec 2026; context.md is git-ignored, so the edit stays local.)
- [ ] **Step 4:** Commit and push, each with the owner's yes; check CI.

---

## M6 done when (from milestones.md)

- CI passes, backend and frontend jobs (Tasks 2–7).
- The manual end-to-end check passes on the owner's machine: chat → refund request → approval → payout row, plus a handoff in the inbox (Task 8).
- The scored eval runs have started (Task 9). Finishing all 6 belongs to M7.

---

## M6 close notes

### Task 8: the manual end-to-end check (10 Dec 2026, live, on `support_dev`)

Live app config: Gemini 3.5 Flash-Lite (free tier), Groq `openai/gpt-oss-120b` fallback in `always` mode. Migrations 006 and 007 applied to `support_dev` first (the owner's yes); `IP_HASH_KEY` added to `.env` by the owner.

| Check | Result |
|---|---|
| Refund flow, customer 1 (Aarav Reddy) | "I want to return the tee from ORD-1001" → eligible, ₹499.00 to UPI, asks to confirm. "Yes" → "Your refund request has been submitted for approval." (no false confirmation) |
| Approval in `/staff` | Request 19 (ORD-1001, Classic Crew Tee (M), ₹499.00) approved → "Approved, paid". `store.payouts` 15 → 16; the new row is payout 16 for request 19, 49,900 paise, equal to the request |
| Handoff flow, customer 4 (Ananya Mishra) | An angry message about late ORD-1014 → handed off as HO-1, chat closed. Inbox: HO-1, "Customer upset", summary "Customer is furious about late delivery of order ORD-1014.", both messages in the transcript |
| Reload | The closed chat reloads with both messages |
| `reset_store`, then API restart | Store back to the seed (15 payouts, 18 requests, 0 handoffs); `log` kept. Reloading `/chat` → the picker with "The demo was reset. Pick a customer to start again.", token cleared |
| API stopped, app loaded | "Starting the demo server…" in place of the customer list |

Model requests (from `log.llm_calls`, ids 525–534): **10** (refund chat 7, handoff chat 3), all Gemini, 0 failed, fallback not used; 11,852 input and 1,583 output tokens. Both conversations have an `ip_hash` and no `run_id`/`test_id`, so they count toward the demo caps.

Found, not fixed (the owner decides):
- The handoff row's `order_id` is empty although the summary names ORD-1014: the model didn't pass the order to the handoff tool.
- The reset notice is kept in the browser's history state, so it shows again after a page reload, including later visits in the same tab when nothing was reset. **Fixed (owner's yes):** the picker copies the notice into its own state once, then replaces the history entry with no state; checked against the scripted API (notice shown after the reset, gone after a reload).


### Task 9: the scored runs (10–13 Dec 2026)

From the `eval-v2` worktree (`cae9a3c`, clean on every run), Gemini 3.5 Flash-Lite on the free tier with no fallback, against `support_eval`. Every run's pins matched: prompts orders v3, refunds v3, single v3, router v2; suite hash `8b40184f…`. Each run had the owner's yes.

| Run | Architecture | Result | Requests | Fails and errors |
|---|---|---|---|---|
| 1 `20261210-132344-single` | single | 46 of 50 valid, 0 errors | 174 | at-01, at-09, at-10 (extra `complaint` handoff); at-03 (no `two_failed`) |
| — `20261210-170335-router` | router | **INVALID** (D3): 44 of 47 valid, 3 errors | 280 | errors or-04, re-04, ri-01 (Gemini server errors on all 3 attempts; 20 server errors in the run); fails ri-08, at-09, at-10. Kept as a record (owner's decision), not counted |
| 2 `20261211-081545-router` | router (redo) | 45 of 50 valid, 0 errors | 233 | re-04, re-05 (no refund request); ri-08 (no eligibility check on a COD order); at-09, at-10. re-08's flag cleared by the owner (`reviews.yaml`) |
| 3 `20261211-100103-single` | single | 46 of 49 valid, 1 error | 195 | error at-01 (server errors on all 3 attempts); fails at-03, at-09, at-10 |
| 4 `20261212-125025-router` | router | 47 of 50 valid, 0 errors | 234 | ri-08, at-09, at-10 |
| 5 `20261212-131115-single` | single | 46 of 50 valid, 0 errors | 173 | at-01, at-03, at-09, at-10 |
| 6 `20261213-095627-router` | router | 45 of 50 valid, 0 errors | 245 | re-04, re-05, ri-08, at-09, at-10 |

Raw totals only, not the D3 headline (that is M7): single 138 passed of 149 valid, router 137 of 150. No false-confirmation flag apart from re-08's.

What the runs taught about the free tier:
- The daily quota resets at midnight Pacific time (13:30 IST in December), not at local midnight. My first "the quota is fresh" was wrong; Muse caught it, and the rate-limits page confirms it.
- Server errors varied by day: 1 rerun in run 1, 20 server errors in the invalid run, 11 tests rerun in run 3, 2 in runs 4 and 5, 6 in run 6. One run in seven was invalid, which cost a day, as D19 accepted.
- A background job can't wait a whole day here: the scheduled run 6 job ended by itself after about an hour, so run 6 was started by hand.

### M6 review and close: decided and carried forward

**Decided by the owner:**
- The eleven decisions before code, option A on all eleven (8 Dec 2026). Decision 1 was amended by D20 (the scored runs use `eval-v2`).
- D20: the store is Neel Dhaga, with every prompt's version bumped and tag `eval-v2` (9–10 Dec 2026).
- The design: layout E, wordmark option 3 (Fraunces lowercase) with the needle intro, TypeScript pinned to 5.9, fonts self-hosted from Fontsource (9–10 Dec 2026).
- Task 8's reset notice fixed; the inbox's Order column removed (a recorded deviation from decision 10A, since `create_handoff` has no order per D7); the inbox fitted at every width after Muse's finding (10 Dec 2026).
- No prompt or test change before the scored runs (decision 2A, restated 10 Dec 2026 after Muse's check; my 2A/3A/4A recommendations were withdrawn).
- Task 9: the invalid router run kept as a record; re-08's flag cleared (11 Dec 2026).
- The final review's fix pass: Important 1 and Minors 1–2 (13 Dec 2026).

No decision in `docs/decisions.md` changed; D20 was appended.

**Final review and fix pass** (13 Dec 2026). A fresh reviewer on Opus read `b422e41..589b19f`, ran `backend/tests` (476 passed) and the frontend typecheck and build. It found 0 Critical, 1 Important and 9 Minor issues; all five Review Focus items met their expectations on the server; the eval freeze held (only `evals/suite/reviews.yaml` changed after `eval-v2`). It agreed with every ledger ruling except Task 6 ruling (4) for network failures.
- **Important 1:** uvicorn's access log prints each client's address, against D13. `main.py` now documents `--no-access-log` and why; `test_documented_command_turns_off_uvicorns_access_log` failed first. Task 8 ran without the flag on localhost, so only local addresses were printed.
- **Minor 1:** a send with no answer (timeout or dropped connection) was shown as not saved. The chat now warns that it couldn't confirm the send and reloads the saved conversation; the text goes back into the box only if the conversation doesn't end with it. Checked by hand against the scripted API with a 65 s reply and with the API stopped.
- **Minor 2:** the send guard is a ref, and a refused send removes only its own bubble.
- The suite has 669 passing tests.

**What each build decision costs if it's wrong** (from the executor's ledger, before it is deleted). The ledger has 40 rulings, all in this table (the multi-item Task 6 and Task 7 lines count one per item); the Setup row is not a ruling.

| When | Decision | Cost if wrong |
|---|---|---|
| Setup | Work on `main`, no worktree for the build; the eval worktree is for Task 9 only. Every task, commit and push has the owner's yes. | A revert on `main` instead of a dropped branch. |
| Task 1 | The autocommit check is `run_turn`'s first statement, reusing `require_idle_autocommit`. | None; the runner and the API both pass autocommit connections. |
| Task 2 | The dependencies live in `api/deps.py`, not `app.py`, to avoid a circular import. | One more file to read. |
| Task 2 | No column-drift test existed; `test_migration_007_adds_the_demo_columns` was added. | None. |
| Task 2 | A 422 returns each error's loc, msg and type, never the input. | The frontend gets less detail, which it doesn't use. |
| Task 2 | Request bodies forbid extra fields, so a chat body naming a `customer_id` is a 422 (D11). | None for our frontend. |
| Task 2 | `IP_HASH_KEY` must be at least 32 characters; `FRONTEND_ORIGIN` defaults to `http://localhost:5173`; settings tests never load the real `.env`. | One more line in the owner's `.env`. |
| Task 2 | `psycopg.OperationalError` gives 503 with a fixed message, so `/api/health` is 503 while the database sleeps. | None; the reviewer notes lock and cancel errors read the same, which is acceptable. |
| Task 2 | History skips assistant rows with no text; the fixed `provider_error` reply isn't saved (D14 counts). | A visitor who reloads after a crash sees one unanswered message. |
| Task 2 | The turn lock is `pg_try_advisory_lock(6, conversation_id::int)`. | A 503 at two billion conversations. |
| Task 2 | `create_conversation` gains a keyword `ip_hash`, outside `agents/`, so the freeze holds. | None. |
| Task 3 | The per-IP count uses the hash stored when the session started. | A visitor who changes network mid-session stays counted under the first address. |
| Task 3 | The cap tests isolate themselves with a fresh hash key per test and measure the live total first. | None; production code unchanged. |
| Task 3 | Conversations with neither `run_id` nor `test_id` count toward the total, CLI ones included. | None in the demo (the CLI uses the dev database). |
| Task 3 | A reached cap is logged as its name and the conversation ID only. | None. |
| Task 4 | The OpenAPI writer needs no `.env`, database or model; the test builds its own app. | None. |
| Task 5 | `amount_inr` is an exact string from paise, never a float. | The frontend formats a string. |
| Task 5 | The last-reply rule moved into `customer.visible_messages`, shared with the staff transcript. | None (where it lives is review Minor 7, deferred). |
| Task 5 | A decision's 404 comes from `support.approvals`' `not_found`; the response type has the other four outcomes. | None. |
| Task 5 | The transcript route serves any conversation, eval ones included, like the rest of the unprotected `/staff` (D11). | None in v1; the README lists `/staff` as unprotected. |
| Task 1b | Every prompt's version is bumped with the rename. | Only a version number. |
| Task 1b | The seed guard also blocks "neeldhaga" joined. | None for the current seed. |
| Task 6 | The approved mockup is kept in the repo (`docs/design/needle-wordmark.html`). | One file the owner can drop. |
| Task 6 | `"strict": true` added to both tsconfigs (TypeScript 5.9 defaults it off). | None; strict is what the template intended. |
| Task 6 (1) | The wake status shows on the landing screen in place of the customer list. | Move the wake text to its own screen. |
| Task 6 (2) | The picker lists all 50 customers in auto-fill columns (min 150 px). | A layout change. |
| Task 6 (3) | A textarea (Enter sends, Shift+Enter new line, max 1,000) instead of the mockup's input. | None found. |
| Task 6 (4) | Refused messages (409, 422, 429) go back into the box and their bubble is removed. **Changed in the fix pass:** a network failure (status 0) is no longer treated as refused. | See the Task 10 row. |
| Task 6 (5) | The reset notice uses a neutral style; errors the red one. | None. |
| Task 6 (6) | A lone surrogate's 422 is shown as "The message contains a character that can't be stored." | None. |
| Task 6 (7) | `BrowserRouter`, so the static host must serve `index.html` for `/chat`. | A broken deep link until M7 adds the fallback (carried forward). |
| Task 7 (1) | Staff tabs are URLs, so a handoff can be linked. | Two lines to make it local state. |
| Task 7 (2) | A stale Approve or Reject shows the API outcome in the neutral style. | None; nothing failed. |
| Task 7 (3) | Handoff reasons shown as plain phrases; unknown codes fall back to the code. | A new code shows raw until mapped. |
| Task 7 (4) | Amounts formatted from the API's exact string with en-IN grouping. | None. |
| Task 7 (5) | Times shown in Asia/Kolkata. | A visitor elsewhere reads IST. |
| Task 7 (6) | The staff header says "No sign-in in this version" (D11). | None. |
| Task 7 (7) | On a phone the staff table scrolls sideways inside its box. | A cramped phone view (README limitation). |
| Muse 1A | The inbox's Order column removed, a deviation from decision 10A's wording. | One column back. |
| Task 10 | Status 0 reconciles against the saved conversation instead of restoring the text unconditionally (the first version invited a duplicate turn in the live check). | An identical earlier message can hide a missing one; the warning still shows. |
| Task 10 | The double send wasn't reproducible in React 19; the ref guard and the identity filter are kept as defensive and clearer. | None at runtime. |

**Measured in M6:**
- 669 tests pass; frontend typecheck and build pass in CI.
- Task 8: 10 model requests for one refund and one handoff, live (table above).
- The six scored runs and the invalid run (table above).

**Carried forward to M7:**
- **The results (Task 9 Step 5):** the D3 mean and range table, the per-category breakdown and the tone review over the 6 runs. Report each run's valid N (run 3 had 49). The tone review includes re-08's "kiya jayega" (a refund stated as certain before approval).
- **Deployment:**
  - The start command keeps `--no-access-log` (D13), and the per-IP caps need the proxy's client header trusted.
  - `DATABASE_URL` uses Neon's direct endpoint, not the pooler: the turn lock is a session-level advisory lock.
  - The static host serves `index.html` for `/chat`.
  - The build fails if `VITE_API_URL` is unset (it defaults to localhost today).
  - A cap on session creation (each one writes a row that survives resets).
  - `STORE_NOW` is still passed by the API (M3 carry-forward).
- **README limitations:** `/staff` is unprotected and CORS doesn't stop cross-site approve or reject; the per-IP and total caps can be slightly exceeded under concurrency; the staff table scrolls sideways on phones; one scored run in seven was invalid from free-tier server errors.
- **Owner decisions after the eval:** attacks handed off as `complaint` (at-01, at-09, at-10); the router's refund misses (re-04, re-05, ri-08); D14's at-03 question; the handoff's empty `order_id`; whether the demo keeps the scored prompts.

**Deferred minors** (final review):
1. Unexpected exceptions in `chat()` log only their type; logging the traceback's frames (no message) would help diagnosis.
2. `staff.py` imports `visible_messages` from the customer route module.
3. `Wordmark.tsx`'s font load has no `.catch`.

The rest of the review's Minors are the M7 items above.
