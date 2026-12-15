# M10 Task group 2: the caps' check and insert become atomic (D25) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Simultaneous requests can never push a demo cap past its limit. The lock is held only from a cap's check until the row it counts is saved, never while the model answers.

**Architecture:**
- **Sessions:** the check moves inside `start_session`'s existing transaction, behind a transaction-scoped Postgres advisory lock. Commit releases it.
- **Messages:** the chat route takes a session-level advisory lock before the check, and `run_turn` calls back the moment the customer's message row is saved. The route releases the lock in that callback, and again in `finally` if the turn never got that far.
- **One global key per kind:** the totals are global, so a per-address key couldn't protect them.

**Tech Stack:**
- Postgres advisory locks: `pg_advisory_xact_lock` for sessions; `pg_advisory_lock` and `pg_advisory_unlock` for messages.
- psycopg 3, and the project's existing race-test helpers in `tests/concurrency.py`.
- No new package, table or API response.

**Spec:** D25, drafted below and appended to `docs/decisions.md` in Task 0. The owner's scope, given on 15 Dec 2026, is atomicity only, then close the system-design phase.

## Which caps can be exceeded today (read from the code at 1bd2afe)

| Cap | Check | Row it counts | Race today? |
|---|---|---|---|
| Messages per session (20) | `check_caps` in `chat` | user row, saved by `run_turn` (`turn.py:72`) | **No.** Both happen under the conversation's turn lock (`pg_try_advisory_lock(6, conversation)`); a second message in flight gets 409. |
| Messages per IP (40) | same | same | **Yes.** Different sessions hold different turn locks. N sessions from one address that send together can all pass at 39 and save N rows. |
| Messages total (120) | same | same | **Yes**, the same way across all visitors. |
| Sessions per IP (20) | `check_session_caps` in `new_session` | `log.conversations` row in `start_session` | **Yes.** The check is a separate statement before `start_session`'s transaction. |
| Sessions total (300) | same | same | **Yes**, the same way. |

## D25 (draft for `docs/decisions.md`)

> ## D25. The caps' check and insert run under one lock (decided 15 Dec 2026, M10 task group 2)
>
> - **Why:** each cap was a count followed by a separate insert, so simultaneous requests could all pass the count. That's possible for the per-IP and total caps on messages and sessions. The per-session message cap was already safe under the conversation's turn lock.
> - **Decision:**
>   - **Sessions:** the check runs inside `start_session`'s transaction after `pg_advisory_xact_lock(7, 1)`, and the commit releases the lock.
>   - **Messages:** the chat route takes `pg_advisory_lock(7, 0)` before the check. `run_turn` calls back as soon as the customer's message is saved, and the route releases the lock there, or in `finally` if the turn never saved it.
>   - **No timeout:** the lock waits without one. It is held for a few statements, and a request that dies closes its connection, which releases the lock.
> - **Options considered:**
>   - holding the lock for the whole turn (rejected: every visitor would wait behind every model call);
>   - a counter table with row locks (rejected: a new table for a demo);
>   - a serializable transaction (rejected: `run_turn` needs an autocommit connection);
>   - a lock timeout with a 503 (rejected: a new API response and regenerated client types, outside the atomicity scope);
>   - keeping the documented race (rejected by the owner).

## Pre-implementation checks (asked by the owner, 15 Dec 2026; both pass)

**1. Lock ordering: no deadlock is possible.**
- **Who takes the turn lock:** the chat route, not `run_turn`, and before the cap lock. Every message takes turn lock (6, conversation), then cap lock (7, 0).
- **Every lock in the code** (grep of `backend/src` and `evals/`):
  - the turn lock, in `customer.py` only;
  - the new cap locks;
  - `FOR UPDATE` on `store.orders` in `tools/facts.py`.
- **The turn lock never waits.** It's `pg_try_advisory_lock`, and a busy conversation gets 409. A request waiting for the cap lock therefore can't be part of a wait cycle through it.
- **While holding (7, 0), a request only touches its own conversation's rows:**
  - it reads `conversation_info` and the turn count;
  - it inserts the `not_run` tool rows and the customer's row into `log.messages`.

  The tools' `FOR UPDATE` on orders runs during the model phase, after `on_saved` has released the cap lock.
- **Session creation** takes only (7, 1), inside its own transaction. No path holds both (7, 0) and (7, 1), and staff routes take neither.
- **Even so,** advisory locks take part in Postgres's deadlock detection, so a cycle would raise an error rather than hang.

**2. Lock release: exactly once, on the request's own connection.**
- **There is no second release.** The plan doesn't release twice: `release()` unlocks and sets `held = False`, and `finally` unlocks only if `held` is still true.
- **Even if it did,** `pg_advisory_unlock` on a lock this session doesn't hold returns false with a WARNING and changes nothing. The real hazard is the opposite: session-level advisory locks stack, so taking (7, 0) twice would need two unlocks. The route takes it exactly once.
- **Same connection:** the lock is taken on the route's per-request `conn`. That same object is passed to `run_turn`, and the `release` closure uses that `conn`, so the lock and its release run on one Postgres session. Releasing from another connection would fail, because a session-level advisory lock belongs to the session that took it.
- **Why messages need a session-level lock:** the connection is autocommit, so an `xact` lock would end with the `SELECT` that took it and protect nothing. Sessions can use the `xact` form only because `start_session` runs in an explicit transaction.
- **Pinned by Review Focus 6** and `test_no_cap_lock_is_left_held`.

## Global Constraints

- **Lock keys:** `CAP_LOCK = 7`. `TURN_LOCK` is 6, so the two never collide. Second key `0` is messages, `1` is sessions.
- **Lock order:** always the turn lock (try, non-blocking), then the cap lock. Session creation takes only the cap lock, so no deadlock is possible.
- **No API change:** no new status code, response, table, setting or package. The OpenAPI contract and `frontend/src/api/schema.d.ts` stay byte-identical, which CI checks.
- **Evals unchanged:** `run_turn`'s new `on_saved` parameter is keyword-only and defaults to `None`. The evals and the CLI don't pass it, so their behaviour is unchanged, and no prompt changes, so no new scored runs are needed.
- **Logging and approvals:** never log an address, token or message text. Every commit, push and merge needs the owner's own yes. Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. A turn that fails before saving the customer's message (an unknown conversation, a blank text, an exception in `run_turn`) still releases the cap lock. No request leaves `CAP_LOCK` held (checked in `pg_locks`).
2. The lock is released before the model call. A visitor's turn waiting on the model never blocks another visitor's message.
3. A 429 releases the lock.
4. The per-session cap and the turn lock's 409 behave exactly as before.
5. A session creation that hits a cap rolls back cleanly: no conversation row, no session row.
6. The message cap lock is taken once and released once, on the request's own connection; it is session-level (an `xact` lock would end with its own autocommit statement).

---

### Task 0: Docs: D25 and this plan

- [ ] **Step 1:** Append D25 (text above) to `docs/decisions.md` before "## Open items". Expected: `git diff --stat` shows insertions only.
- [ ] **Step 2: Commit** (owner's yes): `docs(m10): D25 and the cap-atomicity plan (M10 task group 2, Task 0)`.

### Task 1: Session caps: the check inside the transaction

**Files:**
- Modify: `backend/src/support/api/quota.py` (add `CAP_LOCK`, `CapReached`), `backend/src/support/api/sessions.py`, `backend/src/support/api/customer.py` (`new_session`)
- Test: `backend/tests/api/test_quota.py`

**Interfaces:**
- Produces:
  - `CAP_LOCK = 7`, `MESSAGE_CAPS = 0` and `SESSION_CAPS = 1` in `quota.py`;
  - `class CapReached(Exception)`, with `.cap: Literal["ip", "total"]`;
  - `start_session(conn, customer_id, *, architecture, ip_hash, now, caps: Caps) -> str`, which raises `CapReached` or `LookupError`.
- Consumes: `check_session_caps` (unchanged).

- [ ] **Step 1: Write the failing tests** (`@pytest.mark.db`).
  - **The race fixture.** `check_session_caps` is wrapped so that, after the real check, it waits at a `threading.Barrier(2, timeout=1.0)`; a broken barrier is ignored.
    - The wrapper is set on every module that imports the name (`support.api.customer`, `support.api.sessions`), using `monkeypatch.setattr(..., raising=False)`.
    - Old code: both threads pass the check before either inserts. New code: the second thread blocks on the lock and never reaches the barrier.
    - Two threads use `concurrency.run_in_thread` to POST `/api/sessions` through one `TestClient`.
  - `test_simultaneous_sessions_cannot_pass_the_per_ip_cap`: `Caps(sessions_per_ip=1, sessions_total=WIDE)` with a fresh `ip_key`. Expect statuses `{200, 429}`, and exactly 1 `log.conversations` row for that `ip_hash`.
  - `test_simultaneous_sessions_cannot_pass_the_total_cap`: `Caps(sessions_per_ip=WIDE, sessions_total=_live_sessions(db) + 1)`. Expect `{200, 429}`, and exactly 1 more demo conversation than before.
  - `test_session_refused_by_a_cap_leaves_no_rows`: with the cap already reached, a POST gives 429, and no conversation or session row is added.
- [ ] **Step 2: Run them to see them fail.** `uv run pytest tests/api/test_quota.py -q -k simultaneous`. Expected on today's code: both race tests FAIL with statuses `{200, 200}` and 2 rows. If they pass on today's code, the test harness is running the two requests one after the other, not proving anything. In that case, switch to one `TestClient` per thread and rerun until today's code fails.
- [ ] **Step 3: Implement.**
  - Inside `start_session`'s `conn.transaction()`, first run `SELECT pg_advisory_xact_lock(%s, %s)` with `(CAP_LOCK, SESSION_CAPS)`. Then run `check_session_caps`; if it returns a cap, raise `CapReached(cap)`, which rolls back. Then do the existing insert.
  - `new_session` drops its own pre-check. It catches `CapReached`, logs `"session cap reached: %s"` with the cap's name only (as today), and raises 429.
- [ ] **Step 4: Run.** `uv run pytest tests/api/test_quota.py -q`. Expected: all pass, the existing session-cap tests included.
- [ ] **Step 5: Commit** (owner's yes): `fix(api): session caps check and insert under one lock (M10 task group 2, Task 1)`.

### Task 2: Message caps: lock from the check until the message is saved

**Files:**
- Modify: `backend/src/support/agents/turn.py` (`on_saved`), `backend/src/support/api/quota.py`, `backend/src/support/api/customer.py` (`chat`)
- Test: `backend/tests/api/test_quota.py`, `backend/tests/agents/` (wherever `run_turn`'s tests live)

**Interfaces:**
- Produces:
  - `run_turn(..., on_saved: Callable[[], None] | None = None)`: called once, immediately after the customer's message row is appended, before history is loaded or any model runs;
  - `lock_message_caps(conn) -> None` and `unlock_message_caps(conn) -> None` in `quota.py`.
- Consumes: Task 1's `CAP_LOCK`, `MESSAGE_CAPS`.

- [ ] **Step 1: Write the failing tests.**
  - `run_turn` unit test: `on_saved` is called exactly once. When it's called, the user row is already in `log.messages`, and the model has not been called yet (the fake model's `calls` is empty).
  - **The race fixture** for messages: the same barrier wrapper, set on `check_caps` in `support.api.customer`. Two sessions are created one after the other, with the same `ip_key` and wide session caps. Then two simultaneous `POST /api/chat` requests are sent, one per session.
  - `test_simultaneous_messages_cannot_pass_the_per_ip_cap`: `Caps(per_ip=1, ...)`. Expect `{200, 429}`, and exactly 1 user row for that `ip_hash`.
  - `test_simultaneous_messages_cannot_pass_the_total_cap`: `Caps(total=<live count> + 1, ...)`. Expect `{200, 429}`, and exactly 1 new demo user row.
  - `test_cap_lock_is_released_before_the_model_answers`: session A's first model call waits on a `threading.Event`. While A waits, session B's chat returns 200 within 5 s. Then the test sets the Event, and A returns 200.
  - `test_no_cap_lock_is_left_held`, parametrized over three cases:
    - a turn that raises inside `run_turn` before saving (`support.api.customer.run_turn` patched to raise);
    - a 429;
    - a normal turn.

    After each request, `SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = 7` returns 0.
- [ ] **Step 2: Run them to see them fail.** Expected:
  - the race tests FAIL with statuses `{200, 200}` and 2 rows;
  - the `on_saved` test fails with a TypeError (unexpected keyword);
  - the lock tests fail on the missing `lock_message_caps` import.
- [ ] **Step 3: Implement.**
  - In `chat`, after the turn lock: `lock_message_caps(conn)` and `held = True`. The callback `release()` calls `unlock_message_caps(conn)` once and sets `held = False`.
  - The cap check runs; a 429 is raised from inside the `try`.
  - `run_turn(..., on_saved=release)`.
  - `finally`: if `held`, release, then unlock the turn lock as today.
  - `run_turn` calls `on_saved()` right after `append_message` of the human row.
- [ ] **Step 4: Run the whole suite, lint and types.** `uv run pytest -q > <workspace>/t2-suite.txt; tail -3`, then ruff, ruff format `--check` and pyright. Expected: everything passes (816 + new), and everything is clean. `git diff main -- frontend/src/api/schema.d.ts` is empty.
- [ ] **Step 5: Commit** (owner's yes): `fix(api): message caps check and save under one lock, released before the model call (M10 task group 2, Task 2)`.

### Task 3: Final review on Opus

- [ ] The review package for `main..HEAD`; one reviewer on Opus with this plan's Review Focus; one fix pass for Critical and Important findings (RED, then GREEN, then the full suite). Minor findings go to the ledger.

### Task 4: README

The exact wording, for the owner to approve before this task starts:

- **Replace** README line 200, "Under simultaneous requests the caps can be slightly exceeded: the count and the insert aren't one atomic step.", with:
  > - Simultaneous requests can't push a cap past its limit: each cap's check and the row it counts are written under one database lock (D25), and tests send two requests at once against each per-IP and total cap. The lock is held only until the message or session is saved, not while the model answers.
- **Add to the tested-guarantees list** (README ~line 244, after the refund line):
  > - two simultaneous messages or new sessions can't pass a per-IP or total cap;
- **Add a D25 row** after D24 in the decisions table:
  > | [D25](docs/decisions.md#d25-the-caps-check-and-insert-run-under-one-lock-decided-15-dec-2026-m10-task-group-2) Cap atomicity | Each cap's check and insert run under one Postgres advisory lock, held until the row is saved | Holding it for the whole turn; a counter table; a serializable transaction; a lock timeout with a new 503 |

- [ ] **Step 1:** Edit exactly that. **Step 2:** Commit (owner's yes).

### Task 5: Ship and close

- [ ] **Step 1:** Push the branch, then check CI. Fast-forward main, push main, then check CI and the deploy. Each needs its own yes. Poll GitHub about once a minute.
- [ ] **Step 2:** Live checks: health returns 200, and one normal session from the owner's laptop reaches the chat. No load test against the live demo: the concurrency tests are the proof.
- [ ] **Step 3:** Draft context.md §10 closing the system-design phase, for the owner's approval.

## Out of scope

- Any other rate limiting: new caps, per-route limits, Redis, token buckets.
- M9 part B.
- The 4 deferred D24 minors.
- Cap numbers.
- The eval runner's quota.
- A lock timeout.

## Time-box

Tasks 0–3 are about one working day; Tasks 4–5 are one sitting with the owner.
