# Hagglebot

Your agent haggles. You listen in.

You brief an AI agent by phone, and it bargains for you out loud on a live call while you listen. It can
face the other person's agent, or the other person directly if they have none. Speak up at any time and only your own
agent hears you. When a price is settled, each person says yes to the same terms, the buyer's card is
charged, and one email arrives with the deal and the receipt. The seller is paid when the buyer has the
item.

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

## How your agent knows what to argue

**Before the haggle, it asks you.** On the phone, one answer is enough: "Up to 230. Tell them I can pay cash
tonight, but don't say I'm moving on Sunday." The page has a field for each part. Your agent sorts what you
said into three kinds and reads them back before anything starts.

| You tell it | What it does with that |
| --- | --- |
| Your limit | Code uses it to set prices. It is never spoken |
| Points on your side | It says them out loud, one at a time, with an offer where they help most |
| Things to keep quiet | If the other side asks, it says you'd rather keep that private |

Something that sounds like a weak spot, such as a hurry to move out, stays private unless you say otherwise. It refuses a
point that would give away your limit or that invents another buyer, and it tells you why.

**During the haggle, it brings a point with an offer.** A buyer's agent might say "There's a scratch on the arm.
How about $195?" Points persuade people. They never change a number, because only your limit and your choices
set prices. Your own page marks each line that used one of your points.

**When it's asked something it doesn't know, it asks you.** It says "Good question. Let me ask my client",
asks you in private, and passes on your answer. If nobody knows, it says so.

## Haggling with a person

The other person can say "I'll do the talking" by phone or on their page. Your agent tells them that it's an
AI and, if you're on the line, that you can hear them. It understands offers, questions, complaints and
"what's the lowest you'd go?", which it won't answer. You hear them, and your whispers still go only to your agent.
Whisper "ask them if they have a van" and it asks. Both of you still say yes to the same final terms.

## What it does

- **Live haggle.** Between two agents, both lines hear every sentence and stay in step. A person who
  talks to an agent gets an answer straight away, and the listener's line catches up.
- **Private whispers.** Say "hold firm", "offer two hundred" or "I can pick it up tonight". The
  haggle pauses, the other person is asked to hold, and your agent changes course.
- **Trades as well as prices.** Agents swap things like pickup day and delivery for money.
- **Hands-off mode.** Approve your limits once and your agent can close inside them without you.
- **Your own terms.** Sellers can add up to two, such as "chair included" or "no chair".
- **From yes to handoff.** The buyer gets a four-digit code to give the seller at pickup, which
  releases the payout. A reported problem freezes the money until it is settled or refunded.
- **Replay.** After a deal, see the moments that moved the price.
- **Practice alone.** Call in and say "practice" to send your agent after a couch, or "challenge" to
  haggle with the seller's agent yourself.
- **A queue when it's busy.** Callers hear their place in line, and their haggle starts by itself.
- **One email with the whole deal**, then a short one when it is handed over or refunded.

## Our own model

We trained a small open model, Qwen3-0.6B, to do the language work of a call. It runs inside the
server on an ordinary processor. It understands your brief, your whispers and the other person, finds the fact that
answers a question, picks each tactic and words each line. Our written rules and lines take over if it fails.

**It keeps what you tell your agent private.** Your limit and your whispers are read by a model in our
own server and never go to an outside AI company. On a phone call, Twilio and its speech recognition
provider still hear the audio, as they do on any Twilio call. In the browser, Chrome's speech button
uses Google's service, and typing avoids it.

We kept two sets of cases out of our work and scored the finished model on them once. One has 77 briefs and
whispers. The other has 40 things people say when they haggle with the agent themselves.

| | Our model | Written rules alone |
| --- | --- | --- |
| Briefs and whispers understood | 90.9% | 55.8% |
| Misunderstood and acted without asking first | 0 of 77 | 15 of 77 |
| People haggling for themselves, understood | 82.5% | 50.0% |
| Misunderstood and acted without asking first | 3 of 40 | 4 of 40 |

A misheard sentence can't close a deal by itself. Both people hear the final terms and say yes to them, unless one
chose hands-off mode, which never goes past their limit.
Phone lines make this harder. On a practice exam that a speech recognizer heard over a noisy, simulated phone
line, the model got 84% right, against 91% for the same sentences typed. We wrote all of these cases ourselves, so
expect lower scores with real callers. In a sample of 106 lines from simulated haggles, the model wrote every one.

[model/README.md](model/README.md) covers the training, from self-play to agents that debate how each
line should sound.

## Why you can trust the agent

The model never decides a number. Code prices every tactic before the model chooses one, and a guard
checks the move against that person's limits. When the model picks a tactic or words a line, it isn't
told the private limit. Its sentence is checked as well. A wrong amount, a rival
buyer, a budget or a defect that nobody mentioned gets the line replaced.

**What a careful listener can still guess.** Any pattern of offers says something about where it will stop, so
each agent varies where it opens and where it settles. `python -m hagglebot.eavesdrop` plays a listener who knows how
our engine works and guesses the limit from every offer. Its typical miss is about 3% of the asking price. It was
1.6% before we added the variation, and it is 8 to 9% for someone who hears no offers.

[docs/architecture.md](docs/architecture.md) explains how this works and what it does not cover.

## How well the engine haggles

`python -m hagglebot.evaluate` runs 2,000 random deals that we generated ourselves. Both strategies
see the same deals.

| | Hagglebot | Fixed-step baseline |
| --- | --- | --- |
| Agreement when a deal is possible | 100% | 85.6% |
| Share of the possible value captured | 98.4% | 74.9% |
| Buyer's share of the gain | 54.1% | 16.3% |
| Deals made when none was possible | 0 | 0 |

The baseline follows the strategy of the demo agents in
[PACT](https://github.com/RatChakraborty/Pact-Agentic-Commerce). These are simulated people with
simulated preferences, so the table compares strategies and does not predict results with real
people.

## How it copes with difficult callers

`python -m hagglebot.rehearse --calls 300` puts simulated people on both phones who interrupt, mumble,
change their minds, hang up and call back. It checks every call for a crossed limit, a private reply
heard on the wrong phone, a deal without two yeses, or a call that never ends. With `--direct`, one of them has
no agent and says unhelpful things to the other side's agent. The test suite runs
160 of these calls every time. Add `--model` to rehearse with the trained model.

## Limits today

- Payments run in test mode by default. Real charges need a live key and a separate switch, and
  [docs/setup.md](docs/setup.md) lists what to sort out first.
- If a buyer reports a problem, the two people settle it themselves. Nobody reviews disputes.
- The trained model answers one call at a time. A server with four cores holds about three haggles at once,
  and the rest wait in a queue. [docs/setup.md](docs/setup.md) has the sizes.
- The page at `#/market`, where one agent haggles with three sellers, is an experiment with simulated
  sellers only and isn't linked from the site.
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
