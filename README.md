# Hagglebot

Your agent haggles. You listen in.

Two people each brief their own AI agent by phone. Then both hear the two agents bargain out loud on
a live call. Speak up at any time and only your own agent hears you. When the agents settle, each
person says yes to the same terms, the buyer's card is charged the agreed price, and one email
arrives with the deal and the receipt. The seller is paid when the buyer has the item.

Built for Track 1 of the Twilio Voice AI Hackathon.

## Try it in two minutes

No accounts or keys are needed. You need Python 3.12 or newer, [uv](https://docs.astral.sh/uv/) and
Node 22.

```bash
cd frontend && npm ci && npm run build
```

```bash
cd backend && uv sync && uv run uvicorn hagglebot.main:app --port 8000
```

Open http://localhost:8000, pick the couch, brief your agent and press **Pick up here**. The browser
phone sends the server the same messages as a real Twilio call. Chrome has the best speech support,
and you can always type instead.

To use real calls, our trained model, Stripe or email, copy `.env.example` to `.env`, fill in what you
have, and add `--env-file ../.env` to the second command. [docs/setup.md](docs/setup.md) covers each
account, and [docs/testing.md](docs/testing.md) is the step-by-step live test plan.

## What it does

- **Live haggle.** Both lines hear every sentence. The next one starts only when both have finished
  the last.
- **Private whispers.** Say "hold firm", "offer two hundred" or "I can pick it up tonight". The
  haggle pauses, the other person is asked to hold, and your agent changes course.
- **Trades as well as prices.** Agents swap things like pickup day and delivery for money.
- **Hands-off mode.** Approve your limits once and your agent can close inside them without you.
- **Your own terms.** Sellers can add up to two, such as "chair included" or "no chair".
- **Shop around.** One agent haggles with three simulated sellers at once and brings back the best
  deal for you to approve.
- **From yes to handoff.** The buyer gets a four-digit code to give the seller at pickup, which
  releases the payout. A reported problem freezes the money until it is settled or refunded.
- **Replay.** After a deal, see the moments that moved the price.
- **Practice alone.** Call in, say "practice" and haggle against a simulated seller.
- **One email with the whole deal**, then a short one when it is handed over or refunded.

## Our own model

We trained a small open model, Qwen3-0.6B, to do the language work of a call. It runs inside the
server on an ordinary processor and has four jobs. It understands your brief, understands your
whispers, picks each tactic and words each line. Our written rules and lines take over if it fails.

**It keeps what you tell your agent private.** Your limit and your whispers are read by a model in our
own server and never go to an outside AI company. On a phone call, Twilio and its speech recognition
provider still hear the audio, as they do on any Twilio call. In the browser, Chrome's speech button
uses Google's service, and typing avoids it.

We kept back 77 briefs and whispers and scored the finished model on them once.

| | Our model | Written rules alone |
| --- | --- | --- |
| Understood correctly | 89.6% | 50.6% |
| Missed, so nothing changed | 9.1% | 24.7% |
| Misunderstood | 1.3% | 24.7% |
| Misunderstood and acted without asking first | 0 of 77 | 19 of 77 |

When the model is unsure, the agent asks before it acts. We wrote these cases ourselves, so expect
lower scores with real callers. On 95 other phrases kept out of training, it got 78%. In a sample of 115 lines from simulated haggles, 114 were the model's own and one was a
written backup.

[model/README.md](model/README.md) covers the training, from self-play to agents that debate how each
line should sound.

## Why you can trust the agent

The model never decides a number. Code prices every tactic before the model chooses one, and a guard
checks the move against that person's limits. When the model picks a tactic or words a line, it isn't
told the private limit, so it cannot reveal it. Its sentence is checked as well. A wrong amount, a rival
buyer, a budget or a defect that isn't in the listing gets the line replaced.

[docs/architecture.md](docs/architecture.md) explains how this works and what it does not cover.

## How well the engine haggles

`python -m hagglebot.evaluate` runs 2,000 random deals that we generated ourselves. Both strategies
see the same deals.

| | Hagglebot | Fixed-step baseline |
| --- | --- | --- |
| Agreement when a deal is possible | 100% | 85.6% |
| Share of the possible value captured | 98.3% | 74.9% |
| Buyer's share of the gain | 54.4% | 16.3% |
| Deals made when none was possible | 0 | 0 |

The baseline follows the strategy of the demo agents in
[PACT](https://github.com/RatChakraborty/Pact-Agentic-Commerce). These are simulated people with
simulated preferences, so the table compares strategies and does not predict results with real
people.

## How it copes with difficult callers

`python -m hagglebot.rehearse --calls 300` puts simulated people on both phones who interrupt, mumble,
change their minds, hang up and call back. It checks every call for a crossed limit, a private reply
heard on the wrong phone, a deal without two yeses, or a call that never ends. The test suite runs
120 of these calls every time. Add `--model` to rehearse with the trained model.

## Limits today

- Payments run in test mode by default. Real charges need a live key and a separate switch, and
  [docs/setup.md](docs/setup.md) lists what to sort out first.
- If a buyer reports a problem, the two people settle it themselves. Nobody reviews disputes.
- Shopping around works with simulated sellers only.
- Live calls are held in one process, so run a single worker. A restart cancels haggles in progress
  and releases their holds.
- Outbound calls reach US and Canadian numbers only.

## Tests

```bash
cd backend && uv sync --extra test && uv run pytest -q
```

```bash
cd frontend && npm ci && npm run build && npx playwright install chromium && npm run e2e
```

The first command tests the server, the rules, payments and the training data. The second opens the
real pages in a browser against a real server and plays whole deals. GitHub runs both on every push
and fails if less than 90% of the server's code is tested.

## The model on GitHub

`backend/hagglebot/model.json` names one exact file on Hugging Face and its checksum. When it changes,
GitHub downloads that file, runs the practice exam with minimum scores and rehearses whole calls. The
`Dockerfile` builds with the same file. `model/publish.py` uploads a new model and updates the pin.

MIT licensed.
