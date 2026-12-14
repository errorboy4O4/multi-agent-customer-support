# M8: Staff Sign-in with Google and an Allowlist, Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Status: decisions chosen by the owner (14 Dec 2026); the plan awaits the owner's approval.** No code, account, deploy or commit happens before that.

**Goal:** Only staff on an email allowlist, signed in with Google, can reach `/staff` and the `/api/staff/*` routes, and every refund decision records who made it.

**Architecture:** The browser gets a Google ID token from Google Identity Services and sends it once to `POST /api/staff/login`. The backend verifies the token itself (signature against Google's published keys, audience, issuer, expiry, verified email), checks the allowlist, and returns its own random staff token, stored only as a hash with an 8-hour expiry. Every staff route requires that token in an `X-Staff-Token` header and re-checks the allowlist; approve and reject write the staff email to `refund_requests.decided_by`.

**Tech Stack:** As built (Python 3.12 with uv, FastAPI, psycopg, React 19, Vite, TypeScript 5.9). New: PyJWT with its crypto extra (backend); Google Identity Services loaded as a script tag (frontend, no new package); a Google Cloud OAuth client (free).

**Spec:** this plan's "Decisions" section (the owner's eight choices, 14 Dec 2026), recorded as D22 in `docs/decisions.md` with the plan commit; D11 (header tokens, no cookies; the README limitation this milestone removes); D13 (demo deploy); `context.md` §8 (keys and validation) and §9 (the system-design phase).

---

## Decisions (owner, 14 Dec 2026: the recommendation on all eight)

| # | Question | Chosen | Rejected |
|---|---|---|---|
| 1 | The recruiter demo of `/staff` | **Staff-only.** The README gets a short GIF of the approval flow. | B: visitors approve their own chat's requests as a "demo approver"; C: staff pages public to read, actions signed in |
| 2 | The flow | **Google ID token, verified by the backend, then our own staff session** | Verify Google's token on every request (1 h expiry, no revocation); a managed auth service (new vendor); the server-side code flow with cookies (client secret; cross-site cookies between Vercel and Render) |
| 3 | Where the allowlist lives | **`STAFF_EMAILS` environment variable**; a change needs a redeploy | A database table with no admin screen |
| 4 | What is matched | **The verified email**, case- and space-insensitive | Also pin Google's `sub` at first sign-in |
| 5 | The staff session | **8 hours, in a new `auth` schema** that the demo reseed doesn't truncate | A shorter lifetime |
| 6 | Token verification | **PyJWT with Google's published keys** | Google's `google-auth` library |
| 7 | The frontend | **Google's script loaded directly** | The `@react-oauth/google` package |
| 8 | The audit column | **`store.refund_requests.decided_by`** | No audit |

**D22, appended to `docs/decisions.md` with the plan commit (your yes):**

> ## D22. Staff sign-in: Google ID token, an email allowlist and our own staff session (decided 14 Dec 2026, M8 plan)
>
> - `/staff` and every `/api/staff/*` route except `POST /api/staff/login` need a staff token. The backend verifies Google's ID token itself (signature, `aud`, `iss`, `exp` with 60 s leeway, `email_verified`), checks `STAFF_EMAILS`, and issues a random 8-hour staff token stored only as its SHA-256 hash in `auth.staff_sessions`. Each request re-checks the allowlist, so removing an email signs that person out.
> - The token travels in an `X-Staff-Token` header, as D11's customer token does: no cookies, and a script on another site can't attach it.
> - Approve and reject record the staff email in `store.refund_requests.decided_by`.
> - The public demo no longer lets visitors approve refunds; the README shows the flow as a GIF.
> - Customers still use D11's "continue as" picker; this is staff sign-in only.
> - Options considered: the table in the M8 plan's Decisions section.

---

## Global Constraints

- ₹0: Google sign-in and the OAuth client are free; no paid service is added.
- The owner creates the Google Cloud project and client, and pastes every value into Render, Vercel and `.env` themself. Claude never reads `.env`, and never prints a token, the allowlist's emails or a key.
- The Google client ID is public (it ships in the frontend bundle); the client secret is never created or used.
- Never log or return a Google ID token or a staff token; store staff tokens only as SHA-256 hex.
- The allowlist is checked on the server only. The frontend never decides who is staff.
- No new frontend package. One new backend dependency: `pyjwt[crypto]`, pinned by `uv.lock`.
- Every commit and every push needs its own yes; CI is checked after each push.
- The eval path is frozen: nothing under `evals/`, `agents/`, the prompts or the tools changes.

## Review Focus

1. **Two tokens in one tab.** A staff 401 must not end the customer's chat session, and a customer 401 (a reseed) must not sign staff out. Pinned by the client.ts split in Task 4 and live check 4-D.
2. **Google's key endpoint unreachable or slow on a cold start.** Login answers 503 with `GOOGLE_UNAVAILABLE`, not 401, 403 or 500. Pinned by `test_login_when_google_keys_are_unreachable_is_503` (Task 2) and `test_key_fetch_failure_is_keys_unavailable` (Task 1).
3. **An allowlist edited by hand in Render** (capitals, spaces, an empty entry, an email removed). Matching ignores case and spaces; a removed email is signed out on its next request. Pinned by `test_allowlist_ignores_case_and_spaces` and `test_removed_from_allowlist_is_signed_out` (Task 2).
4. **An ID token from another site's Google client**, or a token with `alg: none`. Refused with 401. Pinned by `test_wrong_audience_is_refused` and `test_unsigned_token_is_refused` (Task 1).
5. **A browser that blocks Google's sign-in** (Brave shields, FedCM or third-party sign-in turned off, the script blocked). The page says what happened instead of staying blank. Pinned by the 10-second load message in Task 4 and live check 5-F.

---

## Tasks

### Task 0: Google Cloud setup and the plan commit (owner)

- [ ] **Step 1 (owner):** In Google Cloud Console (labels move; follow the current UI): create a project; Google Auth Platform → Branding (app name "Neel Dhaga staff", support email); Audience: External, publishing status **Testing**, add each staff email as a test user; Data access: `openid`, `email`, `profile` only; Clients → Create client → Web application, Authorized JavaScript origins `http://localhost`, `http://localhost:5173`. No redirect URI. Copy the Client ID only.
- [ ] **Step 2 (owner):** Put `GOOGLE_CLIENT_ID` and `STAFF_EMAILS` (comma-separated) in the repo-root `.env`, and `VITE_GOOGLE_CLIENT_ID` in `frontend/.env.local` (git-ignored by `*.local`). Tell Claude only "done".
- [ ] **Step 3: Commit** (your yes): this plan and D22. Push (your yes).

### Task 1: Verifying Google's ID token

**Files:**
- Create: `backend/src/support/auth/__init__.py`, `backend/src/support/auth/google.py`
- Modify: `backend/pyproject.toml` and `uv.lock` (`uv add "pyjwt[crypto]"`)
- Test: `backend/tests/auth/test_google.py`, `backend/tests/google_keys.py` (test helper, beside `fakes.py`)

**Interfaces:**
- Produces, in `support.auth.google`:
  - `GOOGLE_CERTS_URL = "https://www.googleapis.com/oauth2/v3/certs"`, `GOOGLE_ISSUERS = ("accounts.google.com", "https://accounts.google.com")`, `LEEWAY_S = 60`
  - `class TokenError(Exception)`: the token can't be trusted (→ 401)
  - `class KeysUnavailable(Exception)`: Google's keys couldn't be fetched (→ 503)
  - `@dataclass(frozen=True) class GoogleIdentity: email: str; email_verified: bool; sub: str`
  - `KeyLookup = Callable[[str], Any]`: given the raw token, returns its public key
  - `def google_keys() -> KeyLookup`: a `jwt.PyJWKClient(GOOGLE_CERTS_URL, cache_keys=True, timeout=5)` wrapped so `PyJWKClientConnectionError` raises `KeysUnavailable` and any other `PyJWKClientError` (an unknown `kid`) raises `TokenError`
  - `def verify_id_token(token: str, *, client_id: str, key_for: KeyLookup) -> GoogleIdentity`
- Produces, in `tests/google_keys.py`: `TEST_CLIENT_ID = "test-client.apps.googleusercontent.com"`; `class FakeGoogleKeys` (not `Test...`, so pytest doesn't try to collect it) (an RSA key pair made once per session) with `lookup(token) -> public key` and `token(email="staff@example.com", *, email_verified=True, aud=TEST_CLIENT_ID, iss="https://accounts.google.com", exp_in=3600, sub="1001", key=None) -> str` (RS256, with a `kid` header).

- [ ] **Step 1: Write the failing tests** in `tests/auth/test_google.py`:
  - `test_valid_token_gives_the_identity`: `verify_id_token(keys.token(), client_id=TEST_CLIENT_ID, key_for=keys.lookup) == GoogleIdentity("staff@example.com", True, "1001")`
  - `test_wrong_audience_is_refused`: `aud="someone-else.apps.googleusercontent.com"` → `TokenError`
  - `test_both_google_issuers_pass` (parametrised over `GOOGLE_ISSUERS`) and `test_wrong_issuer_is_refused` (`iss="https://evil.example"` → `TokenError`)
  - `test_expiry_has_60_seconds_of_leeway`: `exp_in=-30` passes, `exp_in=-120` → `TokenError`
  - `test_signature_from_another_key_is_refused`: signed with a second key pair → `TokenError`
  - `test_unsigned_token_is_refused`: a token encoded with `algorithm="none"` → `TokenError`
  - `test_missing_email_or_sub_is_refused` (parametrised) → `TokenError`
  - `test_garbage_is_refused`: `"not-a-jwt"` → `TokenError`
  - `test_key_fetch_failure_is_keys_unavailable`: a `KeyLookup` that raises `KeysUnavailable` → it propagates unchanged
- [ ] **Step 2: Run** from `backend/`: `uv run pytest tests/auth -q`. Expected: FAIL, `ModuleNotFoundError: support.auth`.
- [ ] **Step 3: Implement** `verify_id_token` with `jwt.decode(token, key, algorithms=["RS256"], audience=client_id, issuer=list(GOOGLE_ISSUERS), leeway=LEEWAY_S, options={"require": ["exp", "iat", "iss", "aud", "sub", "email"]})`; every `jwt.PyJWTError` becomes `TokenError` (never with the token in the message). `email_verified` is returned as given, not enforced here.
- [ ] **Step 4: Run** `uv run pytest tests/auth -q`, then `uv run ruff check . ../evals`, `uv run ruff format --check . ../evals`, `uv run pyright`. Expected: all pass.
- [ ] **Step 5: Commit** (your yes): `feat(auth): verify Google ID tokens with Google's published keys (M8 Task 1)`.

### Task 2: Staff sessions, the allowlist and the sign-in routes

**Files:**
- Create: `backend/src/support/db/migrations/008_staff_auth.sql`, `backend/src/support/auth/staff.py`, `backend/src/support/api/staff_auth.py`
- Modify: `backend/src/support/api/settings.py`, `deps.py`, `models.py`, `app.py` (include the router; `create_app(settings, client, *, google_keys: KeyLookup | None = None)`, defaulting to `google.google_keys()`, kept on `app.state.google_keys`), `main.py`, `openapi.py` (placeholders for the new settings), `.env.example`, `render.yaml` (`GOOGLE_CLIENT_ID` and `STAFF_EMAILS`, both `sync: false`)
- Test: `backend/tests/api/test_staff_auth.py`, `tests/api/test_settings.py`, `tests/db/test_migrate.py`, `tests/db/test_reset.py`, `tests/api/api_helpers.py`, `tests/api/conftest.py`

**Interfaces:**
- Consumes: Task 1's `verify_id_token`, `KeyLookup`, `TokenError`, `KeysUnavailable`, and the test helper's `FakeGoogleKeys`, `TEST_CLIENT_ID`.
- Produces:
  - Migration 008: `CREATE SCHEMA auth`; `auth.staff_sessions (token_hash text PRIMARY KEY, email text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL DEFAULT now() + interval '8 hours')`; `ALTER TABLE store.refund_requests ADD COLUMN decided_by text` (nullable: the seed's decided rows predate sign-in).
  - `support.auth.staff`: `parse_allowlist(raw: str) -> frozenset[str]` (split on commas, strip, lowercase, drop empties); `is_staff(email: str, allowlist: frozenset[str]) -> bool`; `start_staff_session(conn, email: str) -> str` (deletes expired rows, then inserts `secrets.token_urlsafe(32)`'s SHA-256 hex; returns the raw token); `staff_session_email(conn, token: str) -> str | None` (only where `expires_at > now()`); `end_staff_session(conn, token: str) -> None`.
  - `ApiSettings` gains `google_client_id: str` and `staff_emails: frozenset[str]` (required). `load_api_settings` raises `ConfigError("GOOGLE_CLIENT_ID is not set: add it to .env (see .env.example)")` and `ConfigError("STAFF_EMAILS must list at least one staff email (see .env.example)")`.
  - `deps.py`: `require_staff(conn: Conn, settings: Settings, x_staff_token: Header | None) -> str` (the email). Missing, unknown or expired token → 401 `STAFF_SIGNED_OUT = "Sign in as staff to continue."`; an email no longer allowlisted → the session is deleted, then 401. `StaffEmail = Annotated[str, Depends(require_staff)]`.
  - `api/staff_auth.py`: `router = APIRouter(prefix="/staff")` with `POST /login` (body `StaffLogin(credential: str = Field(min_length=1, max_length=4096))`, response `StaffSession(token: str, email: str)`), `GET /me` → `StaffMe(email: str)`, `POST /logout` → `StaffMe` (both take `StaffEmail`). Login errors: invalid token → 401 `NOT_A_GOOGLE_TOKEN = "Google sign-in didn't work. Try again."`; unverified or not allowlisted → 403 `NOT_STAFF = "This Google account isn't on the staff list."`; `KeysUnavailable` → 503 `GOOGLE_UNAVAILABLE = "Google sign-in can't be checked right now. Try again in a minute."`.
  - Test helpers: `settings_for(..., client_id=TEST_CLIENT_ID, staff=frozenset({"staff@example.com"}))`; a session-scoped `google` fixture (a `FakeGoogleKeys`); the `api` fixture passes `google_keys=google.lookup`; `staff_login(api, google, email="staff@example.com") -> dict[str, str]` returns `{"X-Staff-Token": token}`.

- [ ] **Step 1: Write the failing tests:**
  - `tests/db/test_migrate.py::test_migration_008_adds_staff_sessions_and_decided_by` (the table, its columns, the nullable column)
  - `tests/db/test_reset.py::test_reset_keeps_staff_sessions`: a row in `auth.staff_sessions` survives `reset_store`
  - `tests/api/test_settings.py`: `test_allowlist_ignores_case_and_spaces` (`parse_allowlist(" Staff@Example.com , ,b@x.in ") == frozenset({"staff@example.com", "b@x.in"})`), `test_google_client_id_is_required`, `test_staff_emails_are_required` (unset, and `" , "`); existing settings tests get the two new variables
  - `tests/api/test_staff_auth.py`:
    - `test_login_with_an_allowlisted_account_gives_a_staff_token`: 200 with the email; the database has a row whose `token_hash` is the token's SHA-256 hex, and no row holds the raw token
    - `test_login_matches_the_allowlist_ignoring_case`: token email `"Staff@Example.COM"` → 200
    - `test_login_with_another_google_account_is_403`: `NOT_STAFF`, no row written
    - `test_login_with_an_unverified_email_is_403`
    - `test_login_with_a_token_for_another_client_is_401`: `NOT_A_GOOGLE_TOKEN`
    - `test_login_when_google_keys_are_unreachable_is_503`: an app whose lookup raises `KeysUnavailable` → `GOOGLE_UNAVAILABLE`
    - `test_login_credential_over_4096_characters_is_422`
    - `test_me_returns_the_signed_in_email`
    - `test_logout_ends_the_session`: after logout, `/me` → 401 `STAFF_SIGNED_OUT`
    - `test_expired_staff_session_is_401`: after `UPDATE auth.staff_sessions SET expires_at = now() - interval '1 second'`
    - `test_removed_from_allowlist_is_signed_out`: a second app on the same database with `staff=frozenset({"other@example.com"})` → `/me` 401, and the row is gone
    - `test_customer_token_is_not_a_staff_token`: a customer session token in `X-Staff-Token` → 401
- [ ] **Step 2: Run** `uv run pytest tests/api/test_staff_auth.py tests/api/test_settings.py tests/db/test_migrate.py tests/db/test_reset.py -q` (Docker's Postgres up). Expected: FAIL (no migration, no routes).
- [ ] **Step 3: Implement** the Interfaces above. `.env.example` gets both names with comments and no values; `render.yaml` gets both keys with `sync: false`.
- [ ] **Step 4: Run** the whole backend suite (`uv run pytest -q`), ruff, format and pyright. Expected: all pass.
- [ ] **Step 5: Commit** (your yes): `feat(api): staff sign-in with Google, an email allowlist and 8-hour staff sessions (M8 Task 2)`.

### Task 3: Every staff route guarded, and who decided recorded

**Files:**
- Modify: `backend/src/support/api/staff.py` (`APIRouter(prefix="/staff", dependencies=[Depends(require_staff)])`; the docstring no longer says unprotected; approve and reject take `StaffEmail`; `_REFUNDS` selects `r.decided_by`), `backend/src/support/approvals.py`, `models.py` (`Refund.decided_by: str | None`), `app.py` (CORS `allow_headers=["Content-Type", "X-Session-Token", "X-Staff-Token"]`), `frontend/openapi.json`, `frontend/src/api/schema.d.ts`
- Test: `backend/tests/api/test_staff.py`, `tests/api/test_staff_guard.py`, `tests/test_approvals.py`

**Interfaces:**
- Consumes: Task 2's `require_staff`, `StaffEmail`, `staff_login`.
- Produces: `approve_refund(conn, request_id: int, now: datetime, *, decided_by: str) -> Decision` and `reject_refund(...)` with the same signature; the `UPDATE` sets `decided_by` together with `status` and `decided_at`.

- [ ] **Step 1: Write the failing tests:**
  - `tests/api/test_staff_guard.py::test_every_staff_route_needs_a_staff_token`: walks `api.app.routes`, takes every `APIRoute` whose path starts with `/api/staff` except `/api/staff/login`, fills path parameters with `1`, and asserts 401 for each method with no header, with a customer token as `X-Staff-Token`, and with `"not-a-token"`. It also asserts at least 7 routes were found, so it can't pass empty.
  - `test_cors_preflight_allows_the_staff_header`: `OPTIONS /api/staff/me` with `Origin: http://localhost:5173` and `Access-Control-Request-Headers: x-staff-token` → 200, header allowed
  - `tests/api/test_staff.py`: `test_approve_records_who_decided` and `test_reject_records_who_decided` (the row's `decided_by == "staff@example.com"`, and `GET /api/staff/refunds` shows it); every existing test sends `staff_login(...)` headers
  - `tests/test_approvals.py`: existing calls pass `decided_by="staff@example.com"`; `test_concurrent_approvals_one_payout` unchanged in substance
- [ ] **Step 2: Run** `uv run pytest tests/api/test_staff_guard.py tests/api/test_staff.py tests/test_approvals.py -q`. Expected: FAIL (routes still open; no `decided_by`).
- [ ] **Step 3: Implement**, then regenerate the contract: from `backend/`, `uv run python -m support.api.openapi`; from `frontend/`, `npm run gen:api`.
- [ ] **Step 4: Run** the whole backend suite (including `test_committed_schema_matches_the_app`), ruff, format, pyright; from `frontend/`, `npm run typecheck`. Expected: all pass.
- [ ] **Step 5: Commit** (your yes): `feat(api): every staff route needs a staff token; decisions record who made them (M8 Task 3)`.

### Task 4: The staff sign-in screen

**Files:**
- Create: `frontend/src/components/GoogleSignIn.tsx`, `frontend/src/google.d.ts` (the few `google.accounts.id` types used)
- Modify: `frontend/src/api/client.ts`, `frontend/src/pages/Staff.tsx`, `frontend/vite.config.ts`, `.github/workflows/ci.yml` (build env `VITE_GOOGLE_CLIENT_ID: placeholder.apps.googleusercontent.com`)

**Interfaces:**
- Consumes: Task 2's `/api/staff/login`, `/me`, `/logout`; Task 3's `Refund.decided_by`.
- Produces, in `client.ts`: `staffSession` (`token()`, `email()`, `start(token, email)`, `end()`; sessionStorage keys `nd.staffToken`, `nd.staffEmail`) and `whenStaffSignedOut(handler)`. `request()` sends `X-Staff-Token` on paths starting `/api/staff/` and `X-Session-Token` on the others. A 401 on a staff path ends only the staff session and calls the staff handler; a 401 elsewhere keeps today's behaviour and leaves the staff session alone.

Copy, exactly:
- Heading: "Staff sign-in"
- Body: "Sign in with a Google account on the staff list to approve refunds and read the handoff inbox."
- After a 403: the API's message ("This Google account isn't on the staff list.")
- If Google's script hasn't loaded after 10 s: "Google sign-in didn't load. Check that this browser allows accounts.google.com, then reload."
- After a staff 401: "Your staff session ended. Sign in again."
- Signed in: "Signed in as {email}" and a "Sign out" button
- The refunds table gains a "Decided by" column (empty for seed rows).

- [ ] **Step 1:** `vite.config.ts` refuses a production build without `VITE_GOOGLE_CLIENT_ID` (`VITE_GOOGLE_CLIENT_ID must be set for a production build`), alongside the `VITE_API_URL` check.
- [ ] **Step 2: Verify:** `npm run build` without it exits non-zero with that message; with both set it passes. Then `npm run typecheck` and `npm run lint`.
- [ ] **Step 3:** Implement `client.ts`, `GoogleSignIn` (loads `https://accounts.google.com/gsi/client` once, `initialize({ client_id, callback })`, `renderButton`; the callback posts the credential to `/api/staff/login`) and the `Staff` gate.
- [ ] **Step 4: Verify locally** (Docker Postgres, `uvicorn`, `npm run dev`, your client ID): A, an allowlisted account signs in and sees the lists; B, another Google account sees the 403 message; C, a reload keeps the sign-in, Sign out returns to the sign-in screen; D, two tokens in one tab: with a customer chat open in the same tab's session, Sign out (or deleting the staff row) leaves the chat working, and a store reset sends the chat to the picker while `/staff` stays signed in; E, approving a refund shows your email under "Decided by". You report each result; Claude records them.
- [ ] **Step 5: Commit** (your yes) and push (your yes): `feat(frontend): staff sign-in with Google; the staff token kept apart from the customer's (M8 Task 4)`. CI builds with the placeholder.

### Task 5: Deploy and live checks (owner does the dashboards)

- [ ] **Step 1 (owner):** Google console: add `https://multi-agent-customer-support-sigma.vercel.app` to Authorized JavaScript origins. Render: set `GOOGLE_CLIENT_ID` and `STAFF_EMAILS`. Vercel: set `VITE_GOOGLE_CLIENT_ID`, redeploy. Render redeploys from the pushed `render.yaml`; migration 008 runs on startup.
- [ ] **Step 2: Live checks**, each recorded in the ledger:
  - A: an allowlisted account signs in on the Vercel site (Chrome)
  - B: another Google account sees "This Google account isn't on the staff list."
  - C: `curl -s -o /dev/null -w "%{http_code}" -X POST https://neel-dhaga-api.onrender.com/api/staff/refunds/1/approve` prints `401`
  - D: a reload of `/staff/handoffs` keeps the sign-in; Sign out returns to sign-in
  - E: a refund requested in the chat, approved on `/staff`: "Decided by" shows your email and the payout is recorded
  - F: Edge, Firefox and the phone's browser: sign-in works, or the 10-second message shows (Review Focus 5)
- [ ] **Step 3:** If a check fails: systematic debugging, a fix with its failing test first, each commit and push with your yes.

### Task 6: README, GIF and close

- [ ] **Step 1 (owner):** Record a GIF of 20 s or less, at most 2 MB: a refund request in the chat, then sign-in and Approve on `/staff`, then "Decided by". Save it as `docs/media/staff-approval.gif`. Tell Claude which tool you used if it needs installing (Claude asks before any install).
- [ ] **Step 2:** README: the live-demo line says `/staff` is staff-only and shows the GIF; the money-path diagram's staff box says "staff, signed in with Google"; the "`/staff` is unauthenticated" limitation is replaced by M8's: the staff list changes need a redeploy; staff tokens live in sessionStorage with no Content-Security-Policy yet; the Google app stays in Testing mode (test users only, up to 100). The decisions table gains D22. `check_readme_links.py` passes.
- [ ] **Step 3:** A final review by a fresh reviewer on Opus over M8's commits, with this Review Focus. Critical or Important findings get one TDD fix pass, each fix with your yes.
- [ ] **Step 4:** Draft the context.md §10 update for your approval.
- [ ] **Step 5: Commit** and push (separate yeses); check CI.
