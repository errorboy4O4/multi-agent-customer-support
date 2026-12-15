# M10 Task group 1: the visitor's address for the per-IP caps (D24) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the per-IP caps count the visitor's own address (Cloudflare's `CF-Connecting-IP`, IPv6 grouped by /64), never a value the visitor can choose, and prove it live in one diagnostic window of 15 minutes or less.

**Architecture:** One pure function, `visitor_address()` in `support/api/address.py`, decides the address to hash and says where it came from (`cf`, `hops` or `unidentified`). `new_session` calls it in place of `client_address()`. A strict setting, `TRUST_CF_CONNECTING_IP`, turns it on; `render.yaml` sets it to 1 for Render only. If the setting is on and the header is missing or invalid, every such visitor shares one fixed "unidentified" count. That is the fail-closed fallback; X-Forwarded-For and the peer are not used.

**Tech Stack:** Python 3.12 standard `ipaddress`, Starlette `Headers`, pytest. No new package, vendor or account.

**Spec:** D24 in `docs/decisions.md` (this plan's Task 0) and the checkpoint A evidence in `docs/m9-checkpoint-a.md` (also Task 0).

## Evidence this plan relies on (measured; nothing else is assumed)

- 15 Dec 2026, two real sessions (laptop and phone) with `PROXY_DIAGNOSTIC=1`: `xff` had 3 entries; `cf` equalled `xff[0]`; `chosen` (TRUSTED_PROXY_HOPS=1) was `xff[-1]`, an infrastructure hop. So today's per-IP caps count a proxy address.
- A client-sent `CF-Connecting-IP` is refused by Cloudflare (403, error code 1000) and never reaches uvicorn. Measured twice on 15 Dec 2026.
- `peer` (`request.client.host`) equalled `xff[0]`: uvicorn 0.56.0 overwrites it with the *leftmost* X-Forwarded-For entry, which the visitor can choose (address.py's own docstring, M7 Task 3).
- Not yet measured: that `cf` equals the visitor's address at that moment (the owner's check came 4 hours later and did not match). Task 5 measures it.

## Muse's check: is the old fallback spoofable? (answered here, as asked)

With the setting on and `CF-Connecting-IP` missing or invalid, falling back to `client_address(xff, peer, 1)`:

- **`xff[-1]` is not chosen by the client:** Render's proxy appends it to the right of anything the visitor sends. M7 checked live that forged entries don't change it.
- **But it's still the wrong fallback:**
  - It's an infrastructure hop, shared by unrelated visitors, and it differed between two sessions. A visitor on that path might land in several counts without forging anything.
  - When `X-Forwarded-For` is missing or has fewer entries than the hops, `client_address` returns `peer`. Behind Render, `peer` is the leftmost entry, which the visitor *can* choose.
  - A missing header means the request took a path we have never measured.
- **Ruling (recommended to the owner):** fail closed. Every such visitor gets one shared count, `hash_ip("unidentified", key)`, and a WARNING line with no address. If Cloudflare ever stopped sending the header, all demo visitors would share 40 messages and 20 sessions a day until someone noticed. That is visible and bounded, and nobody can dodge it. `"unidentified"` can never parse as an IP address, so it can't collide with a real one.

## Global Constraints

- Never log, print or store a raw IP address, token, message text or staff email (D13, D22, D23). Log lines carry the source name only (`cf`, `hops`, `unidentified`); the diagnostic carries 8-character keyed-hash prefixes.
- `TRUST_CF_CONNECTING_IP`: unset or `0` means off, `1` means on, anything else raises `ConfigError("TRUST_CF_CONNECTING_IP must be 0 or 1")`. Off by default and in every test except those that set it.
- With the setting off, behaviour is exactly today's: `client_address(xff, peer, trusted_hops)`, unchanged and unnormalised. Local runs and the existing tests stay as they are.
- IPv6 keys are the /64 network in `ipaddress`'s compressed form, e.g. `2001:db8:1:2::/64`. IPv4-mapped IPv6 becomes plain IPv4. IPv4 stays as it is.
- Cap numbers don't change (Caps: 20/40/120 messages, 20/300 sessions). Rate-limiting changes beyond identity are later M10 tasks, planned separately.
- Every commit, push and merge needs the owner's own yes. Every commit ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- `PROXY_DIAGNOSTIC` stays out of `render.yaml`. The owner sets and deletes it in the dashboard.

## Review Focus

1. Setting on, header missing, empty, a list (`"a, b"`), sent twice, or not an address: always `unidentified`. Never X-Forwarded-For, never `peer`.
2. The same IPv6 /64 written differently (upper case, leading zeros, `::` compression, another host part) gives one key.
3. No log line, neither the WARNING nor the diagnostic, contains the address or the header's value.
4. A typo such as `TRUST_CF_CONNECTING_IP=true` stops startup with a ConfigError; it is never silently off.
5. The message caps reuse the `ip_hash` stored at session creation, so the session caps and the message caps count the same key.

---

### Task 0: Docs: checkpoint A note, D24, this plan

**Files:**
- Create: `docs/m9-checkpoint-a.md` (M9 Task 4 Step 4's findings note)
- Modify: `docs/decisions.md` (append D24 before "## Open items"; D1–D23 untouched)
- Create: this plan

- [ ] **Step 1:** Write `docs/m9-checkpoint-a.md` with only numbers the report or the diagnostic printed. It covers:
  - the live report of 15 Dec 2026 07:58 UTC, with n beside every percentile;
  - that its "distinct hashed addresses" counted proxy hops, not visitors;
  - the two diagnostic lines;
  - Cloudflare refusing a client-set `CF-Connecting-IP`;
  - what stayed unmeasured: `cf` equals the visitor's address at that moment, and where a forged X-Forwarded-For entry lands;
  - the correction that the first window, at 08:03 UTC, never turned the diagnostic on.
- [ ] **Step 2: Check.** Run `git diff --stat main -- docs/decisions.md`. Expected: insertions only, 0 deletions.
- [ ] **Step 3: Commit** (owner's yes): `docs(m10): checkpoint A findings, D24 and the visitor-identity plan (M10 Task 0)`.

### Task 1: `visitor_address()` and the cap key

**Files:**
- Modify: `backend/src/support/api/address.py`
- Test: `backend/tests/api/test_address.py`

**Interfaces:**
- Produces:
  - `UNIDENTIFIED = "unidentified"`;
  - `Source = Literal["cf", "hops", "unidentified"]`;
  - `cap_key(value: str) -> str | None`: the normalised address, or None if `value` isn't exactly one IP address;
  - `visitor_address(headers: Headers, peer: str, *, trust_cf: bool, trusted_hops: int) -> tuple[str, Source]`.
- Consumes: `client_address(forwarded_for, peer, trusted_hops)` (unchanged).

- [ ] **Step 1: Write the failing tests** in `test_address.py`. `h(...)` builds a `starlette.datastructures.Headers` from `raw=[(b"cf-connecting-ip", b"..."), ...]`, so one header can be sent twice.

```python
def test_cf_header_is_the_address_when_trusted() -> None:
    headers = h(cf="203.0.113.7", xff="192.0.2.1, 203.0.113.7, 10.0.0.2")
    assert visitor_address(headers, PEER, trust_cf=True, trusted_hops=1) == ("203.0.113.7", "cf")

def test_cf_header_is_stripped() -> None:
    assert visitor_address(h(cf=" 203.0.113.7 "), PEER, trust_cf=True, trusted_hops=1) == ("203.0.113.7", "cf")

def test_ipv6_is_grouped_by_its_64() -> None:
    a = visitor_address(h(cf="2001:DB8:0001:0002:0:0:0:1"), PEER, trust_cf=True, trusted_hops=1)
    b = visitor_address(h(cf="2001:db8:1:2::abcd"), PEER, trust_cf=True, trusted_hops=1)
    assert a == b == ("2001:db8:1:2::/64", "cf")

def test_ipv4_mapped_ipv6_becomes_ipv4() -> None:
    assert cap_key("::ffff:203.0.113.7") == "203.0.113.7"

@pytest.mark.parametrize("raw", [[], [b""], [b"not-an-ip"], [b"203.0.113.7, 192.0.2.1"],
                                 [b"fe80::1%eth0"], [b"203.0.113.7", b"203.0.113.8"]])
def test_trusted_but_missing_or_invalid_is_unidentified_never_xff_or_peer(raw) -> None:
    headers = h_raw([(b"cf-connecting-ip", v) for v in raw] + [(b"x-forwarded-for", b"192.0.2.1")])
    assert visitor_address(headers, "192.0.2.1", trust_cf=True, trusted_hops=1) == (UNIDENTIFIED, "unidentified")

def test_untrusted_cf_header_is_ignored() -> None:
    headers = h(cf="203.0.113.7", xff="6.6.6.6, 203.0.113.9")
    assert visitor_address(headers, PEER, trust_cf=False, trusted_hops=1) == ("203.0.113.9", "hops")
```

- [ ] **Step 2: Run them to see them fail.** `uv run pytest tests/api/test_address.py -q`. Expected: ImportError for `visitor_address`.
- [ ] **Step 3: Implement** `cap_key` and `visitor_address`:
  - `cap_key` uses `ipaddress.ip_address(value.strip())` and rejects an IPv6 scope id. For IPv6 it applies `.ipv4_mapped` first, then `ip_network(f"{addr}/64", strict=False)`.
  - `visitor_address` reads `headers.getlist("cf-connecting-ip")`. With trust on, the address comes from the header only when there is exactly one value and `cap_key` accepts it; otherwise it is `UNIDENTIFIED`. With trust off, it delegates to `client_address`.
  - Update the module docstring with the D24 reasoning in three lines.
- [ ] **Step 4: Run.** `uv run pytest tests/api/test_address.py -q`. Expected: all pass, the 4 existing tests included.
- [ ] **Step 5: Commit** (owner's yes): `feat(api): the visitor's address from CF-Connecting-IP, IPv6 by /64, fail-closed fallback (M10 Task 1)`.

### Task 2: Wire it in: setting, session route, diagnostic, prefix helper, Render

**Files:**
- Modify:
  - `backend/src/support/api/settings.py`: `trust_cf_connecting_ip: bool = False`, strict parse;
  - `backend/src/support/api/customer.py`: `new_session`;
  - `backend/src/support/obs/diagnostic.py`: add `source=`;
  - `backend/src/support/obs/hash_prefix.py`: print raw and key prefixes;
  - `render.yaml`, `.env.example`.
- Test:
  - `backend/tests/api/test_settings.py`;
  - `backend/tests/api/test_chat.py` (or the file holding the session-route tests);
  - `backend/tests/api/test_proxy_diagnostic.py`;
  - `backend/tests/obs/test_hash_prefix.py` (new);
  - `backend/tests/api/api_helpers.py`: `settings_for(..., trust_cf=False)`.

**Interfaces:**
- Consumes: Task 1's `visitor_address`, `cap_key`, `UNIDENTIFIED`, `Source`.
- Produces:
  - `proxy_diagnostic_line(headers, peer, key, *, chosen_hash: str, source: Source) -> str`. The new field `source=cf|hops|unidentified` goes just before `chosen=`.
  - `hash_prefix` output becomes `address N: raw=<8> key=<8>`. `key` is `prefix(cap_key(address) or address, key)`.

- [ ] **Step 1: Write the failing tests.**
  - Settings: `TRUST_CF_CONNECTING_IP` unset → False; `"1"` → True; `"true"` → `ConfigError` whose message names the variable.
  - Route, with trust on:
    - two sessions with the same `CF-Connecting-IP` and different forged `X-Forwarded-For` store the same `ip_hash`, equal to `hash_ip("203.0.113.7", key)`;
    - a session with no `CF-Connecting-IP` stores `hash_ip("unidentified", key)` and logs one WARNING whose text contains neither the forged XFF value nor the peer.
  - Route, with trust off: existing tests unchanged and passing.
  - Diagnostic: the line contains `source=cf` and still no raw address.
  - `hash_prefix`: for typed `2001:db8:1:2::1`, it prints `raw=` the prefix of that string and `key=` the prefix of `2001:db8:1:2::/64`, and the typed address appears nowhere in the output. It uses monkeypatched `getpass` and `input`.
- [ ] **Step 2: Run them to see them fail.** `uv run pytest tests/api tests/obs -q`. Expected: the new tests fail (missing setting, missing `source`, old helper output); the rest pass.
- [ ] **Step 3: Implement.**
  - `new_session`: `address, source = visitor_address(request.headers, peer, trust_cf=settings.trust_cf_connecting_ip, trusted_hops=settings.trusted_proxy_hops)`. Then `if source == "unidentified": logger.warning("visitor address: CF-Connecting-IP missing or invalid; using the shared unidentified count")`, then pass `source` to the diagnostic.
  - `render.yaml`: add `TRUST_CF_CONNECTING_IP` `"1"` with the comment `Cloudflare sets it and refuses a client-sent one (measured 15 Dec 2026); D24`. Change the `TRUSTED_PROXY_HOPS` comment to say it's unused while that is on.
  - `.env.example`: document the new variable as off for local runs.
- [ ] **Step 4: Run the whole suite, lint and types.** `uv run pytest -q > <workspace>/m10-t2-suite.txt; tail -3`, then `uv run ruff check . && uv run ruff format --check . && uv run pyright`. Expected: everything passes (792 + new), ruff and pyright clean.
- [ ] **Step 5: Commit** (owner's yes): `feat(api): per-IP caps use the visitor address on Render; diagnostic shows its source (M10 Task 2)`.

### Task 3: Final review before anything ships

- [ ] **Step 1:** Run the review package for `main..HEAD` and dispatch one reviewer on Opus. Give it this plan's Review Focus verbatim and point it to the ledger's rulings.
- [ ] **Step 2:** Critical and Important findings: one fix pass, each fix RED then GREEN, then the full suite. Minor findings go to the ledger as deferred.

### Task 4: Ship (each step needs its own yes)

- [ ] **Step 1:** Push `m10-rate-limiting`; check CI through the public API (`actions/runs?head_sha=`). Expected: backend and frontend pass.
- [ ] **Step 2:** Fast-forward main locally, then push main. Expected: CI passes; GitHub deployment "main - neel-dhaga-api" succeeds; Vercel succeeds.
- [ ] **Step 3: Check that it's live.** Expected:
  - `/api/health` returns 200;
  - `/api/staff/refunds` without a token returns 401;
  - one normal demo session from the owner's laptop works.
  - Per-IP counts restart once, because the keys changed. That's expected and noted in the ledger.

### Task 5: One post-fix diagnostic window, 15 minutes or less

Roles: the owner changes Render and hashes addresses (only they hold `IP_HASH_KEY`); Claude sends the forged requests and reads nothing secret.

- [ ] **Step 1: Before opening.**
  - Choose a start time with the owner.
  - The variable's name is checked letter by letter, `PROXY_DIAGNOSTIC`, value `1`. Lesson from 15 Dec: Render's form created literal `Key`/`Value` variables.
- [ ] **Step 2: Open.** The owner adds `PROXY_DIAGNOSTIC=1` and saves. **T0 = the time Render's Events show that deploy as live.** The owner tells Claude T0; Claude replies with the deadline, T0 + 15 min, in IST and UTC.
- [ ] **Step 3: Within T0 + 5 min.**
  - The owner starts one demo session on the laptop, then at once opens https://api4.ipify.org and https://api6.ipify.org. They note both privately; "no IPv6" if api6 fails.
  - Claude sends two forged requests from the same laptop. Bodies are never printed and the temp file is deleted:
    - `curl -4` with `X-Forwarded-For: 192.0.2.1` to `POST /api/sessions` for customer 1;
    - `curl -6` with the same header. This machine reached api6.ipify.org on 15 Dec, so IPv6 is expected to work.
  - Optional, only if done by T0 + 8 min: the same session-and-ipify step on the phone over mobile data.
- [ ] **Step 4: Stop check.** If no `proxy diagnostic` line appears in Render's logs by T0 + 5 min, the owner deletes the variable at once and the window ends with "not measured". A retry needs the owner's new yes.
- [ ] **Step 5: Close. `PROXY_DIAGNOSTIC` is deleted as soon as the lines are copied, and in every case by T0 + 15 min.** Hashing happens after the window, offline, because it needs only the key and the noted addresses. After deletion:
  - Render's redeploy shows live;
  - `/api/health` returns 200;
  - Claude starts no session after deletion, so no new diagnostic line can appear.
- [ ] **Step 6: Hash offline.** The owner runs `uv run python -m support.obs.hash_prefix` and types, in order:
  1. the api4 address;
  2. the api6 address;
  3. `192.0.2.1`.

  They paste the `raw=`/`key=` lines. `192.0.2.1` should give `raw=1c520206`.
- [ ] **Step 7: Judge.**

| Check | Pass | Fail means |
|---|---|---|
| Owner's session | `source=cf`, and `chosen` equals the key prefix of the browser's address (api6's if it has IPv6, else api4's) | the cf premise is wrong: stop and report |
| `curl -4` line | `source=cf`; `cf` = api4's `raw`; `chosen` = api4's `key`; `1c520206` appears only inside `xff` | `chosen` = 1c520206 means it's spoofable: roll back (revert commit, owner's yes) |
| `curl -6` line | `source=cf`; `chosen` = api6's `key` (the /64), even if curl used another temporary address | same as above |
| Forged entry's position | recorded as measured (expected `xff[0]`, with the real entries to its right) | a finding, not a failure |

- [ ] **Step 8:** Record every line, prefix, T0 and deletion time in the ledger.

### Task 6: Write down what was measured

**Files:** `README.md` (replace the line-200 limitation with what Task 5 measured; keep "the total caps bound overall use"), `.env.example` comment, `docs/m9-checkpoint-a.md` (an "after the fix" paragraph).

- [ ] **Step 1:** Edit only with numbers from Task 5. If Task 5 was "not measured", say so.
- [ ] **Step 2: Commit, push, merge and push main**, each with its own yes. Check CI after each push.

## Out of scope

- Other rate-limiting work: new limits, Redis or token buckets, limits on other routes. That's later M10, with its own plan.
- Uvicorn's own `--forwarded-allow-ips` behaviour: `peer` stays as it is, and the new path never reads it.
- Normalising addresses on the `hops` path.
- Rewriting old `ip_hash` rows: rows before the deploy counted proxy hops. The checkpoint note says so, and M9's report isn't changed.
- M9 part B: decided after this.

## Time-box

Tasks 0–2 are about one working day; Tasks 4–6 need one sitting with the owner. If Task 5 fails twice, stop and report. Don't widen the window.
