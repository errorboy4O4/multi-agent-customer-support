# M9: Observability Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Status: scope chosen by the owner (15 Dec 2026): Option B, with A as a hard checkpoint, two weeks at most. The plan awaits the owner's approval.** No code, setting, deploy or commit happens before that.

**Goal:** Measure the live demo with the stack it already has: first a read-only report over the existing log tables plus a proxy-chain diagnostic (checkpoint A), then one request log and a staff-only metrics page (B), so the rate-limiting milestone starts from measured traffic and a known visitor address.

**Architecture:** A small `support.obs` package holds the metric queries; a command-line report and a staff API route both call them, so the numbers are computed one way. A pure ASGI middleware hands one `log.requests` row per API request to a bounded in-memory queue without waiting; one background writer thread, with at most one database connection, drains it in batches. A full queue drops the row; nothing a metric does can slow or fail a request. Routes hand the middleware what it can't see (which cap fired, the chat outcome) through `request.state`. The proxy diagnostic is a log line behind a setting that is off by default.

**Tech Stack:** As built (Python 3.12, FastAPI 0.166, Starlette 1.10, psycopg 3, Postgres 18 locally, Neon live, React 19, Vite, TypeScript 5.9). Nothing new: `tomllib` (standard library) for the price file, `getpass` for the hash helper. No new package, vendor or account.

**Spec:** this plan's "Decisions" section (the owner's choice and eight guardrails, 15 Dec 2026), recorded as D23 in `docs/decisions.md` with the plan commit; D10 (the log schema survives the reseed), D13 (the demo deploy, the caps, hashed addresses), D22 (staff sign-in guards the page); `context.md` §2 (never invent numbers), §8 (no secrets in logs) and §9.

---

## Decisions (owner, 15 Dec 2026)

| # | Question | Chosen | Rejected |
|---|---|---|---|
| 1 | Scope | **B: the report and diagnostic (A), then a request log and a staff metrics page.** A is a hard checkpoint: after it, stop and report what it proved before B starts. Two weeks is the maximum, not the target. | A only (no view of the HTTP layer, where rate limits act); C, OpenTelemetry with Grafana Cloud or Langfuse (a vendor, visitors' text sent to a third party, more than the traffic justifies) |
| 2 | Percentiles | **Every p50/p95 shows its sample count. Below 30 samples it is labelled "weak evidence"; with none, "no data".** | Percentiles without n |
| 3 | A failed request-log write | **Never slows or fails the user's request.** The middleware puts the row on a bounded queue (`QUEUE_MAX = 1000`) with `put_nowait`; when full, the row is dropped and counted. One writer thread with at most one connection inserts batches of up to 100, opens the connection only when rows are waiting and closes it after 30 s idle. Write errors are logged by class name only; at shutdown it flushes for at most 2 s. Dropped rows are logged as a count at most once a minute. The overhead is measured, not assumed. | Writing inside the request; a thread and a connection per write (they would share FastAPI's 40-thread pool with user requests and open a Neon connection each) |
| 4 | Noise | **Health checks, OPTIONS preflights and paths that match no route write no row.** The wake screen polls health every 5 s, and scanners hit random paths: either would swamp the counts. | Recording them with a label |
| 5 | The cap and the outcome | **The route sets `request.state.cap` (`session`, `ip` or `total`) before its 429, and chat sets `request.state.outcome`.** The middleware only reads them. A model failure answers 200 with a fixed reply, so the status code alone would hide it. | The middleware inferring either from the response |
| 6 | The proxy diagnostic | **`PROXY_DIAGNOSTIC`, off by default, on only for one checking window (an hour at most), then off again.** It logs header counts, presence flags and 8-character prefixes of the existing keyed hash. Never a raw address. | Logging addresses; leaving it on |
| 7 | Cost | **Estimated separately for each provider and model, from a committed price file that names the price, its source page and the date it was checked, in USD. Any model whose billed tokens can't be matched cleanly to the logged ones shows tokens only.** The demo actually costs ₹0 on free tiers; the estimate is labelled as the paid price. | One blended number; a price from memory |
| 8 | Retention | **`log.requests` rows older than 30 days are deleted at every startup.** Render's free plan restarts the API after each idle sleep, so this runs often. Other log tables keep today's behaviour. | No limit; a scheduled job |

**D23, appended to `docs/decisions.md` with the plan commit (your yes):**

> ## D23. Observability: measure with the existing stack, report first (decided 15 Dec 2026, M9 plan)
>
> - A read-only report over the existing log tables and a proxy-chain diagnostic come first, as a hard checkpoint; then one `log.requests` table and a staff-only metrics page. Two weeks at most.
> - Every percentile shows its sample count; under 30 samples it is labelled weak evidence.
> - The request log goes through a bounded queue to one writer thread with at most one database connection; a full queue drops the row, so it can never slow or fail a request. Health checks, OPTIONS and unmatched paths are not recorded. Routes pass the cap that fired and the chat outcome explicitly. Rows are kept 30 days.
> - The proxy diagnostic is off by default, on for one short window, and logs only counts, presence flags and keyed-hash prefixes, never an address.
> - Cost is estimated per provider and model from a dated, sourced price file, or shown as tokens only. The demo's real spend is ₹0.
> - No new vendor, package or account. Rate limiting stays for the next milestone.
> - Options considered: the table in the M9 plan's Decisions section.

---

## Global Constraints

- ₹0, and no new package, vendor or account. Free tiers only.
- The live report connects read-only (`default_transaction_read_only=on`). Its connection string comes from `REPORT_DATABASE_URL` in `.env`, which the owner adds; Claude never reads `.env` or prints the value.
- Never log or store a raw IP address, a token, a message's text or a staff email in anything M9 adds. Hash prefixes are 8 hex characters of the existing `hash_ip` HMAC.
- Every p50/p95 is shown with n. `WEAK_BELOW = 30`. Numbers in the README come only from a report actually run, with its date (context.md §2.7).
- Evals stay frozen: nothing under `evals/`, `agents/`, the prompts or the tools changes. Eval conversations (`run_id` or `test_id` set) are excluded from every metric, as the caps already do.
- Every commit, push, setting change in Render and deploy needs its own yes; CI is checked after each push.
- Stop at Task 4 and report. Task 5 starts only on the owner's yes.

## Review Focus

1. **A database that is slow or down, or a burst of requests, while the request log writes.** Requests stay as fast and as correct as with the log off; rows queue up to 1000 and then drop; there is still one writer thread and at most one connection. Pinned by `test_failed_log_write_never_fails_the_request`, `test_full_queue_drops_rows_without_blocking` and `test_one_writer_thread_and_at_most_one_connection` (Task 6).
2. **Keep-alive connections and the middleware's own cost.** A browser reuses one connection; anything the middleware does in-band delays it. Measured, not assumed, by the overhead benchmark in Task 6 with a reused client.
3. **Percentiles from a handful of rows**, including n = 0 and n = 1. The page and report show n, "weak evidence" or "no data", never a bare number. Pinned by `test_stat_labels_small_samples` (Task 1).
4. **A route with a path parameter** (`/api/staff/conversations/{conversation_id}`) is recorded as its template, so 50 transcripts are one route, not 50. Pinned by `test_route_is_recorded_as_its_template` (Task 6).
5. **A forged `CF-Connecting-IP` or `X-Forwarded-For`.** The diagnostic must show whether Render's edge overwrites them before any header is trusted. Checked live in Task 4 with curl; the diagnostic never changes which address the caps use.

---

## Tasks

### Task 0: The plan commit (owner's yes)

- [ ] **Step 1:** Branch `m9-observability` from `main` (cbfaf2a). Commit this plan and D23 (before "## Open items" in `docs/decisions.md`). No push until asked.

---

## Checkpoint A: measure what exists (Tasks 1–4)

### Task 1: The metric queries and the small-sample rule

**Files:**
- Create: `backend/src/support/obs/__init__.py`, `backend/src/support/obs/metrics.py`
- Test: `backend/tests/obs/test_metrics.py`

**Interfaces:**
- Produces, in `support.obs.metrics`:
  - `WEAK_BELOW = 30`
  - `@dataclass(frozen=True) class Stat: n: int; p50: float | None; p95: float | None` with property `evidence -> Literal["no data", "weak evidence", "ok"]`
  - `def stat(n: int, p50: float | None, p95: float | None) -> Stat`
  - `def traffic(conn, days: int) -> list[DayTraffic]` (`day: date`, `conversations: int`, `messages: int`) — per IST date.
  - `def ip_spread(conn, days: int) -> IpSpread` (`conversations`, `distinct`, `largest_share`: ints) — counts only, never a hash.
  - `def turn_latency(conn, days: int) -> TurnLatency` (`stat: Stat`, `unanswered: int`) — milliseconds from each user message to the last non-user message before the next user message (the user row is saved before the model runs, `agents/turn.py:72`). Turns with no reply count in `unanswered`, not as samples.
  - `def llm_usage(conn, days: int) -> list[ModelUsage]` (`provider`, `model`, `calls`, `latency: Stat`, `errors: dict[str, int]`, `input_tokens`, `output_tokens`, `no_usage`) — token sums cover only calls with usage data; `no_usage` counts the rest (never as 0).
  - `def tool_usage(conn, days: int) -> list[ToolUsage]` (`tool`, `calls`, `errors: dict[str, int]`).
- Every query filters `run_id IS NULL AND test_id IS NULL` and `created_at > now() - make_interval(days => %s)`. Percentiles use `percentile_cont` in SQL.

- [ ] **Step 1: Write the failing tests**, on the test database, seeding `log` rows directly:
  - `test_stat_labels_small_samples`: `stat(0, None, None).evidence == "no data"`; `stat(1, 5.0, 5.0).evidence == "weak evidence"`; `stat(29, …)` weak; `stat(30, …).evidence == "ok"`.
  - `test_eval_conversations_are_excluded`: a conversation with `run_id` set and one with `test_id` set add nothing to `traffic`, `llm_usage` or `ip_spread`.
  - `test_ip_spread_counts_shared_hashes`: three conversations on hash A, one on hash B → `(conversations=4, distinct=2, largest_share=3)`.
  - `test_turn_latency_is_user_to_last_reply`: user at t, assistant at t+1 s and t+3 s, next user at t+10 s → one sample of 3000 ms; a user message with no reply is `unanswered`, not a sample.
  - `test_llm_usage_keeps_missing_tokens_apart`: two calls with tokens, one with NULLs → token sums from two calls, `no_usage == 1`.
  - `test_usage_is_split_by_provider_and_model`: a Gemini call and a Groq call give two `ModelUsage` rows.
  - `test_window_excludes_older_rows`: a row 8 days old is outside `days=7` and inside `days=30`.
- [ ] **Step 2:** Run `cd backend && uv run pytest tests/obs -q`. Expected: FAIL (`support.obs` doesn't exist).
- [ ] **Step 3:** Implement `support/obs/metrics.py` with the signatures above.
- [ ] **Step 4:** Run the same command. Expected: PASS. Then ruff, format, pyright.
- [ ] **Step 5: Commit** (owner's yes).

### Task 2: Cost estimates from a dated price file

**Files:**
- Create: `backend/src/support/obs/prices.toml`, `backend/src/support/obs/cost.py`
- Test: `backend/tests/obs/test_cost.py`

**Interfaces:**
- Consumes: `ModelUsage` (Task 1).
- Produces: `@dataclass(frozen=True) class Price: provider; model; input_usd_per_million: float; output_usd_per_million: float; source: str; checked_on: date` · `def load_prices(path: Path | None = None) -> dict[tuple[str, str], Price]` · `def estimate(usage: ModelUsage, prices) -> CostEstimate` (`provider`, `model`, `input_tokens`, `output_tokens`, `no_usage`, `usd: float | None`, `reason: str | None`, `price: Price | None`); `usd` is `None` with a `reason` when the model has no clean price.

- [ ] **Step 1: Check what the logged tokens count.** Read the installed `langchain_google_genai` and `langchain_groq` code that fills `usage_metadata["output_tokens"]`, and the providers' pricing pages for how thinking or reasoning tokens are billed. Record in the ledger, per model, whether logged output tokens equal billed output tokens. A model where they don't, or where it can't be told, gets no price entry: it shows tokens only.
- [ ] **Step 2: Fill `prices.toml`** for each model that passed Step 1, from the provider's official pricing page, fetched that day: provider, model, input and output USD per million tokens, the page URL, the date. Show the owner the entries and their sources; the owner confirms them before the commit. Nothing from memory.
- [ ] **Step 3: Write the failing tests:**
  - `test_estimate_uses_the_models_own_price`: 1,000,000 input and 500,000 output tokens at 0.10 / 0.40 USD per million → 0.30 USD.
  - `test_model_without_a_price_shows_tokens_only`: `usd is None`, `reason == "no published price matched to logged tokens"`, tokens still present.
  - `test_calls_without_usage_are_not_priced`: calls with no usage data are reported, not priced as zero.
  - `test_price_file_entries_have_source_and_date`: every entry in the committed `prices.toml` has an `https://` source and a `checked_on` date.
- [ ] **Step 4:** Run `uv run pytest tests/obs/test_cost.py -q`. Expected: FAIL, then implement `cost.py`, then PASS.
- [ ] **Step 5: Commit** (owner's yes).

### Task 3: The report command and the proxy diagnostic

**Files:**
- Create: `backend/src/support/obs/report.py`, `backend/src/support/obs/diagnostic.py`, `backend/src/support/obs/hash_prefix.py`
- Modify: `backend/src/support/api/settings.py` (`proxy_diagnostic: bool`, from `PROXY_DIAGNOSTIC`, default off), `backend/src/support/api/customer.py` (`new_session` logs the diagnostic when on), `.env.example`, `render.yaml` (`PROXY_DIAGNOSTIC` listed, unset)
- Test: `backend/tests/obs/test_report.py`, `backend/tests/api/test_proxy_diagnostic.py`

**Interfaces:**
- Consumes: Tasks 1–2.
- Produces:
  - `python -m support.obs.report --days 7|30 [--database-url-env REPORT_DATABASE_URL]` prints Markdown: traffic, IP spread, turn latency, LLM usage and cost per model, tools. The connection is opened with `options="-c default_transaction_read_only=on"`; the URL comes from the named environment variable, loaded from `.env` by the code. The header states the window, the run time, that counts include the owner's own checks, and that cost is estimated at paid prices while the real spend is ₹0.
  - `def proxy_diagnostic_line(headers: Mapping[str, str], peer: str, key: str) -> str` in `support/obs/diagnostic.py`: `xff_entries=N cf_connecting_ip=yes|no true_client_ip=yes|no x_real_ip=yes|no forwarded=yes|no xff=[p1,p2,…] cf=p|- peer=p`, each `p` the first 8 hex characters of `hash_ip(value, key)`.
  - `python -m support.obs.hash_prefix`: asks for the key with `getpass` (not echoed, not stored) and an address, prints its 8-character prefix.

- [ ] **Step 1: Write the failing tests:**
  - `test_report_is_read_only`: the report's connection refuses an `INSERT` (`psycopg.errors.ReadOnlySqlTransaction`).
  - `test_report_prints_n_beside_every_percentile`: every line with `p50` also has `n=`; a model with 3 calls shows "weak evidence".
  - `test_report_prints_tokens_only_for_an_unpriced_model`.
  - `test_diagnostic_line_has_no_raw_address`: for headers with `X-Forwarded-For: 203.0.113.7, 198.51.100.2` and `CF-Connecting-IP: 203.0.113.7`, the line contains neither address and has `xff_entries=2`, `cf_connecting_ip=yes`, and the expected prefixes.
  - `test_diagnostic_is_off_by_default`: `new_session` with the setting unset logs no `proxy diagnostic` line (caplog).
  - `test_diagnostic_on_logs_one_line_and_changes_nothing`: with it on, one line is logged, and the stored `ip_hash` equals the one with it off.
- [ ] **Step 2:** Run `uv run pytest tests/obs tests/api/test_proxy_diagnostic.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement. Then Expected: PASS; full suite, ruff, format, pyright clean.
- [ ] **Step 4: Commit** (owner's yes). Then, each with its own separate yes when this step is reached: push the branch; merge to `main`; push `main`, which deploys to Render and Vercel. The diagnostic needs to be on Render to be switched on; with the setting unset, the deploy changes nothing visible.

### Task 4: CHECKPOINT A — run it live, report, stop

- [ ] **Step 1 (owner):** Add `REPORT_DATABASE_URL=<the Neon connection string>` to `.env`. Say "done" only.
- [ ] **Step 2:** Run `uv run python -m support.obs.report --days 30` (and `--days 7`). Keep the output in the ledger.
- [ ] **Step 3 (owner, the diagnostic window, one hour at most):** set `PROXY_DIAGNOSTIC=1` in Render and redeploy. Then:
  - open the live demo and start one session from your own browser, on IPv4 and, if you can, IPv6;
  - Claude sends one `POST /api/sessions` with forged `X-Forwarded-For: 192.0.2.1` and `CF-Connecting-IP: 192.0.2.2` (documentation addresses);
  - copy the `proxy diagnostic` lines from Render's logs into the chat (they hold only counts, flags and prefixes);
  - run `python -m support.obs.hash_prefix` for your own addresses and for 192.0.2.1 and 192.0.2.2, and paste the prefixes;
  - remove `PROXY_DIAGNOSTIC` in Render and redeploy. Window closed.
- [ ] **Step 4:** Write `docs/m9-checkpoint-a.md`: what the report measured (with n and the run date), which position or header is the visitor, whether forged headers pass through, and what that means for the per-IP caps. No number appears that the report didn't print.
- [ ] **Step 5: STOP.** Report the findings to the owner. Commit the findings note (owner's yes). Task 5 starts only on the owner's yes; the owner may also end M9 here.

---

## B: the request log and the metrics page (Tasks 5–10)

### Task 5: The `log.requests` table and its retention

**Files:**
- Create: `backend/src/support/db/migrations/009_requests.sql`, `backend/src/support/obs/requests.py`
- Modify: `backend/src/support/api/app.py` (the lifespan prunes at every startup)
- Test: `backend/tests/obs/test_requests_table.py`, `backend/tests/db/test_migrate.py`, `backend/tests/db/test_reset.py`

**Interfaces:**
- `log.requests`: `id bigint identity PK`, `created_at timestamptz NOT NULL DEFAULT now()`, `method text NOT NULL`, `route text NOT NULL`, `status smallint NOT NULL`, `duration_ms double precision NOT NULL CHECK (>= 0)`, `cap text CHECK (cap IN ('session','ip','total'))`, `outcome text`; an index on `created_at`. No address, hash, token, body or email column.
- Produces: `RETENTION_DAYS = 30` · `@dataclass(frozen=True) class RequestRow: method: str; route: str; status: int; duration_ms: float; cap: str | None; outcome: str | None` · `def record_request(conn, row: RequestRow) -> None` · `def prune_requests(conn, days: int = RETENTION_DAYS) -> int`.

- [ ] **Step 1: Write the failing tests:** `test_migration_009_creates_log_requests`; `test_prune_deletes_rows_older_than_30_days` (rows at 31 and 29 days → one deleted, returns 1); `test_reset_keeps_log_requests`; `test_startup_prunes_old_requests` (a 31-day-old row is gone after the app starts).
- [ ] **Step 2:** Run them. Expected: FAIL. **Step 3:** Implement. **Step 4:** Expected: PASS; regenerate nothing (no API change yet).
- [ ] **Step 5: Commit** (owner's yes).

### Task 6: The middleware, the route signals and the measured overhead

**Files:**
- Create: `backend/src/support/obs/middleware.py`, `backend/src/support/obs/writer.py`, `backend/scripts/bench_request_log.py`
- Modify: `backend/src/support/api/app.py` (add the middleware outermost), `backend/src/support/api/customer.py` (`request.state.cap` before both 429s; `request.state.outcome` in chat), `backend/src/support/api/settings.py` (`request_log: bool`, from `REQUEST_LOG`, default on, for the overhead comparison), `.env.example`, `render.yaml`
- Test: `backend/tests/obs/test_middleware.py`

**Interfaces:**
- Consumes: `record_request`, `RequestRow` (Task 5).
- Produces:
  - `class RequestLog` (pure ASGI): times from the first ASGI event to the final body message, then calls `writer.submit(row)`. It skips `OPTIONS`, `/api/health` and requests with no matched route. `route` is the matched route's template as OpenAPI lists it (for example `/api/staff/conversations/{conversation_id}`).
  - `class RequestLogWriter` in `support/obs/writer.py`: `QUEUE_MAX = 1000`, `BATCH_MAX = 100`, `IDLE_CLOSE_S = 30`, `FLUSH_LIMIT_S = 2.0`; `submit(row) -> bool` (never blocks; `False` and `dropped += 1` when full); `start()`, `stop()` (flush up to `FLUSH_LIMIT_S`); one daemon thread; the connection is opened on demand with a 5 s connect timeout and closed after `IDLE_CLOSE_S` idle. An insert error drops that batch and logs `request log write failed: <ClassName>`; drops are logged as `request log dropped N rows` at most once a minute. The app's lifespan starts and stops it.

- [ ] **Step 1: Write the failing tests:**
  - `test_one_row_per_request_with_route_status_and_duration`.
  - `test_route_is_recorded_as_its_template`: two transcripts → two rows with the same `route`.
  - `test_health_options_and_unmatched_paths_write_nothing`.
  - `test_cap_hit_is_recorded_from_the_route`: a session over the IP cap → a 429 row with `cap == "ip"`; a message over the total cap → `cap == "total"`.
  - `test_chat_outcome_is_recorded`: a scripted provider failure answers 200, and its row has `outcome == "provider_error"`.
  - `test_failed_log_write_never_fails_the_request`: the writer's insert raising `psycopg.OperationalError` → the response is the normal 200, caplog has `request log write failed: OperationalError` and nothing else about the request, and the next batch is still written.
  - `test_full_queue_drops_rows_without_blocking`: a writer whose insert is held, `QUEUE_MAX = 3` → 10 requests all answer 200, none waits on the writer, `dropped == 7` (or more, if the writer had taken a batch).
  - `test_one_writer_thread_and_at_most_one_connection`: 50 concurrent requests with the insert held → one writer thread alive, and the writer's connection factory called at most once.
  - `test_shutdown_flushes_queued_rows_within_the_limit`: rows queued at shutdown are written; a held insert doesn't keep shutdown past `FLUSH_LIMIT_S`.
  - `test_request_log_off_writes_nothing`.
- [ ] **Step 2:** Run `uv run pytest tests/obs/test_middleware.py -q`. Expected: FAIL. **Step 3:** Implement. **Step 4:** Expected: PASS; full suite, ruff, format, pyright clean.
- [ ] **Step 5: Measure the overhead (local).** `bench_request_log.py` runs 300 `GET /api/customers` against a local uvicorn with `REQUEST_LOG` on and 300 with it off, alternating blocks, through one reused `httpx.Client` (keep-alive, Review Focus 2), and prints n, p50 and p95 for each arm plus the write's own duration. Record the output in the ledger. If the "on" arm's p95 is more than 5 ms above "off", stop and rule before going on.
- [ ] **Step 6: Commit** (owner's yes).

### Task 7: The staff metrics route

**Files:**
- Modify: `backend/src/support/obs/metrics.py` (`requests_by_route(conn, days) -> list[RouteStats]`, `cap_hits(conn, days) -> dict[str, int]`, `outcomes(conn, days) -> dict[str, int]`), `backend/src/support/api/staff.py` (`GET /staff/metrics?days=7|30`), `backend/src/support/api/models.py` (`Metrics` and its parts), `frontend/openapi.json`, `frontend/src/api/schema.d.ts` (regenerated)
- Test: `backend/tests/obs/test_metrics.py`, `backend/tests/api/test_staff_metrics.py`

**Interfaces:**
- `GET /api/staff/metrics?days=7` returns `Metrics`: `window_days`, `generated_at`, `traffic`, `ip_spread`, `turn_latency`, `llm` (each with its `Stat` and `CostEstimate`), `tools`, `requests` (per route: n, p50, p95, evidence, 4xx, 5xx), `cap_hits`, `outcomes`, `price_note` (the sources and dates). Every `Stat` carries `n` and `evidence`.
- It sits on the staff router, so the router-wide guard covers it (D22); `test_staff_guard.py` picks it up from the OpenAPI contract.

- [ ] **Step 1: Write the failing tests:** `test_requests_by_route_reports_n_and_error_counts`; `test_metrics_needs_a_staff_token` (401 without one); `test_metrics_days_must_be_7_or_30` (422 for 10); `test_metrics_shows_n_and_evidence_everywhere` (walk the JSON: every object with `p50` has `n` and `evidence`); `test_metrics_hold_no_hash_or_address` (the JSON has no 64-hex string and no `ip_hash` key).
- [ ] **Step 2–4:** FAIL, implement, PASS; regenerate the contract; full suite clean.
- [ ] **Step 5: Commit** (owner's yes).

### Task 8: The metrics page

**Files:**
- Create: `frontend/src/pages/Metrics.tsx`
- Modify: `frontend/src/pages/Staff.tsx` (a "Metrics" tab and route `/staff/metrics`), `frontend/src/index.css`

- [ ] **Step 1:** A page of tables, no charts: a 7/30-day switch; traffic per day; LLM per provider and model (calls, p50/p95 latency with n, errors, tokens, estimated cost or "tokens only"); requests per route (n, p50/p95, 4xx, 5xx); cap hits; chat outcomes; IP spread; the price sources and dates under the cost column. Every percentile cell shows n, and "weak evidence" or "no data" where it applies. The page says the real spend is ₹0.
- [ ] **Step 2:** `npm run typecheck`, `npm run lint`, the build. Then the owner's local check in the Browser pane, signed in: the page loads, both windows switch, a small sample shows "weak evidence".
- [ ] **Step 3: Commit** (owner's yes).

### Task 9: Deploy and live checks

- [ ] **Step 1:** Push (yes), CI, merge to `main` (yes). Render applies migration 009 at startup.
- [ ] **Step 2: Live checks:** `GET /api/staff/metrics` without a token is 401; the owner, signed in, opens `/staff/metrics`; after a few chat turns, rows appear with the right routes; health polls and preflights don't.
- [ ] **Step 3 (optional, owner's choice):** the live overhead: one window with `REQUEST_LOG=0` and one with it on, the same benchmark against the live API, 100 requests each. Two redeploys, each reseeding. Skip it and the README says the overhead was measured locally only.

### Task 10: README, final review and close

- [ ] **Step 1:** README: an Observability section (what is measured, the small-sample rule, the privacy rules, the 30-day retention, how cost is estimated and that the real spend is ₹0); Checkpoint A's proxy finding; the per-IP limitation updated to what was proven; D23 in the decisions table; `check_readme_links.py` passes. Only numbers from a dated report run.
- [ ] **Step 2:** The final review by a fresh reviewer on Opus over M9's commits, with this Review Focus. Critical or Important findings get one TDD fix pass, each fix with the owner's yes.
- [ ] **Step 3:** Draft the context.md §10 update for approval.
- [ ] **Step 4: Commit and push** (separate yeses); check CI.

---

## Out of scope

Rate limiting or any change to the caps (the next milestone); OpenTelemetry, Prometheus, Grafana, Langfuse, Sentry; alerts and paging; distributed tracing; charts and live updates; frontend web vitals; a log pipeline or long-term raw logs; retention for the other log tables; anything under `evals/`, the agents, the prompts or the tools.

## Time-box

Two weeks at most from the plan commit, as a cap, not a target. Checkpoint A (Tasks 1–4) is expected to take 3–4 working days. If B isn't finished by the cap, stop, ship what is committed, and record what was left.
