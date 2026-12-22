# Parked: truthful prompts (version 4)

**State on 22 Dec 2026: parked by the owner. Don't merge this branch as it is.** The prompt changes are done; the eval cycle they need isn't.

- **Applied here:** `orders`, `refunds` and `single` are at version 4 (d9658f0, tag `eval-v3`). The router is unchanged at version 2.
  - Delivery timing: the order tools return no expected delivery date, so the agent says it doesn't have one and never guesses "today" or "soon".
  - Handoff: the agent says the conversation was passed to the support team for review and that no one will reply, like the fixed replies (D28).
- **Not done:** the 6 scored runs that a prompt change needs (D3, D19). There are no version 4 results.
  - Run 1 (`20261222-090434-single`) was stopped by the owner's decision after 16 of 50 tests and 59 requests. It is not a result and must not be quoted.
  - The daily quota allows about one single run and one router run a day, so the cycle takes about 3 days.
- **What's published still describes version 3.** `main`, the live demo and the README's numbers (single 92.6%, router 91.3%) all use the version 3 prompts, from the tag `eval-v2`.
- **So on `main`** the agent can still promise a delivery day or say "a person will take it from here". The README lists the handoff wording as a limitation, but not the delivery promise.

## Checked

- Backend: 858 tests passed, with lint and types clean. One sentence of the timing rule was reworded after that, and only the prompt tests were run again (26 passed).
- Live, before scoring: 7 messages that aren't in the 50 tests. 6 were answered as intended, in English and Hinglish; 1 hit a Gemini server error.
- In the six published version 3 runs, 4 of 6 replies to or-09 ("Mera order ORD-1144 kab tak aayega?") promised delivery today. All 6 passed, because or-09 accepts "aaj". The eval doesn't grade this behaviour, so read those replies by hand.

## To finish

1. Check again that the model is current and the free-tier limits are unchanged (D19), and record it in `evals/model_check/models.md`. The deprecations page listed no shutdown date on 22 Dec 2026; the limits weren't read again.
2. Run 3 single and 3 router runs from a clean worktree at `eval-v3`, against a database whose name ends in `_eval`. Start run 1 again instead of resuming the stopped one.
3. Build the report and compare it with the version 3 numbers. The version 3 runs predate the 30 s model timeout (D26), so the prompts aren't the only difference.
4. If the numbers are worse beyond noise, stop and report. Don't tune the prompts to the score.
5. Add the decision as D29 (the tag and a test comment already use that number), update the README's numbers and limitations, delete this file, and open the PR.
