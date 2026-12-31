# Setup and first live call

Keep keys in `.env` or your host's settings. Never commit them or paste them into a chat.

## Accounts

| Account | What to get | Where it goes |
| --- | --- | --- |
| Twilio | Upgraded account, one US number, Conversation Relay turned on | `TWILIO_*` |
| Our own model | No account. `python -m hagglebot.get_model` downloads it, about 640 MB | `LOCAL_MODEL_PATH` |
| Stripe | The **test** secret key, starting `sk_test_` | `STRIPE_SECRET_KEY` |
| Google Maps, optional | API key limited to **Places API (New)** | `GOOGLE_MAPS_API_KEY` |
| eBay, optional | App ID and Cert ID from a developer account | `EBAY_CLIENT_ID`, `EBAY_CLIENT_SECRET` |
| SendGrid | API key that can send mail, and one verified sender | `SENDGRID_API_KEY`, `MAIL_FROM` |

Conversation Relay needs the AI features addendum accepted in the Twilio console, under Voice
settings.

## Put it online

The `Dockerfile` builds the page and the server together. Any host that supports websockets and one
always-on instance works. Give it a disk at `/data`, set `PUBLIC_URL` to its https address, and add
the keys. For a quick test from a laptop, a tunnel such as `ngrok http 8000` also works.

In the Twilio console, open the number and set **A call comes in** to a webhook with method POST:

```
https://YOUR-ADDRESS/voice/incoming
```

## First live test

These points depend on Twilio's live behaviour and have only been tested with simulated phones. Do
them in this order, because each builds on the last.

1. **One caller.** Call the number and say "practice". You should hear the brief, then a haggle.
2. **Two voices.** The buyer's agent should sound American and the seller's British. If both sound
   alike, set `TWILIO_TTS_PROVIDER`, `VOICE_BUYER_AGENT` and `VOICE_SELLER_AGENT` to a different pair.
3. **Playback reports.** Search the log for `no playback report`. If it appears after most lines,
   Twilio's report has a different shape from the one we expect. `Leg.on_info` in `leg.py` reads it.
4. **Two callers in step.** Make a deal on the site and call from two phones side by side. Each line
   should end at nearly the same moment on both.
5. **Whisper.** Say "hold firm" on one phone. The other should never hear your words or the reply.
6. **Noise.** Cough, then stay quiet. The haggle should resume by itself.
7. **Drop out.** Hang up one phone mid-haggle and call back within 45 seconds.

Set the haggle's length by ear. `MAX_TURNS` in `engine.py` and `chars_per_second` in `leg.py` are the
two controls.

## Payment and email

- Pick **Enter a Stripe test card myself** and use `4242 4242 4242 4242`, any future date and any
  CVC. The payment should appear in Stripe's test dashboard as uncaptured, then as a partial capture.
- To test payouts, turn on **Connect** in Stripe's test dashboard. The seller then presses **Set up my
  payout account** and fills in Stripe's test form.
- Add a webhook in Stripe for `checkout.session.completed`, pointing to
  `https://YOUR-ADDRESS/stripe/webhook`, and put its signing secret in `STRIPE_WEBHOOK_SECRET`. It covers
  buyers who close the tab after paying.
- Without a mail account, emails are saved as files in `data/outbox`.

## Google Maps and eBay

Without keys, both searches stay hidden and everything else works.

**Google Maps.** Create a project in Google Cloud, turn on billing and **Places API (New)**, and restrict the key to that API. Set
a daily quota and a budget alert there too, because our own daily limits start again when the server restarts. Before
the site is public:

- Google wants its logo beside results that have no map, and allows its name in text only where space is tight. We show
  the text. Download the logo from Google's Places API policies page and put it in `PlaceList` in `Outside.tsx`.
- Read the current Google Maps Platform terms. Results may not be stored, apart from place IDs, and we store neither.

**eBay.** A new account gets test keys straight away. They search eBay's test site, which has made-up listings, and the page
says so. Real listings need eBay's approval for its Buy APIs. After that, use the production keys and set
`EBAY_SANDBOX=false`. When eBay asks about account deletion notices, answer that you don't store eBay data. Its licence
rules out using its content to suggest or model prices and mixing it with other listings, so don't add eBay prices to the
selling page.

**Calls.** With `ENABLE_OUTBOUND_CALLS=true`, a caller can be put through to a business. That's a second paid call leg of up to
15 minutes, and it counts toward `OUTBOUND_DAILY_CAP`.

## Real money

Leave this off for the hackathon. The server charges real cards only when `STRIPE_SECRET_KEY` is a live
key, `ENABLE_LIVE_PAYMENTS=true` and `STRIPE_WEBHOOK_SECRET` is set. With only some of these it refuses
to start. Settle these first:

- Stripe has approved your account for Connect payouts to sellers.
- You have terms, a refund policy and a privacy notice, and you know which rules on handling other
  people's money apply to you.
- Someone answers problem reports. A card hold lasts about a week, and a cardholder can dispute a charge
  for months after the seller was paid.
- You have run a small deal of your own, a refund and a payout with a live card.

## How many calls at once

The trained model answers one call at a time, so the server limits how many haggles run together. The others
wait in a queue and hear their place in it. By default it allows one fewer than the number of processor
cores.

| Server | Haggles at once | Memory |
| --- | --- | --- |
| 2 cores | 1 | 2 GB |
| 4 cores | 3 | 2 GB |
| 8 cores | 7, not measured | 4 GB |

We measured four cores. With one or two haggles, every line came from the model. With four, about 8% fell back to
written lines, and with six, 65% did. The calls keep working either way. Set `MAX_LIVE_HAGGLES` to choose your own number. For
judging, use at least four cores.

## Costs and safety

- Every caller is a separate Conversation Relay session, so a two-person haggle costs two.
- `ENABLE_OUTBOUND_CALLS` is off by default. When it is on, each person can request three calls, and
  the whole site is capped by `OUTBOUND_DAILY_CAP`.
- Mail is capped at 90 a day in total and 5 a day per address.
