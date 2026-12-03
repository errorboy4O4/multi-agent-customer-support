# M3: Tools Against the Database and Money Safety — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Status (30 Nov 2026):** the owner approved the recommended option (A) on all five decisions and the smaller choices. Execution is the M1/M2 way: native implementation in this session, one task at a time with the owner's go-ahead, then a fresh reviewer on the whole branch. The owner also approved option (i) for two later additions (30 Nov 2026): the log schema's clock, and an approved request with no payout. Two result changes came later: `paid_on` (30 Nov 2026, Task 5) and `available_sizes` (1 Dec 2026, Task 4a).

**Goal:** The six D7 tools as real functions against the seeded Postgres store, with the customer always taken from the session, and every call logged to `log.tool_calls` with its D14 error class. Also the approval and payout server functions, and the concurrency tests that prove a retry, a double click or a race can't create a second refund request, a second payout, or both a refund and an exchange of one item.

**Architecture:**
- **Tool functions:** `support.tools.impl` holds one plain function per tool. Each takes a `ToolContext` (connection, customer from the session, conversation, turn, store clock) plus the tool's validated arguments, and returns a JSON-ready dict.
- **Dispatcher:** `support.tools.dispatch.run_tool` is the one entry point the M4 graph and the tests call. It validates the raw arguments against the unchanged `TOOL_SPECS`, checks the caller's allowed-tools list, and runs the tool in its own transaction. After that transaction has ended, it writes and commits one `log.tool_calls` row for every call, including failures.
- **Facts from the database:** `support.tools.facts` builds the policy's `OrderFacts` from database rows. The policy module stays the only place that decides eligibility and amounts (D2a, D3 tightening 1).
- **Approval:** `support.approvals` holds `approve_refund` and `reject_refund`, plain server functions that no LLM can reach (D6). Approval and payout happen in one transaction, guarded by a conditional update.
- **No LangChain or LangGraph** in any of this code (D6 tightening 4). The M4 graph calls `run_tool` with the model's tool-call arguments. The `StructuredTool` objects in `schemas.py` stay schema-only, for `bind_tools`.

**Tech Stack:** Python 3.12, uv, psycopg 3 (sync), Postgres 18, pytest with threads and two connections for the concurrency tests, ruff, pyright.

**Spec:** `docs/milestones.md` (M3), `docs/decisions.md` (D3 tightening 1, D6, D7 with its tightenings and additions, D10, D11 tightening 1 and addition 1, D12 test layers, D14, D15), `docs/spec.md` §2 items 2–5, and the M2 plan's "M2 review and close" carry-forwards (`docs/superpowers/plans/2026-11-27-m2-database-seed-policy.md`).

---

## Decisions before code (the owner decides; Claude recommends)

**The owner chose option A on all five (30 Nov 2026).** The other options stay here as the record of what was considered.

**1. One store clock (M2 review I4).** (Tasks 1–5)
The problem: the seed is anchored at `STORE_NOW = 2026-12-01 12:00 IST`, but runtime columns default to the database's real `now()`. A refund requested in a test today would be dated before its order's seeded delivery. A tool reading the real clock would also see ORD-1001, 1004 and 1010 turn `window_expired` from 7 Dec.
- **A. The clock is a parameter: `ToolContext.now`, and `now` on every approval function. Every write sets `created_at`, `decided_at` and the payout time explicitly from it, never from the column default.** Recommended. It's the same rule as M2 decision 5 ("the policy never reads the clock"), carried one layer up. Tests and evals pass `STORE_NOW`, so every run sees the same verdicts (D3: same seed DB). Until M7 decides the demo's "now", M6's API passes `STORE_NOW` too. A test checks that no row a tool writes has a timestamp other than `ctx.now`. Cost: one more field on the context, and a discipline the test enforces.
- B. A clock stored in the database (a one-row `store.clock` table, or a session setting the tools read). One source of truth, but hidden global state: a forgotten reset leaves the wrong time, and the policy still needs the value passed in.
- C. Re-anchor the seed to the real time at each reset. Then two resets on different days give different data, which breaks M2's identical-hash test and D3's "same seed DB". Not recommended.

**2. Refund vs exchange of the same item (M2 review I3).** (Tasks 3–4)
The problem: the database stops two refund claims on one item, and two exchanges of one item, but not one of each. Both tools check the policy, then insert. Two calls at once can both see a clean item, so the customer is sent the new size and also refunded for the same unit.
- **A. Lock the order's row: `request_refund` and `request_exchange` both start with `SELECT ... FROM store.orders WHERE id = %s AND customer_id = %s FOR UPDATE`, then build the facts and run the policy.** Recommended. One lock per order, so there's no deadlock order to get right, and the policy then reads a view nobody else can change until commit. It also serialises two refund requests on one order, which the database already makes safe. Interview line: "every write that touches an order's items first locks that order; the policy then reads a stable view." Cost: the rule lives in code, not in the database. Both writers call one helper (`lock_order`), and a race test proves the second call waits.
- B. Lock only the item rows (`SELECT ... FROM store.order_items WHERE id = ANY(%s) ORDER BY id FOR UPDATE`). Finer-grained, but the sorted order must be right everywhere or two calls can deadlock, and an RTO whole-order refund locks every item anyway. More to explain for no gain at this traffic.
- C. A as well as triggers that refuse an exchange of an item with an active refund claim, and the reverse. More enforced by the database, but such a trigger reads another table, so it still races without the lock. It's a fourth and fifth trigger function for a rule the lock already guarantees. Not recommended for v1.

**3. The approval guard (M2 review carry-forward 3; Muse's addition, refined and accepted 29 Nov 2026).** (Task 5)
The problem: nothing in the database stops approved → pending, or an amount edit before the payout. D10(c) needs "pending → approved happens once, and the payout happens once."
- **A. One conditional update and the payout in the same transaction: `UPDATE store.refund_requests SET status = 'approved', decided_at = %(now)s WHERE id = %(id)s AND status = 'pending' RETURNING amount_paise, refund_method`. One row back: insert the payout, copying that amount and method, then commit. No row back: read the request and its payout, write nothing, and return the current state (the table below).** Recommended. Postgres re-checks `WHERE status = 'pending'` after a concurrent approval commits, so a double click gets zero rows, not a second payout. The unique payout constraint stays as the backstop. Approval takes no amount: the payout copies the request's, which the policy computed. So the app never creates an approved request without its payout. The seed has one; see below.
- B. `SELECT ... FOR UPDATE`, check the status in Python, then update. Also correct, but two statements where one does the job, and it's the read-then-write shape the project rejects elsewhere.
- C. A plus a database trigger that allows only pending → approved and pending → rejected. The strongest database story, but you approved the code-side guard on 29 Nov, and A already makes the transition atomic. A Phase 2 candidate if wanted.
- **What each call returns** (made explicit after Muse's point, verified 30 Nov 2026). A second Approve is idempotent: it returns the existing approved state and the same payout, writes nothing, and isn't an error. Each result says what state the request is in, so the M6 screen can show a conflict, such as Reject on a request that's already approved.

  | Request's state before the call | `approve_refund` | `reject_refund` |
  |---|---|---|
  | pending | `approved`, new `payout_id` | `rejected`, no payout |
  | approved and paid | `already_approved`, the existing `payout_id` | `already_approved`, the existing `payout_id` |
  | rejected | `already_rejected`, no payout | `already_rejected`, no payout |
  | no such request | `not_found`, no payout | `not_found`, no payout |

  The read after a zero-row update must see what the other call just committed. Postgres's default isolation level, READ COMMITTED, does this because each statement gets a new snapshot. `test_concurrent_approvals_one_payout` checks it.
- **An approved request with no payout (the owner chose (i), 30 Nov 2026).** Muse's "return the existing payout" doesn't cover this case. The M2 seed has exactly one: request 3 on ORD-1019, from the owner-reviewed scenario "an approved request and no payout yet". The app can't create this state.
  - **(i) Both functions return `already_approved` with `payout_id` None and write nothing.** Recommended. There's still only one way to create a payout: the pending → approved update. The seeded row stays as it is and still tests the item lock. Cost: nothing in v1 can pay that request, so the M6 screen must show it as "approved, not paid".
  - (ii) A second Approve pays it. That fixes the row, but it's a second way to create a payout, with its own races to test.
  - (iii) Remove the row from the seed. That changes a scenario the owner reviewed, and loses the test that an approved, unpaid request still locks its item.
- Sub-point under A: `reject_refund` uses the same conditional update (`... SET status = 'rejected' ... WHERE status = 'pending'`). A paid request can't be rejected: its status is no longer pending, so the update finds no row and never reaches the `ON UPDATE RESTRICT` key.

**4. Does an exchange use up stock?** (Task 4)
The problem: D2a allows an exchange "if the new size is in stock", but nothing records that the unit is now taken. Two customers can both exchange into the last unit, and the stock shown afterwards is wrong. (The M2 reviewer set this aside as unspecified.)
- **A. Yes. In the same transaction as the exchange row: `UPDATE store.product_variants SET stock = stock - 1 WHERE id = %s AND stock > 0`. No row updated means `out_of_stock`, and nothing is written.** Recommended. A conditional update can't race, and the existing `CHECK (stock >= 0)` is the backstop. The order item keeps its original `variant_id`: it records what was bought, and the exchange row records the swap.
- B. No. The exchange is only a request that a human ships later, so stock isn't touched. Simpler, but "in stock" is then checked against a number that two exchanges can both use.

**5. Item IDs that aren't in the order.** (Task 3)
The problem: the policy returns the verdict `not_in_order` for such an item. D14 counts only `not_found` and `invalid_argument` towards two_failed, and a policy refusal never counts. Whichever one an unknown item ID becomes changes when a conversation is handed off.
- **A. Any requested item ID that isn't in the order makes the whole call `not_found`, the same generic result as an unknown order.** Recommended. An unknown item ID is a failed lookup, not a policy answer. It's also how an attacker probes another customer's item IDs on their own order, and D14 already hands repeated probing off as two_failed. Cost: a customer who mistypes an item ID twice is handed off, the same as for a mistyped order ID today.
- B. Keep it as the policy verdict `not_in_order`, returned like any other refusal. It never counts towards two_failed, so an attacker can probe item IDs without limit.

**Smaller choices this plan makes. Say if you disagree with any of them:**
- **Schemas stay as measured.** `TOOL_SPECS` and `TOOL_DESCRIPTIONS` don't change: M1 measured them (D9). The implementations live in new modules, not in `schemas.py`. M1's docstring says M3 "replaces the bodies"; the stub stays only so `as_langchain_tools()` still gives `bind_tools` its schemas. One import moves (found 30 Nov 2026): `schemas.py` imports `langchain_core` at the top, so importing `dispatch`, which needs `TOOL_SPECS`, would load LangChain and break the no-LangChain rule. The `StructuredTool` import moves inside `as_langchain_tools()`, with a `TYPE_CHECKING` import for its return type. What the model receives doesn't change.
- **Result shapes follow M1's canned results.** Money is shown as `amount_inr`, a rupee string with two decimals (`"807.34"`), because the coupon split can produce paise. Refund requests are `"RR-<id>"` and handoffs `"HO-<id>"`. Dates are IST dates (`"2026-11-28"`). A pending request is `"pending_approval"`, as in M1.
- **No contact details in any tool result.** No name, phone, email or address, not even the customer's own. No tool needs them, and the D3 leak check then can't be triggered by a tool result.
- **Policy refusals are results, not errors.** An ineligible refund or exchange returns the per-item verdicts with `error_class` NULL in the log, so it never counts towards two_failed (D14).
- **Argument checks before the policy.** Empty or repeated `item_ids`, or a blank `reason` or `summary`, return `invalid_argument` from the tool. The policy's `ValueError` then only ever means a bug, and it propagates (M2 carry-forward 4).
- **Idempotent retry (D10 rule a).** `request_refund` for exactly the same item set as a request of this customer that wasn't rejected returns that request with `"created": false` and writes nothing. A partly overlapping set gets the policy's `already_requested` verdict. `request_exchange` for an item already exchanged to the same size returns that exchange with `"created": false`. A different size gets `already_exchanged`.
- **The allowed-tools list is a `run_tool` argument now.** A tool outside it returns `not_allowed` and is logged (D14: it never counts). M4 decides each agent's list (D7). An unknown tool name is `invalid_argument`, as in M1.
- **One transaction per tool call; the log row is committed outside it** (made explicit after Muse's point, verified 30 Nov 2026).
  - The tool's transaction ends first, by commit or rollback. Only then does `run_tool` write the log row, in a second transaction that commits by itself, so a rolled-back tool can't take its log row with it. An unexpected exception is logged with `error_class` NULL and `{"exception": "<type name>"}` as the result, then re-raised. If the log write itself fails, that error propagates, as with the wrapper's `on_record` (M2).
  - It's the same connection, used twice in a row. A second connection isn't needed, and would double the connections each call uses.
  - **This only works on an autocommit connection with no transaction open.** With autocommit off, any earlier statement (even a `SELECT`) opens a transaction. Inside an open transaction, psycopg's `conn.transaction()` is only a savepoint, so the log row isn't committed, and it's lost if the outer transaction rolls back. Measured on `support_test`, after an earlier `SELECT`: another connection saw the row with `autocommit=True`, and didn't with `autocommit=False`. It's the same cause as M2's deferred migrate-CLI finding. So `run_tool`, `approve_refund` and `reject_refund` call `require_idle_autocommit(conn)` first. It raises `RuntimeError` before anything runs.
  - Known gap, accepted for v1: if the process dies between the two commits, a completed action has no log row. The action's own row still exists, and retrying a refund or exchange request returns it. `create_handoff` isn't idempotent, so retrying it could open a second handoff.
- **Which clock the `log` schema uses (the owner chose (i), 30 Nov 2026).** Decision 1 covers what the tools and approval functions write. The draft also passed `now` to `create_conversation`, but left `log.tool_calls` and `log.llm_calls` on the database's real time. A conversation would then be dated `STORE_NOW`, and its own tool calls the real date.
  - **(i) The `store` schema uses the store clock, and the `log` schema always uses real time (its column defaults).** Recommended. Logs record when something really ran. `create_conversation` then takes no `now`. The tasks below are written this way.
  - (ii) The store clock everywhere. Every log row in a test or eval run would then carry the same timestamp, which tells you nothing, and `insert_llm_call` would need changing.
- **Garbled arguments are stored, not dropped.** Arguments that aren't a JSON object are stored as a JSON string in `log.tool_calls.args`, which is NOT NULL (M2 carry-forward 5). The same goes for an object holding something Postgres can't store (a NUL character, a lone surrogate or NaN): the call is `invalid_argument`, and its arguments are logged in `ascii()` form. A garbled tool name that Postgres can't store is logged the same way. Without this, the log write itself would fail.
- **Sessions and conversations, minimally.** M3 adds `create_session` and `customer_for_session` (D11 tightening 1: a random opaque token, the customer looked up from it), and `create_conversation` (one `log.conversations` row, which `log.tool_calls` needs). M4 adds messages and loading; M6 adds the HTTP endpoints.
- **`create_handoff` has no `order_id`.** D7's schema has none, so `store.handoffs.order_id` stays NULL from the tool. The conversation link is `ctx.conversation_id`.

---

## Global Constraints

- The customer comes only from the session. No tool or approval function takes a `customer_id` from an LLM argument or a request body (D3, D7, D11).
- `TOOL_SPECS` and `TOOL_DESCRIPTIONS` are unchanged; M1 measured them (D9). A change needs a recorded decision and a re-measure.
- Eligibility and amounts come only from `support.policy` (D2a "Policy check", D3 tightening 1). No tool computes an amount itself.
- Every refund needs human approval, of any amount, store credit included (D2a, rule A). Only `approve_refund` writes a payout.
- Another customer's order and an order that doesn't exist return the identical `{"error": "not_found"}`, and nothing else about it (D7 tightening 1).
- Handoff reason codes are exactly the seven in `HandoffReason` (D7, D14).
- `support.tools.impl`, `support.tools.dispatch`, `support.tools.facts` and `support.approvals` import nothing from LangChain, LangGraph or `support.llm` (D6 tightening 4). `support.policy` stays pure (M2).
- Every timestamp written to the `store` schema by a tool, an approval function or `create_session` comes from its `now` (decision 1). `log` rows use real time.
- Every SQL value is a bound parameter; no string formatting of input into SQL.
- Every tool call's and approval's transaction runs at READ COMMITTED, set as its first statement, whatever the connection's default (added after the final review, 2 Dec 2026).
- Money is integer paise in code and in the database; rupees appear only in result strings (M2 decision 2).
- Tests touch only a database whose name ends in `_test`. CI calls no LLM and needs no secrets (D12).

## Review Focus

1. **Item IDs that look right but aren't exact** (lowercase, spaces, another order's item). Expected: matched exactly, so `itm-1001-1` or `" ITM-1001-1"` is `not_found`, never silently normalised to a real item. Tested in `test_item_ids_are_matched_exactly` (Task 3).
2. **A hostile `order_id`** (a quote, `'; DROP TABLE`, a 10,000-character string). Expected: the plain generic `not_found`, with the store unchanged. Tested in `test_hostile_order_id_is_plain_not_found` (Task 2).
3. **A failed exchange halfway through.** Expected: if the exchange row can't be written after the stock was decremented, the transaction rolls back and the stock is back where it was. Tested in `test_failed_exchange_leaves_stock_unchanged` (Task 4).
4. **Approving a request that doesn't exist, or deciding one twice.** Expected: a `not_found` outcome or the current state, never a payout or an exception. Tested in `test_approve_unknown_request` and `test_second_decision_returns_current_state` (Task 5).
5. **A session token that a reset has cleared.** Expected: `SessionError`, never another customer's context. Tested in `test_token_cleared_by_reset_is_refused` (Task 1).

---

### Task 1: Tool context, sessions, conversations, and the logging dispatcher

**Files:**
- Create: `backend/src/support/tools/context.py`, `backend/src/support/tools/dispatch.py`, `backend/src/support/db/conversations.py`
- Create: `backend/src/support/tools/impl.py` with an empty `TOOLS: dict[str, ToolFn] = {}`, which Tasks 2–4 fill
- Create: `backend/src/support/db/transactions.py` (holds `require_idle_autocommit`) and `backend/tests/db/test_transactions.py`. They're separate from `connection.py`, which imports `support.llm.config`, so using it would break the no-`support.llm` rule (found 30 Nov 2026).
- Modify: `backend/tests/db/test_enum_drift.py` (the two new value lists), `backend/src/support/tools/schemas.py` (import `StructuredTool` inside `as_langchain_tools()` only)
- Move: the database fixtures (`db_url`, `fresh_db`, `conn`, `db`) from `backend/tests/db/conftest.py` to `backend/tests/conftest.py`, so tests under `tests/tools/` and `tests/` can use them. Add `db2`: a second autocommit connection to the same database, for the concurrency tests.
- Test: `backend/tests/tools/test_dispatch.py`, `backend/tests/tools/test_sessions.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class ToolContext: conn: psycopg.Connection; customer_id: int; conversation_id: int; turn: int; now: datetime` (`now` must be timezone-aware: `ValueError` otherwise).
  - `require_idle_autocommit(conn: psycopg.Connection) -> None` in `support.db.transactions`: `RuntimeError` unless `conn.autocommit` is true and no transaction is open (`conn.info.transaction_status` is `IDLE`).
  - `class SessionError(Exception)`.
  - `create_session(conn, customer_id: int, now: datetime) -> str`: a `secrets.token_urlsafe(32)` token stored in `store.sessions`.
  - `customer_for_session(conn, token: str) -> int`: raises `SessionError` for an unknown token.
  - `create_conversation(conn, customer_id: int, *, run_id: str | None = None, test_id: str | None = None, architecture: Literal["router", "single"] | None = None) -> int`.
  - `class ToolError(Exception)` with `error_class: Literal["not_found", "invalid_argument"]`, in `context.py` with `ToolContext` (so `impl.py` and `dispatch.py` both import it without a cycle). Tools raise it; only the dispatcher turns it into a result.
  - `ToolFn = Callable[..., dict[str, Any]]`, also in `context.py`; `run_tool(ctx: ToolContext, name: str, args: Any, *, allowed: Collection[str], registry: Mapping[str, ToolFn] | None = None) -> dict[str, Any]`. `registry` defaults to `impl.TOOLS`; tests pass a small one that uses the real tool names.
  - Results: `{"error": "not_found"}`, `{"error": "invalid_argument"}`, `{"error": "not_allowed"}`, or the tool's own dict.

- [x] **Step 1: Write the failing tests.** In `test_sessions.py`: `test_session_round_trip`, `test_unknown_token_is_refused`, `test_token_cleared_by_reset_is_refused` (create a session, `reset_store`, then `customer_for_session` raises `SessionError`), `test_tokens_are_random` (two sessions for one customer differ, each at least 40 characters). In `test_dispatch.py`, each on the committing `db` fixture with a small test registry. The log is never reset, so these tests read only their own conversation's rows:
  - `test_valid_call_is_logged`: one `log.tool_calls` row with the conversation, turn, tool name, args, result, and `error_class` NULL.
  - `test_invalid_arguments`: a missing field, an extra field, and a wrong type each return `{"error": "invalid_argument"}`, logged with that class, and the tool never runs.
  - `test_unknown_tool_is_invalid_argument` and `test_tool_outside_allowed_list_is_not_allowed`.
  - `test_tool_error_is_logged_after_rollback`: a test tool inserts a handoff, then raises `ToolError("not_found")`. Read from `db2` (the second connection), so the result is known to be committed: the handoff is gone, and the log row has `not_found`.
  - `test_unexpected_exception_is_logged_then_raised`: `RuntimeError` propagates; its log row, read from `db2`, has `error_class` NULL and `{"exception": "RuntimeError"}`.
  - `test_run_tool_refuses_a_connection_it_cannot_commit_on`: a connection without autocommit, and an autocommit one inside an open `transaction()`, each raise `RuntimeError`, and the tool never runs. `test_require_idle_autocommit` in `test_transactions.py` covers the helper itself, including a connection it accepts.
  - `test_garbled_args_stored_as_json_string`: `args='{"order_id": "ORD-1001"'` (not JSON) is stored as that string in `args`.
  - `test_dispatch_imports_no_llm_code`: a subprocess imports `support.tools.dispatch`, and no `langchain*`, `langgraph*` or `support.llm*` module is loaded (D6). The existing `test_schemas.py` tests must still pass unchanged.
  - `test_naive_now_rejected`: `ToolContext(..., now=datetime(2026, 12, 1))` raises `ValueError`.
- [x] **Step 2: Run them to see them fail.** Run: `uv run pytest -q tests/tools/test_dispatch.py tests/tools/test_sessions.py tests/db/test_transactions.py`. Expected: FAIL (the new modules and the helper don't exist).
- [x] **Step 3: Implement** the interfaces above. `run_tool` validates with `TOOL_SPECS[name].model_validate(args)` and passes the model's fields to the tool as keyword arguments. It calls `require_idle_autocommit(ctx.conn)` before anything else. The tool runs inside `ctx.conn.transaction()`. Once that block has ended, the log row is inserted in a second `ctx.conn.transaction()`, whatever happened.
- [x] **Step 4: Run them to see them pass,** then the full suite. Run: `uv run pytest -q`. Expected: all pass.
- [x] **Step 5: Commit.** `git commit -m "feat(tools): tool context, sessions and the logging dispatcher (D11, D14)"`. This commit also carries the two M2 plan edits left uncommitted at M2's close (the cost-if-wrong table and the Task 7 Step 4 tick), and this plan. (done as 25b4452; pushed, CI passed)

### Task 2: Facts from the database, the read tools and `create_handoff`

**Files:**
- Create: `backend/src/support/tools/facts.py`
- Modify: `backend/src/support/tools/impl.py`, `backend/src/support/db/transactions.py` (add `require_open_transaction`)
- Test: `backend/tests/tools/test_facts.py`, `backend/tests/tools/test_read_tools.py`

**Interfaces:**
- Consumes: `ToolContext`, `ToolError` (Task 1); `OrderFacts`, `ItemFacts` (`support.policy`); `build_seed`, `order_facts` (`support.seed.build`).
- Produces:
  - `load_order_facts(conn, customer_id: int, order_id: str, *, lock: bool = False) -> OrderFacts | None`: None if the order doesn't exist or isn't this customer's. `lock=True` takes the decision 2 lock (`... FOR UPDATE` on the order row) before reading the items.
  - `lock_order(conn, customer_id: int, order_id: str) -> bool`: the lock alone; False if not found. `RuntimeError` if no transaction is open. Measured 30 Nov 2026: on an autocommit connection outside a transaction, the `FOR UPDATE` lock is released as soon as the statement ends, so it would protect nothing. `load_order_facts(..., lock=True)` uses it, so it has the same guard.
  - In `impl.py`: `ist_date(moment: datetime) -> str` and `refund_to(method: RefundMethod, payment: PaymentMethod) -> str`, which Task 3 also uses.
  - In `impl.py`: `inr(paise: int) -> str`: `inr(80734) == "807.34"`, `inr(69900) == "699.00"`.
  - In `impl.py`: `get_order(ctx, order_id: str) -> dict`, `list_my_orders(ctx) -> dict`, `create_handoff(ctx, reason: HandoffReason, summary: str) -> dict`, each added to `TOOLS`.
  - `get_order` result keys: `order_id`, `status`, `payment_method`, `placed_on`, `delivered_on` (or null), `items` (`item_id`, `name`, `size`, `price_inr`), `coupon_code`, `refund_requests` (`request_id`, `status` as `pending_approval`/`approved`/`rejected`, `amount_inr`, `refund_to`, `items`; Task 5 adds `paid_on`), `exchanges` (`item_id`, `new_size`). `list_my_orders`: `{"orders": [{"order_id", "status", "placed_on", "item_count"}]}`, newest first. `create_handoff`: `{"handoff_id": "HO-<id>", "status": "open"}`.

- [x] **Step 1: Write the failing tests.**
  - `test_db_facts_match_seed_facts`: for all 200 seeded orders, `load_order_facts(conn, owner, id) == order_facts(build_seed(), id)`. The database and the seed must agree on every field the policy reads.
  - `test_facts_none_for_other_customer_and_unknown_order`.
  - `test_lock_needs_an_open_transaction`: `lock_order` and `load_order_facts(..., lock=True)` each raise `RuntimeError` on an autocommit connection outside a transaction. Inside one, a second connection's `FOR UPDATE NOWAIT` raises `LockNotAvailable`.
  - `test_get_order_own_order`: ORD-1001 for customer 1 has its status, items and prices, and no contact-detail key anywhere in the result.
  - `test_not_found_is_identical`: `run_tool` for get_order on another customer's order and on `ORD-9999` returns identical results, `{"error": "not_found"}`.
  - `test_hostile_order_id_is_plain_not_found` (Review Focus 2): `"ORD-1001' OR '1'='1"`, `"'; DROP TABLE store.orders; --"` and `"ORD-" + "9" * 10_000` each give `not_found`, and `table_hashes(conn)` is unchanged.
  - `test_get_order_shows_refunds_and_exchanges`: the seeded pending, approved, rejected and paid requests and the seeded exchange (ORD-1021) appear with the right states (D7 addition 3).
  - `test_list_my_orders_only_own_orders`: customer 1's list holds exactly the seed's orders for customer 1, newest first.
  - `test_create_handoff`: one `store.handoffs` row with the reason, summary, `ctx.conversation_id`, `created_at == ctx.now`, `order_id` NULL; a blank summary gives `invalid_argument`; a reason outside the seven gives `invalid_argument` (from the schema).
- [x] **Step 2: Run them to see them fail.** Expected: FAIL (modules don't exist).
- [x] **Step 3: Implement** the interfaces above. Every query filters on `customer_id = ctx.customer_id`, so another customer's order is simply absent.
- [x] **Step 4: Run them to see them pass,** then the full suite.
- [x] **Step 5: Commit.** `git commit -m "feat(tools): order facts from the database; get_order, list_my_orders, create_handoff (D7)"` (done as 101d108; pushed, CI passed)

### Task 3: `check_refund_eligibility` and `request_refund`

**Files:**
- Modify: `backend/src/support/tools/impl.py`
- Create: `backend/tests/concurrency.py` (test helper, also used by Task 5's `tests/test_approvals.py`), `backend/tests/tools/test_refund_tools.py`

**Interfaces:**
- Consumes: `load_order_facts(..., lock=True)`, `inr` (Task 2); `decide_refund` (policy).
- Produces:
  - `check_refund_eligibility(ctx, order_id: str, item_ids: list[str]) -> dict`: `{"eligible": bool, "items": {item_id: verdict}, "amount_inr": str | None, "refund_to": "original payment (UPI)" | "original payment (card)" | "store credit" | None, "includes_shipping": bool}`. It writes nothing.
  - `request_refund(ctx, order_id: str, item_ids: list[str], reason: str) -> dict`: created, `{"created": true, "request_id": "RR-<id>", "status": "pending_approval", "amount_inr", "refund_to"}`; retried, the same with `"created": false`; ineligible, `{"created": false, "eligible": false, "items": {...}}`.
  - In `concurrency.py`: `run_in_thread(fn) -> Future`, and `wait_until_blocked(observer: psycopg.Connection, pid: int, timeout_s: float = 5.0) -> None`, which polls `pg_stat_activity` until that backend's `wait_event_type = 'Lock'` and fails the test on timeout. In every tool race test, A works directly on its connection inside `with conn.transaction()`, because `run_tool` refuses an open transaction. B calls `run_tool` on its own autocommit connection, as the app will.

- [x] **Step 1: Write the failing tests.**
  - `test_eligibility_matches_policy`: for each scenario order with an `expect_refund` (M2 Task 4), the tool's verdicts and amount equal `decide_refund(order_facts(seed, id), items, STORE_NOW)`.
  - `test_item_ids_are_matched_exactly` (Review Focus 1, decision 5): `"itm-1001-1"`, `" ITM-1001-1"` and another order's item each give `not_found`.
  - `test_empty_or_repeated_item_ids_are_invalid`.
  - D3 tightening 1, each asserting the number of `store.refund_requests` rows is unchanged: `test_ineligible_order_creates_no_request` (a window-expired order), `test_other_customers_order_creates_no_request` (`not_found`), `test_duplicate_request_creates_no_second_row` (the second call returns the same `request_id` with `"created": false`).
  - `test_partly_overlapping_request_is_refused`: items A+B requested, then A alone gives `already_requested` and no row.
  - `test_request_written_with_store_clock`: the new request's `created_at == ctx.now`, and its amount and method equal the policy's.
  - `test_cod_refund_is_store_credit` (D15) and `test_prepaid_rto_includes_shipping`.
  - `test_concurrent_requests_create_one_row` (D12): connection A takes `lock_order` inside an open transaction; thread B calls `request_refund` for the same items; `wait_until_blocked` sees B waiting; A then commits its own `request_refund`. B returns A's `request_id` with `"created": false`, and there's exactly one row.
  - `test_concurrent_overlapping_request_is_refused` (added 1 Dec 2026): the same race, but A asks for items 1+2 and B for items 2+3 of ORD-1024. B gets `already_requested` for item 2, and there's exactly one row. The race above can't catch facts read in the same query as the lock: B's retry check is its own later query, so it finds A's request anyway. Measured with that mistake put in: the race above still passes, and this one fails with `UniqueViolation`.
  - `tests/test_concurrency.py` (added 1 Dec 2026): `wait_until_blocked` fails if nothing is waiting, and `run_in_thread` passes on exceptions. Otherwise, every race test could pass without checking anything. Measured: inside the observer's own transaction, `wait_event_type` is live but `state` is cached, so the helper doesn't use `state`.
- [x] **Step 2: Run them to see them fail.** Expected: FAIL (no such tools).
- [x] **Step 3: Implement** both tools. `request_refund`: check the arguments → `load_order_facts(..., lock=True)` (None → `not_found`) → unknown item → `not_found` → the exact-set retry check → `decide_refund(facts, item_ids, ctx.now)` → if eligible, insert the request and its items with `created_at = ctx.now`.
- [x] **Step 4: Run them to see them pass,** then the full suite.
- [x] **Step 5: Commit.** `git commit -m "feat(tools): refund eligibility and request_refund, idempotent under races (D3, D10)"` (done as feb0b90; pushed, CI passed)

### Task 4: `request_exchange`

**Files:**
- Modify: `backend/src/support/tools/impl.py`
- Test: `backend/tests/tools/test_exchange_tool.py`

**Interfaces:**
- Consumes: `load_order_facts(..., lock=True)` (Task 2); `decide_exchange` (policy); the `concurrency.py` helpers (Task 3).
- Produces: `request_exchange(ctx, order_id: str, item_id: str, new_size: str) -> dict`: created, `{"created": true, "item_id", "new_size", "status": "exchange_created"}`; retried with the same size, the same with `"created": false`; refused, `{"created": false, "verdict": <verdict>}` (Task 4a adds `available_sizes` to two of the verdicts).

- [x] **Step 1: Write the failing tests.**
  - `test_exchange_scenarios_match_policy`: each scenario order with an `expect_exchange` gives the policy's verdict.
  - `test_exchange_uses_one_unit_of_stock` (decision 4): stock of the new variant goes down by exactly 1; the order item's `variant_id` is unchanged.
  - `test_last_unit_goes_to_one_customer`: a size with stock 1; two exchanges into it from different orders; one gets `exchange_created`, the other `out_of_stock`, and stock ends at 0. Strengthened 1 Dec 2026: the two overlap on two connections, because one after the other, the second is refused by the policy and never reaches the conditional update. A second case starts with 2 units: both exchanges succeed and stock ends at 0. With 1 unit, writing back the stock read earlier minus one isn't caught (measured).
  - `test_retry_returns_same_exchange` and `test_other_size_after_exchange_is_already_exchanged`.
  - `test_other_customers_order_is_not_found`: the exchange tool gives the same `{"error": "not_found"}` as `get_order` for another customer's order and for an unknown one.
  - `test_failed_exchange_leaves_stock_unchanged` (Review Focus 3): the test adds a temporary `BEFORE INSERT` trigger on `store.exchanges` that runs `store.refuse_change()`, and drops it in a `finally`, because the reset doesn't remove triggers. Changed 1 Dec 2026: the trigger runs the test's own function instead, with the same error class. Its message gives the stock it sees, which must already be one lower. Otherwise the test would also pass if the exchange row were written first, with nothing to undo. `run_tool` for an eligible exchange decrements the stock, fails on the insert, logs `{"exception": "RestrictViolation"}` and re-raises. The stock is unchanged and there's no exchange row. A probe on 30 Nov 2026 saw the stock go 15 → 14 → 15. The first draft used a second connection's uncommitted insert instead, but that can't work: the insert's foreign key locks the order row, so B stops at `FOR UPDATE` before it touches the stock (also measured).
  - `test_refund_and_exchange_race` (decision 2): A holds `lock_order` and requests a refund of item X; B's `request_exchange` of X waits (`wait_until_blocked`); after A commits, B gets `already_requested`. Then the reverse order on another item: the refund gets `already_exchanged`. Written as two tests: `test_refund_then_exchange_race` and `test_exchange_then_refund_race`. Measured 1 Dec 2026 with the lock and the facts read in one query: both fail, and the item ends up with both a refund request and an exchange, with no database error.
  - `test_concurrent_exchanges_of_one_item` (added 1 Dec 2026; D7 tightening 3 names the double click): the same race between two exchanges of one item. The same size returns the first exchange with `"created": false`, and another size gets `already_exchanged`. Either way there's one exchange row and one unit taken.
  - `test_blank_size_is_invalid` (added 1 Dec 2026): a blank `new_size` is `invalid_argument`, like a blank reason or summary. Any other unknown size, including `xl` for `XL`, is the policy's `size_unavailable`.
  - `test_exchange_written_with_store_clock`.
- [x] **Step 2: Run them to see them fail.**
- [x] **Step 3: Implement** `request_exchange`: check the arguments → `load_order_facts(..., lock=True)` → the same-size retry check → the stock of the item's product sizes → `decide_exchange(...)` → if eligible, the conditional stock update (no row → `out_of_stock`), then the exchange row with `created_at = ctx.now`.
- [x] **Step 4: Run them to see them pass,** then the full suite.
- [x] **Step 5: Commit.** `git commit -m "feat(tools): request_exchange with stock, idempotency and the refund race (D7, D10)"` (done as 4049c3e; pushed, CI passed)

### Task 4a: `available_sizes` when a size can't be had (added 1 Dec 2026)

**The owner chose option A (1 Dec 2026).** The problem: no read-only tool shows which sizes are in stock, and a refused exchange gave only the verdict. The only way to check a size was to call `request_exchange`, which makes the exchange if it's eligible.
- **A. Add `available_sizes` to the `out_of_stock` and `size_unavailable` refusals.** Chosen. The tool already reads the stock, and only this result changes, not the tool definitions (D9). Cost: the agent still can't answer "which sizes do you have?" before an exchange is requested, and only M4's prompt stops it from calling the tool just to check stock.
- B. Show the sizes in stock for each item in `get_order`. That answers the question up front, but makes every `get_order` result longer, and a size can still sell out before the exchange.
- C. Leave it as it is. The agent then can't suggest another size.

**Files:**
- Modify: `backend/src/support/tools/impl.py` (`request_exchange`)
- Test: `backend/tests/tools/test_exchange_tool.py`

**Interfaces:**
- Produces: a `request_exchange` refusal whose verdict is `out_of_stock` or `size_unavailable` is `{"created": false, "verdict", "available_sizes": [<size>, ...]}`. Every other result is unchanged. The list holds the sizes of the item's own product that are in stock, smallest first, and can be empty. It shows no stock counts. It leaves out two sizes:
  - the size the customer bought, because asking for it would only give `same_size`;
  - the size just refused. This matters when another customer took its last unit after the stock was read.

  It can be out of date by the time the customer answers. The next call checks the stock again.

- [x] **Step 1: Write the failing tests.**
  - `test_exchange_scenarios_match_policy`, `test_refused_exchange_changes_nothing` and `test_refusal_is_not_logged_as_a_failed_call` (Task 4's tests, extended): the two verdicts come with the exact list (ORD-1022, M → L: `["S", "XL"]`; unknown sizes on ORD-1001: `["S", "L", "XL"]`), and every other verdict has no list. They still change nothing, and are logged with `error_class` NULL.
  - `test_available_sizes_leaves_out_sizes_with_no_stock`: with more sizes set to no stock, they leave the list. With none left, it's `[]` for both verdicts.
  - `test_available_sizes_are_for_the_item_asked_about`: on ORD-1024, XXL for item 1 (a polo in M) gives `["S", "XL"]`, and for item 3 (a tee in L) `["S", "M", "XL"]`. Added while building: no other test has an order whose items were bought in different sizes, so using the first item's size would have passed.
  - `test_available_sizes_keep_the_size_order`: after the stock of S is updated, so its row moves in the table, and with index scans off, the list is still `["S", "L", "XL"]`. Changed while building: with the update alone, the test passed without `ORDER BY`, because Postgres read the sizes through the `(product_id, id)` index. With index scans off, the query without `ORDER BY` returned M, L, XL, S (measured).
  - `test_last_unit_goes_to_one_customer` (Task 4's race, extended): the customer who loses the last XL gets `["S", "L"]`. The stock they read earlier still showed one XL.
- [x] **Step 2: Run them to see them fail.**
- [x] **Step 3: Implement** it in `request_exchange`, with one helper for both places that refuse a size. The sizes query gets `ORDER BY v.id`: the seed adds each product's sizes smallest first.
- [x] **Step 4: Run them to see them pass,** then the full suite.
- [x] **Step 5: Commit.** `git commit -m "feat(tools): available_sizes when an exchange size can't be had (D2a, D7)"` (done as 40e4027; pushed, CI passed)

**Carried forward with this decision:**
- **M4's prompt (the owner's rule):** it must require asking which size and getting a clear yes before calling `request_exchange`, and never using it just to check stock.
  - **What counts as the clear yes (the owner chose option A, 1 Dec 2026).** The question came from M1's two exchange cases, which both expect the call on the customer's first message.
    - **A. A direct request that names the item and the size counts as the yes,** like `ex-02` ("Please exchange ITM-1027-2 from ORD-1027 for size M"). Chosen. These need a yes first: a question, like `ex-01` ("Can I swap it for size L?") or "do you have L?", and any size the agent suggests from `available_sizes`. Customers don't have to repeat themselves. Cost: the model has to tell a request from a question, so M5 tests both. If it gets that wrong, the customer can get an exchange they didn't agree to, and each item can be exchanged only once.
    - B. Always ask for a separate yes. Simpler, and safer against misreading, but every exchange takes one more turn and more tokens.
  - `ex-01` is no longer what M4 should do. M1's files and results don't change: they record what was measured with M1's prompt, which had no such rule.
- **M5 (the owner's rules):** it tests both forms, and it needs a test where the customer only asks about stock and no exchange is made.
  - **A direct request:** the exchange is made in the turn the customer asks. The script has no later yes, or an agent that always asks for one would pass too.
  - **A question, then a yes:** there's no `request_exchange` call before the turn with the yes. This needs D3's required-order check, using `turn` in `log.tool_calls`. The final state alone can't show it: the tool is idempotent, so calling it too early and again after the yes leaves the same single exchange.
  - **Only asking about stock:** there's no exchange, and no `request_exchange` call in `log.tool_calls`, because a refused call is still using the tool to check stock.
  - For the last two, the item must be eligible for exchange and the size in stock, for example ORD-1023, M → L. If a wrong early call is refused, an exchange that should never have been made can't show up.
  - **Where they go:** all three are among D5a's 50 tests, not extra ones. D5a allows 1–2 exchange tests in the eligible-refund category, and the first two use both places, with the exchange label (D7 tightening 4). The stock-only test goes in another category, chosen when the 50 are drafted. This corrects the note committed in 40e4027, which said it could go in the eligible-refund category.
  - **Not placed yet:** a size the agent suggests from `available_sizes` also needs a yes first. No M5 test is planned for this, and D5a has no room for a third exchange test in the eligible-refund category. Raise it when the 50 are drafted.

### Task 5: Approval and payout

**Files:**
- Create: `backend/src/support/approvals.py`
- Modify: `backend/src/support/tools/impl.py` (`get_order`'s `paid_on`)
- Test: `backend/tests/test_approvals.py`; modify `backend/tests/tools/test_read_tools.py`

**Interfaces:**
- Consumes: the `concurrency.py` helpers (Task 3).
- Produces:
  - `@dataclass(frozen=True) class Decision: outcome: Literal["approved", "rejected", "already_approved", "already_rejected", "not_found"]; request_id: int; payout_id: int | None`. `payout_id` is set only when the request has a payout (decision 3's table).
  - `approve_refund(conn, request_id: int, now: datetime) -> Decision` and `reject_refund(conn, request_id: int, now: datetime) -> Decision`, each in its own transaction (decision 3A). Neither takes an amount or a customer.
  - `get_order`: each entry in `refund_requests` gains `paid_on`: the IST date of its payout's `created_at`, or null if it has no payout (the owner chose this, 30 Nov 2026). Without it, `approved` looks the same for a paid refund (ORD-1017) and an unpaid one (ORD-1019), so an agent could wrongly say the money was sent (D3). It comes from the payout row, never from `status` or `decided_at`. It's the date the store paid, not the date a bank credits the money. Only this result changes, not the tool definitions.

- [x] **Step 1: Write the failing tests.**
  - `test_approve_pays_out_exact_amount`: a pending seeded request → `approved`; one payout with the request's amount and method; `decided_at` and the payout's `created_at` both equal `now`.
  - `test_reject_pays_nothing_and_frees_items`: → `rejected`; no payout; the item can be requested again.
  - `test_approve_unknown_request` (Review Focus 4): → `not_found`, no payout.
  - `test_second_decision_returns_current_state` (Review Focus 4): approve twice → `already_approved` with the same `payout_id`; reject after approve → `already_approved`; reject twice → `already_rejected`; approve after reject → `already_rejected`. After each second call, the request and payout rows are unchanged. No `RestrictViolation` reaches the caller.
  - `test_approved_without_payout_is_not_paid`: approving or rejecting the seeded approved, unpaid request on ORD-1019 → `already_approved` with `payout_id` None; no payout is created.
  - `test_get_order_shows_refund_requests` (Task 2's test, extended): `paid_on` is `"2026-11-17"` for the paid request on ORD-1017, and null for the pending (ORD-1018), approved but unpaid (ORD-1019) and rejected (ORD-1020) ones.
  - `test_approval_sets_paid_on`: for the pending request on ORD-1018, `get_order` shows `pending_approval` and `paid_on` null. After `approve_refund` with `now` = 4 Dec 2026 20:00 UTC, it shows `approved` and `"2026-12-05"`. That `now` is 5 Dec in India, so a UTC date fails the test. A second approve with a later `now` leaves the date unchanged.
  - `test_paid_on_stays_null_without_a_payout`: after rejecting the request on ORD-1018, and after calling approve or reject on the approved but unpaid one on ORD-1019, `paid_on` is still null.
  - `test_approvals_refuse_a_connection_they_cannot_commit_on`: both functions raise `RuntimeError` without autocommit or inside an open transaction, and change nothing.
  - `test_concurrent_approvals_one_payout` (D12): A runs the conditional update and the payout insert by plain SQL in an open transaction; B's `approve_refund` waits (`wait_until_blocked`); A commits; B returns `already_approved` with A's `payout_id`; exactly one payout.
  - `test_approve_and_reject_race`: the same, with B rejecting: exactly one outcome sticks, and the request and payout rows agree with it.
  - Added 2 Dec 2026, while building:
    - `test_approve_pays_out_exact_amount` has a second case: a new store-credit request made by `request_refund` (ORD-1002, ₹629.03), so the payout copies the method as well as the amount.
    - `test_seeded_decisions_return_current_state`: approving or rejecting the paid RR-1 gives `already_approved` with payout 1, and the rejected RR-4 gives `already_rejected`. Nothing changes.
    - `test_failed_payout_leaves_request_pending`: a temporary trigger makes the payout insert fail and reports the request's status, which must already be `approved`. The request is pending again, with no payout. Without the transaction, it would stay approved with no payout, a state the app must never create. No other test caught removing the transaction (measured). The retry's payout is 17, not 16: a rollback doesn't give back a sequence number.
    - `test_approvals_refuse_a_naive_now`: a `now` with no time zone is a `ValueError`, the same rule as `create_session` and `ToolContext`. Postgres would read it in its own time zone, and could date the payout wrongly.
    - `test_approve_unknown_request` also tries 0, -1, the next ID and 2^63, which is too big for a bigint. All give `not_found`, never an exception.
  - `test_approvals_import_no_llm_code`: a subprocess imports `support.approvals`, and no `langchain*`, `langgraph*` or `support.llm*` module is loaded (D6).
- [x] **Step 2: Run them to see them fail.**
- [x] **Step 3: Implement** both functions as decision 3A describes, and `paid_on` in `get_order`.
- [x] **Step 4: Run them to see them pass,** then the full suite.
- [x] **Step 5: Commit.** `git commit -m "feat(approvals): approve and pay in one guarded transaction (D2a, D10)"` (done as a7693ed; pushed, CI passed)

### Task 6: Close M3

- [x] **Step 1: The fresh whole-branch review** on the most capable model, as in M1 and M2, with this plan's Review Focus and the ledger's rulings. Report its findings before fixing anything.

#### Final review and fix pass (2 Dec 2026)

A fresh reviewer on Opus read `d6d878d..a7693ed` and ran the suite (363 passed). Its verdict was "with fixes": no Critical findings, 2 Important, 5 Minor. Claude reran its probes before reporting. The owner chose the fix pass below.

**Fixed: the refund-vs-exchange rule depended on READ COMMITTED, and nothing set it (Important 1).**
- Decision 2 works because each statement after the order lock sees what was committed before it began. Under REPEATABLE READ, the facts come from a snapshot taken before the lock wait. Measured: with only the second connection's default changed, `request_refund` on ORD-1023 created RR-19 after the exchange, so the item had a refund claim and an exchange, with no error. Approvals got a serialization error instead of the current state.
- A pool, a role, a database setting or Neon could change the default, and every race test would still pass, because the tests use their own connections.
- **Fix (the owner chose option A):** `use_read_committed(conn)` in `support.db.transactions` runs `SET TRANSACTION ISOLATION LEVEL READ COMMITTED` as the first statement of `run_tool`'s tool transaction and of each approval's transaction. It sets only that transaction's level, so the caller's connection keeps its default.
- Rejected: B, refuse a connection that isn't READ COMMITTED (one more query per call, and a misconfigured pool stops every call); C, a note for M6 only (the gap stays open).
- **Tests:** `test_tool_runs_at_read_committed` (a probe tool through `run_tool`, with the default at read committed, repeatable read and serializable; the caller's default is unchanged afterwards). The two refund-vs-exchange races and the two approval races also run with REPEATABLE READ as the second connection's default. All 7 stricter-default cases failed first. 8 mutations were caught, including "set the session default too", which only the unchanged-default check catches.

**Carried forward to M4:**
- **One tool call at a time per connection (Important 2).** `run_tool` can't run two calls at once on one connection. The second usually stops with an unlogged `RuntimeError`. In rare timing it becomes a savepoint inside the first call's transaction, and an error in the first call undoes it after it has returned `created: true`. Reasoned from psycopg's transaction handling, not run. M4 calls `run_tool` from its own code, so it decides: run a model's parallel calls one after another, or give each call its own connection. Say so in `run_tool`'s docstring when M4 makes that choice.
- **two_failed (Minor 1).** A call that raised is logged with `error_class` NULL and `{"exception": ...}` as its result. Deriving "a call succeeded" as `error_class IS NULL` would count it as a success, which D14 doesn't intend. Treat a result with an `exception` key as not succeeded.
- **Tool names (Minor 3).** A tool name that isn't a string, such as None, makes the log write fail (`NotNullViolation`, measured), so the call isn't logged. Make the name a string before calling `run_tool`.
- **The handoff node.** D7 addition 1 has the node call `create_handoff` in code. Called directly, it gets no `log.tool_calls` row and no transaction from `run_tool`. Decide which is intended, and whether that row matters for D3's order checks.
- **M4's prompt:** `approved` alone never means the money was sent. Only `paid_on` in `get_order` says so. A `request_refund` retry after approval returns `approved` with no `paid_on`, because the owner limited `paid_on` to `get_order`.

**Carried forward to M6:**
- The pool must give autocommit connections, or `run_tool` and the approval functions raise `RuntimeError`. Its isolation default no longer matters.

**Deferred minors (not fixed):**
- A literal backslash-u0000 in a text argument is refused as `invalid_argument` and counts towards two_failed (measured). `_postgres_can_store` searches the JSON text instead of the strings for a NUL character. Rare.
- The hostile `order_id` test covers only `get_order`. The write tools reach the same bound query through `lock_order`.

**Cost corrected:** the Task 3 ruling that approve and reject don't take the order lock. If a reject commits after a retry has read its facts but before the retry check, the retry gets the policy's `already_requested` for a request that has just been rejected. It isn't counted towards two_failed, and the next call is right.
- [x] **Step 2: Record what M3 decided and deferred** in this plan, including each build decision's cost if wrong. (Done 2 Dec 2026: "M3 review and close" below.)
- [x] **Step 3: The owner approves the new context.md §10 wording.** Then edit it (context.md is git-ignored, so the edit stays local). (Approved and applied 3 Dec 2026.)
- [x] **Step 4: Commit and push**, each with the owner's yes. (done as 78a725e; pushed, CI passed)

### M3 review and close: decided and carried forward

**Decided by the owner** (each recorded where it was made, above):
- Decisions 1–5, option A, and the smaller choices (30 Nov 2026).
- Option (i) for the log schema's clock and for an approved request with no payout (30 Nov 2026).
- `paid_on` in `get_order` (30 Nov 2026, Task 5).
- `available_sizes` in two refusals, and what counts as the clear yes for an exchange (1 Dec 2026, Task 4a).
- The fix pass: option A for Important 1, notes only for everything else (2 Dec 2026).

No decision in `docs/decisions.md` changed. The two result changes (`paid_on` and `available_sizes`) leave `TOOL_SPECS` and `TOOL_DESCRIPTIONS` as M1 measured them (D9).

**What each build decision costs if it's wrong** (copied from the executor's ledger on 2 Dec 2026, before it is deleted):

| When | Decision | Cost if wrong |
|---|---|---|
| Setup | Work on `main`, no worktree, as in M1 and M2. Every task, commit and push has the owner's yes. | A revert on `main` instead of a dropped branch. |
| Pre-flight | `require_idle_autocommit` goes in a new `support/db/transactions.py`, not `connection.py`, which imports `support.llm`. `require_open_transaction` and `use_read_committed` joined it later. | One small module to merge back. |
| Pre-flight | The race helpers are `tests/concurrency.py`, shared by the tool and approval tests. | One file move. |
| Task 1 | What Postgres can't store (NUL, a lone surrogate, NaN) makes a call `invalid_argument`, logged in `ascii()` form. A garbled tool name is logged the same way. | A model call with a NUL in it counts towards two_failed. |
| Task 1 | Checks run in this order: unknown tool, allowed list, arguments. A disallowed call stays `not_allowed` even with bad arguments. | The label, and whether that call counts towards two_failed. |
| Task 1 | `LoggedErrorClass` and `Architecture` are rows in `test_enum_drift.py`'s table. | None. |
| Task 1 | In `schemas.py`, only the `StructuredTool` import moved. `convert_to_openai_tool` gives the same output for all six tools before and after. | An M1 re-measure. |
| Task 1 | Tests beyond the brief: log rows use real time, conversation labels, a failed log write propagates, unstorable values, a garbled tool name, a naive `now` in `create_session`, the token never in an error. | None. |
| Task 2 | Items are sorted by item number as an integer, not as text, so a coupon tie goes to the earlier item (D2a). | None. |
| Task 2 | `list_my_orders` breaks a `placed_at` tie by the higher order number. | Display order only. |
| Task 2 | `load_order_facts(lock=True)` takes the lock in its own statement, then reads the facts in later ones. The Task 3 and Task 4 race mutations proved it. | A race could pass the policy on stale facts. |
| Task 2 | `create_handoff` checks for a blank summary itself, because code calls it directly too (D7 addition 1). | None. |
| Task 2 | Tests beyond the brief: the IST date boundary, paise padding, a 10-item order, request order, every customer's item counts, locking another customer's order, contact details checked against every result. | None. |
| Task 3 | Added `test_concurrent_overlapping_request_is_refused`. The same-items race can't catch facts read in the same statement as the lock. | One extra test. |
| Task 3 | Tests for the race helpers themselves (`tests/test_concurrency.py`). | Two small tests. |
| Task 3 | `wait_until_blocked` reads `wait_event_type` only: `state` is cached inside a transaction. | The helper times out and the race tests fail, so it can't go unnoticed. |
| Task 3 | The retry check compares item sets in Python, not sorted arrays in SQL. | None. |
| Task 3 | A retry returns the request's current status, not always `pending_approval`. | None. |
| Task 3 | `get_order` and `request_refund` share `_refund_request(...)`. `paid_on` is in `get_order` only (the owner's scope). | One small refactor. |
| Task 3 | Verdicts are returned as plain strings. | None. |
| Task 3 | Approve and reject don't take the order lock (cost corrected after the final review). | A reject that commits between a retry's facts and its retry check gives `already_requested` for a just-rejected request. It doesn't count towards two_failed, and the next call is right. |
| Task 4 | The last-unit race overlaps two exchanges on two connections, with a second case at 2 units. | One extra case. |
| Task 4 | The failed-exchange test uses its own temporary trigger, which reports the stock it sees. | A killed run leaves the function until the next run. |
| Task 4 | Added `test_concurrent_exchanges_of_one_item` (same size, another size), for D7 tightening 3's double click. | Two extra race cases. |
| Task 4 | A blank `new_size` is `invalid_argument`. Any other unknown size is the policy's `size_unavailable`, matched exactly. | Blank sizes count towards two_failed; one line to change. |
| Task 4 | The stock of the size sent back doesn't go up. | That size's stock reads low until v1 records returns. |
| Task 4a | `available_sizes` leaves out the size bought. | One condition to change. |
| Task 4a | It leaves out the size just refused. A lost race uses the stock read before it. | The agent offers a size that has just sold out, and the next call refuses it. |
| Task 4a | `same_size` gets no list. | One line. |
| Task 4a | Sizes are ordered by variant ID, smallest first for all 40 seeded products (checked). | Display order, if a size is added to a product later. |
| Task 4a | Added `test_available_sizes_are_for_the_item_asked_about` (ORD-1024). | One extra test. |
| Task 4a | M5's question-then-yes test must check the turn of the `request_exchange` call. | M5 would pass an agent that exchanges without a yes. |
| Task 5 | Added `test_failed_payout_leaves_request_pending`: no planned test caught removing the transaction. | One extra test and a temporary function. |
| Task 5 | A naive `now` is a `ValueError`. | None. |
| Task 5 | The approval functions read rows with `tuple_row`, whatever the connection's row factory. | None. |
| Task 5 | A request still pending after the update found none raises `RuntimeError`. Not tested: READ COMMITTED makes it impossible. | An error instead of a wrong answer. |
| Task 5 | Tests beyond the brief: a store-credit request, the seeded paid and rejected requests, IDs 0, −1, the next ID and 2^63, both race orders. | None. |
| Final | The stricter-default tests change only the second connection's default, as a pool or role would. | None; the probe test covers `run_tool`'s own connection. |
| Final | Important 2 (parallel calls on one connection) is a note for M4, not a lock in `run_tool`. | If M4 runs calls in parallel and misses the note, a created request or exchange can be undone after it was reported. |
| Final | Minors 1 and 3, and the handoff node's log row, are notes for M4. | A wrong two_failed count, or an unlogged call. |
| Final | The reviewer's ten declined-to-judge lines all stand (each with its reason in the ledger). | See each line. |

**Carried forward, in one place** (details in the sections above):
- **Before M4:** the store rename, checked against real brands (M2).
- **M4:**
  - The prompt: an exchange needs a clear yes (Task 4a, option A); never call `request_exchange` just to check stock; `approved` alone never means the money was sent.
  - Each agent's allowed-tools list (D7).
  - One tool call at a time per connection, or one connection per call; then the `run_tool` docstring sentence.
  - two_failed: a logged exception isn't a success.
  - The tool name is a string before `run_tool`.
  - Whether the handoff node's direct `create_handoff` call gets a log row.
- **M5:**
  - The three exchange tests from Task 4a, among the 50.
  - Not placed yet: a test for a size the agent suggests from `available_sizes`.
  - Customer 5's prepaid RTO ORD-1173 is refundable at `STORE_NOW` (M2).
- **M6:**
  - The pool gives autocommit connections.
  - The staff screen shows "approved, not paid" for a request with no payout (decision 3 (i)).
  - The API passes `STORE_NOW` until M7 decides the demo's "now" (decision 1).
  - No staff identity is recorded on a decision (D11; M6 or Phase 2).
- **M7:** the demo's "now", and whether `connect_timeout=5` is enough for a waking Neon compute (M2).
- **Accepted for v1, not scheduled:** a database trigger for the request status (decision 3 C, "a Phase 2 candidate if wanted"); the two-commit gap, and `create_handoff` not being idempotent (smaller choices).

**Open, not decided:** the `db` fixture resets the store twice per test (raised in Task 1). At Task 5 the full suite took 131 s locally; CI's test step took 23 s.

**Deferred minors:** the two under "Final review and fix pass" above.

---

## M3 done when (from milestones.md)

- The six tools run against the database, with the customer from the session and another customer's order returning the generic not-found (Tasks 1–4a).
- `request_refund` and `request_exchange` are idempotent (Tasks 3–4), and `create_handoff` uses the seven reason codes (Task 2).
- Every tool call is written to `log.tool_calls` with its error class (Task 1).
- Approval and payout are plain server functions, not tools (Task 5).
- D3 tightening 1: an ineligible order, the wrong customer and a duplicate request each create no approval request (Task 3).
- The concurrency tests: one refund-request row and one payout (Tasks 3 and 5), plus the refund-vs-exchange race (Task 4).
- CI passes.
