# Hagglebot

A voice marketplace for services. Customers and providers set up a profile, search in both directions, and their
agents haggle over a live phone call, moving on to the next match when there is no deal. People can also haggle over
a single item, with or without an agent of their own. Each person hears the whole haggle and can coach their own agent privately. Entry for Track 1 of the Twilio Voice AI Hackathon.

Hagglebot is built alongside PACT (`RatChakraborty/Pact-Agentic-Commerce`), not on top of it. It
carries over PACT's principles and keeps compatible field names so the two can merge later.

## Rules the code must keep

1. Code decides every number. Our model turns speech into structured input, picks a tactic by name from
   a menu that code has already priced, and words the line with PRICE where the amount goes.
2. A question about a line or a tactic never holds a private limit. Whispers and briefs go only to the
   local model when there is one, and never to an outside model.
3. Every move passes `guard.check_move` before it is spoken or stored.
4. A deal needs approval of the same version and digest from both sides. In hands-off mode the
   approval is the mandate that the person confirmed beforehand.
5. Agents may bargain hard but may not invent facts, such as rival buyers. They argue with what their person told them
   to say, never with what they were told to keep, and points never change a price.
6. Money is integer minor units (cents), never float.
7. A deal is `PAID` only after the payment provider confirms the capture.
8. Payments run in test mode unless `ENABLE_LIVE_PAYMENTS` is on and a live key is set. Both are
   needed. Practice and simulated deals never touch real money.
9. Money leaves the platform once: to the seller after the handoff, or back to the buyer.
10. Simulated sellers, providers and customers are always labelled as simulated.
11. A provider's lowest price never affects search results, and a provider never sees a customer's budget or any sign
    of it. Real people rank before samples.
12. Either side can cancel. A paid order is refunded once, in full. After the free period the provider has to agree.
13. What Google Maps and eBay return is shown once, credited, and kept apart from our own providers. It is never stored,
    logged, given to a model, or used to set or suggest a price. They are sent only the job or item and the place.
14. Our AI only calls people who said it may. It never calls a business found on Google Maps. A caller can be put
    through, and then does the talking.

## Commands

```bash
cd backend && uv sync --extra test && uv run pytest -q
cd backend && uv run python -m hagglebot.play
cd backend && uv run python -m hagglebot.rehearse --calls 300
cd backend && uv run python -m hagglebot.rehearse --calls 300 --direct
cd backend && uv run python -m hagglebot.eavesdrop
cd backend && uv run uvicorn hagglebot.main:app --reload
cd backend && LOCAL_MODEL_PATH=... uv run python -m hagglebot.exam --failures
cd backend && LOCAL_MODEL_PATH=... uv run python -m hagglebot.exam --spoken
cd backend && LOCAL_MODEL_PATH=... uv run python -m hagglebot.exam --talk
cd backend && uv run python -m hagglebot.get_model
cd frontend && npm ci && npm run build
cd frontend && npm run e2e
```

`model/` holds the training pipeline. `--final` runs the exam that was kept back. Never tune training
data against it.

## Git policy

These rules apply to every session.

- All commits and pull requests are attributed only to RatChakraborty, as author and committer.
  Verify both identities before committing. Add no AI co-author, trailer or footer.
- Commit automatically whenever about 17 KB (17,000 bytes) of new or modified source code has been
  written since the previous commit. Count changes across all files and tasks. Do not reset the
  count between tasks unless a commit was made.
- Exclude generated files, dependencies, lockfiles, binaries, build output, caches and temporary
  files from the count.
- Commit at the nearest coherent checkpoint without substantially exceeding the threshold.
- Before committing, inspect the diff, run the relevant tests, and check that no secrets or
  unintended files are staged.
- Write concise, descriptive commit messages. Avoid messages such as "Update code."
- Do not amend, squash, force-push or rewrite history without explicit authorization.
- At the end of a session, commit remaining completed changes even if below the threshold.
- Push only when explicitly authorized or when an existing repository policy requires it. Pushes
  and pull requests use the owner's authenticated GitHub account.
