# Setup and first live call

Keep keys in `.env` or your host's settings. Never commit them or paste them into a chat.

## Accounts

| Account | What to get | Where it goes |
| --- | --- | --- |
| Twilio | Upgraded account, one US number, Conversation Relay turned on | `TWILIO_*` |
| Language model | Any OpenAI-compatible key with a balance | `LLM_*` |
| Stripe | The **test** secret key, starting `sk_test_` | `STRIPE_SECRET_KEY` |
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
- Without a mail account, emails are saved as files in `data/outbox`.

## Costs and safety

- Every caller is a separate Conversation Relay session, so a two-person haggle costs two.
- `ENABLE_OUTBOUND_CALLS` is off by default. When it is on, each person can request three calls, and
  the whole site is capped by `OUTBOUND_DAILY_CAP`.
- Mail is capped at 90 a day in total and 5 a day per address.
