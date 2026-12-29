# How Hagglebot works

```
 buyer's phone                                      seller's phone
      │  Twilio Conversation Relay (one websocket each)  │
      └───────────────┐                  ┌───────────────┘
                     call.py: code, brief, whispers
                               │
                     room.py: keeps both lines in step
                               │
   engine.py ──► guard.py ──► table.py ──► speech.py ──► both phones
   picks a move   checks it   records it   words it, then checks the words
                               │
                     deals.py: hold, charge, email ──► handoff.py: payout or refund
```

## One turn

1. `engine.py` works out a short menu of tactics from the haggle so far, that side's private mandate and
   an estimate of where the other side will stop: hold, give a little, give a lot, take the offer, or
   its own steady plan. Each one is already a price inside the limit.
2. Our trained model picks a tactic by name. It sees the public offers, the style and one word for how
   much room is left, such as "near". It never sees the limit. Without the model, the steady plan is
   used.
3. `guard.check_move` rejects any move outside the mandate, any offer that goes backwards and any
   acceptance of terms that weren't offered.
4. The same model writes the line. It sees the move, the public listing and the last line spoken, but no
   amounts at all. It writes PRICE where the amount goes, and code fills it in. A line that names the
   wrong pickup day, makes a claim, talks like the other side or
   repeats an earlier one is written again once. After that a
   written line is used.
5. `room.py` sends the line to both phones and prepares the next one while people listen.

If the agents run out of turns, a neutral host proposes the fairest terms that both mandates allow.
It announces them as a suggestion, and each person can still say no.

## Keeping two calls in step

Twilio runs each call as a separate session, so the same sentence is sent to both. Twilio's speaker
events report when an agent stops speaking. The next line waits for both reports. If a report never
comes, an estimate from the length of the line takes over, so the call cannot freeze.

Each agent has its own voice on both calls. The TwiML declares two English locales with different
voices, and each message names the locale of the agent who is speaking.

## Whispers

When someone starts talking, the haggle pauses at once. The line that was being prepared is thrown
away, because the instruction may change it. If the exchange lasts longer than the current line, the
other person hears "One moment, I'm checking with my client." Raising a limit needs a second yes.
Noise with no words resumes after a few seconds.

Our model turns each whisper into a short code such as `counter=210 want=b`, and `shorthand.py` turns
that into structured fields. The same goes for answers in the brief. The model runs inside our own
server. When it is set up, nothing a person tells their agent in private is sent to an AI company, even
if a cloud model is configured too. On a phone call, Twilio and its speech recognition provider still
hear the audio. In the browser, the speech button uses the browser maker's service.

Vague requests also work without the model. "Go a bit lower" moves the next offer by a set step,
and an offer that was already made is never made worse.

When the model is unsure of any word in its answer, the agent checks first: "Do you want me to go
higher?" A doubtful yes to a deal is asked again. A grammar limits the model to codes that exist and to
options that are on offer.

An amount counts only if a rule-based parser also heard it, so a language model cannot invent one.

## Agreement and payment

A proposal has a version and a SHA-256 digest of its terms. Each approval names that digest. In
hands-off mode, the approval is the mandate that the person confirmed beforehand. A yes spoken before
the question does not count, and the agent asks again. A caller who drops at the final question has
45 seconds to return and hear it again.

The card hold equals the buyer's limit, so the card network enforces the budget a second time. After
both approvals the agreed price is captured and the rest is released. A deal is marked paid only
when the provider confirms that exact amount.

## After the yes

```
 WAITING ──► COMPLETE     the buyer confirms, or the seller enters the buyer's code
    │  ▲
    ▼  │
 PROBLEM ──► REFUNDED     the seller gives the money back
```

The charge goes to the platform's Stripe account. When the handoff is confirmed, the seller receives
the price less the card fee that Stripe reports for that charge. The seller's bank details go straight
to Stripe and never reach this server. A seller who sets up their account late is paid then. The seller
has five tries at the code, and payouts and refunds each carry a fixed idempotency key.

An unpaid deal can be paid later from the buyer's page. Stripe's webhook only prompts the server to
look again, and the state always comes from Stripe's API.

## Several sellers at once

`market.py` runs three tables in turn. When one seller agrees, the buyer's limit at the other tables
tightens by what that deal already gains, so another seller has to beat it. The agent never mentions
the other sellers. All of them stay open until the person picks one, and only one can be taken.

## Replay

`replay.py` builds the turning points from the moves everyone heard. A person's own page adds the
effect of their whispers and the distance to their own limit. The other side's limit is never used.

## Call quality

Each call logs one line, `call quality`, with the silence between lines, how far apart the phones
finished and how long the writing and whispers took. It holds no words or prices.

## Privacy

- Each person's page opens with a long random token. The view-only page has no limits, emails,
  codes or whispers.
- The seller sends the buyer an invitation link. Opening it gives the buyer a new link and call code
  and turns the invitation off, so the seller can't read the buyer's page.
- The hold amount equals the buyer's limit, so the seller never sees it, in the page or the email.
- Events form a hash chain, so edits to a stored history are detected when it loads.
- Deals are deleted after 30 days, when the server next starts.

## What this does not protect against

- Anyone holding a person's private link can act for that person.
- The server's operator can read the limits in its database.
- An opponent can learn something from a pattern of offers, as in any haggle.
- The speech check uses rules. It catches amounts, budget talk, rival buyers and
  made-up defects, but a model could
  still phrase something misleading that no rule covers.

## Working with PACT

Hagglebot is separate from PACT and shares its principles. `Table.record()` exports a finished deal
with PACT's field names, and payments sit behind a small interface, so PACT's PayPal flow can be
added later.
