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

## What an agent argues with

`points.py` sorts each answer in the brief. A clause becomes something to say, something to keep, or an ordinary
answer about price and terms. Claims about rival buyers and anything that hints at the limit are refused with a
reason. Words that weaken a position, such as "I need it gone", are kept private unless the person says to
use them. The same checks run on the web form.

For each offer, `next_point` picks at most one unused point. It prefers one that supports the move: a flaw or
cash for a buyer's offer, quality for a seller's. The point travels with the move as its `remark`, so the guard, the
model and the checker all see it. If the model's sentence leaves it out, `weave` adds it before the
price. Prices are chosen first and don't depend on points.

`answers.py` handles questions. A question that touches something private gets "My client would rather keep
that private". Otherwise it looks in the listing, the points and earlier answers. If nothing fits, the room asks the
agent's own person privately, checks the reply and passes it on.

## A person without an agent

`Table.direct` names the side that does its own talking. That person has no limit on file, so there is nothing
private to protect and no card hold. They pay after the deal. `talk.py` turns each sentence into one of three
things: a move at the table, a question, or a reply that keeps the haggle going. Odd amounts and "I'm
leaving" are confirmed first. Nobody can pay more than was asked by mistake.

The person's moves pass the same guard as any other. The listing price counts as a seller's opening offer. An
agent that faces a person uses 12 turns instead of 8, because people repeat themselves. Two people without agents don't need
Hagglebot, so that is refused.

The owner of the agent listens on the other phone. Their line plays through a queue of its own, so the conversation
doesn't wait for it. Before the final question it catches up, and a yes from before that question never counts.

## When every table is taken

`Deals.queue` holds haggles that are ready to start. When one ends, the next that still has its people on the
line begins. Callers hear their place. After 90 seconds they are asked to call back, and the brief is kept. When
the queue is twice the number of tables, new callers are turned away politely at the greeting.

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

 either open state ──► REFUNDED or CANCELLED     someone calls it off, paid or unpaid
```

A provider or seller can cancel at any time. A buyer can cancel while nothing is paid or inside the free period, which
is part of the digest that both sides approved. Later, their request waits for the other side's yes. The refund is
always in full and happens once.

The charge goes to the platform's Stripe account. When the handoff is confirmed, the seller receives
the price less the card fee that Stripe reports for that charge. The seller's bank details go straight
to Stripe and never reach this server. A seller who sets up their account late is paid then. The seller
has five tries at the code, and payouts and refunds each carry a fixed idempotency key.

An unpaid deal can be paid later from the buyer's page. Stripe's webhook only prompts the server to
look again, and the state always comes from Stripe's API.

## The marketplace

`market.py` keeps the profiles. A customer's profile holds a `Request` and a provider's holds a `Service`
(`services.py`). `search.py` matches them, `visit.py` runs the same steps by voice, and `desk.py` holds the spoken
sign-up forms. Every haggle it starts is an ordinary deal, with the same guard, approval and payment.

**Search.** A provider is left out if the trade, area, days or place doesn't fit. The rest are scored:

| Part | Points | How |
| --- | --- | --- |
| The job | 35 | Half for the right trade, half for how much of what they asked for is mentioned |
| The price | 35 | Full marks up to 20% under the budget, falling to none at 30% over |
| Days and places | 15 | How many of the customer's choices the provider can do |
| Record | 15 | Finished orders against ones the provider cancelled |

The usual price for the whole job decides the group: inside the budget, or up to 30% over it. Dearer services are only
counted. In each group, real providers come before samples, then the higher score, then the lower price. A lowest
price never plays a part, because the order would give it away. Providers see open requests ranked by fit alone, with
no budget and no sign that it changed anything.

**Moving on.** A hands-off customer's agent works down that list by itself, up to six providers in a row, and emails
them if nobody fits. Otherwise it offers the next one after each haggle. Providers who want a say are never picked
automatically. They get an email, and a call only on a number they have called from. One pair can haggle three times.

**Beyond the marketplace.** `outside.py` asks Google Maps for local businesses and eBay for things to buy. It sends words from a
known list of trades and the place, or the item's name. A budget is applied after the answer comes back. Results go
straight to the caller or the page and are then gone. They skip the ranking, the database, the log and both models.
Google is asked for a phone number only when someone wants that one. Each kind of search has a daily limit.

**Browsing by voice.** `browse.py` runs when a caller says "browse" or asks for local businesses or something to buy. Conversation
Relay's `hints` tell Twilio's speech recognition which trade words to expect. The browser phone also gets the results as
data, so the page shows what is being read out. To put a caller through, we end our part of the call with a one-time
ticket. Twilio posts it to `/voice/after`, which checks Twilio's signature and answers with a `<Dial>`.

**Who we call.** Having called us isn't permission to call back. Phone sign-ups are asked, `ring_to_join` and
`ring_with_result` check the answer, and "stop calling me" clears it for that number everywhere.

**Evening out.** If agents agree on a service price that leaves one side under a quarter of the joint gain,
`Table._even_out` moves it to a varied spot in the middle half before anyone approves. Both limits still hold.

**Profiles** open with a private link or a six-digit code, can be deleted, and expire after 90 unused days.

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
- An opponent can learn something from a pattern of offers. A listener who knows our engine typically
  guesses a limit to within about 3% of the asking price, even though each agent varies where it opens and
  settles. `eavesdrop.py` measures this, and a test fails if it gets easier.
- When the host evens out a price, a person who knows the rule can guess roughly where the other limit is. It does
  this only after both agents have agreed.
- Nobody checks that a provider is who they say they are.
- The speech check uses rules. It catches amounts, budget talk, rival buyers and
  made-up defects, but a model could
  still phrase something misleading that no rule covers.

## Working with PACT

Hagglebot is separate from PACT and shares its principles. `Table.record()` exports a finished deal
with PACT's field names, and payments sit behind a small interface, so PACT's PayPal flow can be
added later.
