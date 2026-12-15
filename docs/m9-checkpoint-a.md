# M9 checkpoint A: what the report and the proxy diagnostic showed (15 Dec 2026)

M9 plan Task 4. Every number below was printed by `support.obs.report` or by the proxy diagnostic's log lines; nothing is estimated.

## 1. The live report

Run on 15 Dec 2026 at 07:58 UTC against the live database, for the last 7 days and the last 30 days. Both reports had the same body. It leaves out eval conversations and includes the owner's own checks, which can't be told apart from visitors.

- **Traffic:** 9 conversations and 5 customer messages, all on 14 Dec 2026 (IST).
- **Turn latency** (customer message to last reply): p50 3,495 ms, p95 3,801 ms (n=5, weak evidence); 0 turns with no reply.
- **LLM calls:** 12, all to gemini-3.5-flash-lite, with 0 errors and no Groq calls.
  - Latency p50 995 ms, p95 2,058 ms (n=12, weak evidence).
  - 11,978 input and 1,609 output tokens. Estimated at most $0.0076 at the paid price; actual spend ₹0.
- **Tools:** 4 calls (one each of get_order, check_refund_eligibility, request_refund and create_handoff), 0 errors.
- **Hashed addresses:** 4 distinct across 9 conversations, at most 3 behind one hash. **This is not a visitor count:** section 2 shows these hashes were of an infrastructure address in front of the API.

## 2. The proxy diagnostic

`PROXY_DIAGNOSTIC=1` logged, for each new session, 8-character prefixes of keyed hashes, never an address.

- **The first attempt didn't turn it on.** Render's form created variables literally named `Key` and `Value`. The deploy that went live at 08:03 UTC therefore logged nothing, and Claude's forged `X-Forwarded-For` request at 08:05 UTC left no line.
- **Live from about 09:25 UTC (2:55 PM IST)**, after the variable was corrected. Two sessions:

| Session | `xff` (left to right) | `cf` | `peer` | `chosen` (`TRUSTED_PROXY_HOPS=1`) |
|---|---|---|---|---|
| Laptop, 09:26:35 UTC | 41a201e5, 8fd8f39b, 8ac436b7 | 41a201e5 | 41a201e5 | 8ac436b7 |
| Phone, 09:26:52 UTC | 798414ff, ade69535, d95dc9eb | 798414ff | 798414ff | d95dc9eb |

- `CF-Connecting-IP` reached the app on both sessions and equalled the first X-Forwarded-For entry.
- The per-IP caps hashed the **last** entry, which is an infrastructure hop. **So since M7 the per-IP caps have counted a proxy address, not the visitor.** The total caps were unaffected.
- `peer` equals the first entry because uvicorn 0.56.0 overwrites the socket address with the leftmost X-Forwarded-For entry, which the visitor can choose. So it isn't independent evidence.
- The diagnostic was deleted afterwards, and Render redeployed and ran normally.

## 3. Forged headers, sent to the live API (15 Dec 2026)

| Request | Result |
|---|---|
| `X-Forwarded-For` and `CF-Connecting-IP` both forged | 403 from Cloudflare ("error code: 1000"); never reached the app |
| `CF-Connecting-IP` only | 403 from Cloudflare; never reached the app |
| `X-Forwarded-For: 192.0.2.1` only | 200 from the app; its position in the chain wasn't logged (see section 2) |

## 4. What stayed unmeasured

- **That `cf` was the visitor's own address at that moment.** The owner checked their public addresses about four hours later. The prefixes (laptop 60b953b1, phone 2ba5d1cd) matched neither `cf` value. Home and mobile addresses can change in that time, and api64.ipify.org may return a different address family from the one the browser used. So this neither confirms nor disproves it.
- **Where a forged `X-Forwarded-For` entry lands in the chain.** For reference, `192.0.2.1` hashes to 1c520206.

## 5. What follows

D24 (`docs/decisions.md`) and the plan `docs/superpowers/plans/2026-12-15-m10-visitor-identity.md`:
- the per-IP caps use `CF-Connecting-IP`, with IPv6 grouped by /64;
- a missing or invalid header means one shared count (fail closed);
- one diagnostic window of 15 minutes or less after deploy measures both open points above.

Hashed addresses logged before that deploy are proxy hops and are not rewritten.
