# Finish testing Hagglebot

This guide takes you from a fresh laptop to a tested, hosted Hagglebot that judges can call. Work
through it in order. Each step says what to do, what you should see, and what to do if you don't.

The code runs and its automated tests pass, but only with simulated phones and stand-ins for Stripe
and SendGrid. **No real phone call, card payment or email has been tried yet.** That
is your job.

**What you need:** a laptop, Chrome, a payment card for Twilio, two phones, and a second person for
about 30 minutes in part 4. Expect two to three hours of work, plus the wait for the promo code.

## Dates

All times are Pacific.

| When | What |
| --- | --- |
| Today | Request the Twilio promo code (part 1) |
| Dec 23 to Jan 4 | Twilio isn't sending codes. After that, allow 3 business days |
| **Jan 22, 12:00 pm** | Last moment to request a code |
| **Jan 25, 5:00 pm** | Submissions close, and the promo credit expires |
| Feb 16 | Judging ends. The phone number and site must work until then |

## Rules for this work

- **Never commit or post a key.** Keys go in `.env` on your laptop or in the host's settings. The
  repository is public.
- Leave phone numbers, email addresses and private deal links out of commits, issues and screenshots.
- Use Stripe **test** keys only, and leave `ENABLE_LIVE_PAYMENTS` off.
- Work on your own branch, `testing`. Don't push to `main` or `hagglebot` directly, and never
  force-push.

---

## Part 1. Claim the Twilio credit (15 minutes)

The hackathon gives **one $25 code per entrant**. We enter as one team, so make **one request for the
whole team**. Check with your teammates that nobody has sent one already.

1. Join the hackathon at https://twilio.devpost.com with your own Devpost account.
2. Create a Twilio account at https://www.twilio.com/try-twilio, or use the team's account if one
   exists. All later steps must use this same account.
3. On the hackathon page, find **Request your $25 promo code** in the resources and open the credit
   request form. Fill in every field, because incomplete requests can be declined.
4. When the code arrives, open the Twilio Console and go to **Billing**, then **Add more funds**, then
   the **Redeem promo code** tab. Enter the code and submit.

Codes are first come, first served and aren't guaranteed.

**Don't wait for the code to start testing.** Conversation Relay, the Twilio feature we use, doesn't
work on trial accounts. Upgrade now with a small payment of your own and redeem the code later.

The code covers Twilio only, and what is left of it expires on January 25. The number has to work until
February 16, so keep some of your own money on the account for those three weeks.

- [ ] Request sent
- [ ] Account upgraded
- [ ] Code redeemed

## Part 2. Run it on your laptop (20 minutes)

1. Ask RatChakraborty to add your GitHub account as a collaborator, then accept the email invitation.
2. Install [Node 22](https://nodejs.org), [uv](https://docs.astral.sh/uv/getting-started/installation/)
   and Python 3.12 or newer.
3. Get the code and make your branch.

```bash
git clone https://github.com/RatChakraborty/TwilioVoiceAIHackathonProject.git
```

```bash
cd TwilioVoiceAIHackathonProject && git checkout hagglebot && git checkout -b testing
```

4. Build the page and run the automated tests. All of them should pass.

```bash
cd frontend && npm ci && npm run build && cd ..
```

```bash
cd backend && uv sync --extra test && uv run pytest -q && cd ..
```

```bash
cd frontend && npx playwright install chromium && npm run e2e && cd ..
```

5. Create your private settings file. Git ignores it.

```bash
cp .env.example .env
```

6. Start the server and leave it running. You will restart it with this same command each time you
   change `.env`.

```bash
cd backend && uv run uvicorn hagglebot.main:app --port 8000 --env-file ../.env
```

7. Open http://localhost:8000 in Chrome. Press **Send my agent** on the couch, set a limit of 230, press **Brief my agent**,
   then **Pick up here**. Listen to the haggle, type `hold firm` once, and say yes at the end.

**You should see** both agents trade offers, the chart lines close in, and a deal page with a simulated
payment, a handoff code and a replay. If this fails, fix it before going on, because everything else builds on it.

- [ ] Automated tests pass
- [ ] Browser haggle finishes

Then press **Haggle it myself** on the couch and pick up. Offer 200, ask "does it have any stains?", and
settle on a price. The seller's agent should answer from the listing.

- [ ] Haggling it yourself finishes

## Part 3. Connect a real phone number (30 minutes)

1. **Buy a number.** In the Twilio Console, buy a US number with Voice.
2. **Accept the AI terms.** Go to **Voice**, then **Settings**, then **General**, and turn on the
   **Predictive and Generative AI/ML Features Addendum**. In the newer console this is under
   **Communications > Voice > Settings > Privacy & Security**. Calls fail without it.
3. **Give your laptop a public address.** Install [ngrok](https://ngrok.com/download), sign up for free,
   and run this in a second terminal. Copy the `https://` address it prints.

```bash
ngrok http 8000
```

4. **Fill in `.env`.** Use your ngrok address with no slash at the end. The account SID and auth token
   are on the Twilio Console home page.

```
PUBLIC_URL=https://YOUR-NGROK-ADDRESS
TWILIO_ACCOUNT_SID=
TWILIO_AUTH_TOKEN=
TWILIO_PHONE_NUMBER=+1XXXXXXXXXX
```

5. **Restart the server.**
6. **Point the number at it.** In the console, open the number's voice configuration. Set **A call comes
   in** to **Webhook**, method **HTTP POST**, with this address, and save:

```
https://YOUR-NGROK-ADDRESS/voice/incoming
```

If ngrok restarts with a new address, update both `PUBLIC_URL` and this webhook.

- [ ] Number bought
- [ ] AI terms accepted
- [ ] Webhook saved

## Part 4. Live call tests

Do these in order. Keep the server's terminal visible, and write down each result in part 8. For a
failure, copy the log lines from that moment.

### Test 1. One caller

Call the number. When it greets you, say "practice". When it asks, say "Up to two thirty. Tell them I can pay
cash tonight, but don't say I'm moving on Sunday." Let the haggle run and say yes when it asks.

**Pass:** you hear the greeting within a few seconds. It reads back your limit, the cash and what it will keep
quiet. The first price comes within about 30 seconds of the greeting, not counting your own talking. Your agent mentions the
cash and never the move. The call ends by itself after the deal.

| What went wrong | What to do |
| --- | --- |
| Log shows `403` on `/voice/incoming` | `PUBLIC_URL` differs from the webhook address, or the auth token is wrong |
| Nothing appears in the log | The webhook address is wrong, or ngrok stopped |
| An error message, then a hang-up | Look in **Monitor > Logs > Errors** in the console. Check the AI terms and that the account is upgraded |
| Twilio error 64101 | A voice name is invalid. See test 2 |

### Test 2. Two voices

Listen to the same kind of call again.

**Pass:** the buyer's agent sounds like an American woman and the seller's like a British man, on every
line.

**If not:** choose another pair on
[Twilio's voice list](https://www.twilio.com/docs/voice/twiml/say/text-speech) and set
`TWILIO_TTS_PROVIDER`, `VOICE_BUYER_AGENT` and `VOICE_SELLER_AGENT` together. The buyer's voice must be
`en-US` and the seller's `en-GB`. If `relay error` appears in the log, copy the whole line.

### Test 3. Playback reports

This is the most important technical check. Twilio tells us when each line has finished playing, but
its documentation doesn't show what that message looks like.

Search the log for `relay info`.

**Pass:** you see lines like these, and `no playback report` is absent or rare.

```
relay info agentSpeaking=on
relay info agentSpeaking=off
```

**If not:** copy the first six `relay info` lines of a call. The code that reads them is `on_info` in
`backend/hagglebot/leg.py`. If the names or values differ, adjust it to match and add a test. Calls
still work without these reports, because the server estimates each line's length, but the timing is
less exact.

### Test 4. Two phones in step

1. On the site, choose **Sell something**. List an oak desk at 250.
2. Send the buyer's link to your second person, who presses **Open my private page**. Open your own page
   too.
3. Each of you fills in the brief. Use 180 as the seller's limit and 230 as the buyer's. Leave hands-off
   mode unticked.
4. Each page shows a six-digit code. Both call the number and key in their own code.
5. Put the phones side by side on speaker.

**Pass:** both phones play the same lines, and no line starts before the last one has finished on both.
A small echo between the phones is normal.

After the call, search the log for `call quality`. `phones_apart_seconds` should be under 1 and
`silence_seconds` under 2. Write both down.

**Also try:** keying in the code while the greeting is still talking. It should work.

### Test 5. Private whisper

During a two-phone haggle, move the phones apart. The buyer says "offer two hundred". On a later try,
use "hold firm", and then "go a bit higher".

**Pass:** the haggle pauses, the buyer hears their own agent confirm, and the next offer follows the
instruction. The seller never hears the buyer's words or the reply. If the pause is long, the seller
hears "One moment, I'm checking with my client."

**Any leak to the other phone is a serious bug.** Stop and report it at once.

### Test 6. Background noise

Cough once, or let a door close, then stay quiet. On another try, say "uh-huh".

**Pass:** the haggle carries on by itself within about five seconds.

### Test 7. Dropped call

Hang up one phone in the middle of a haggle. Call back within 45 seconds and key in the same code. Then
repeat it without calling back.

**Pass:** the other person hears that the line was lost. The haggle continues after a return, and ends
with nobody charged if there is none.

Then hang up right after "Do you accept?" and call back. You should hear the question again.

### Test 8. Saying no, and silence

Finish one haggle by saying "no", and another by saying nothing for a minute.

**Pass:** neither ends in a deal, and the page says nobody was charged.

### Test 9. Private limits

After a two-phone deal, open the buyer's page, the seller's page and the view-only page.

**Pass:** the seller's page and the view-only page never show the buyer's limit or the size of the card
hold. The buyer's page never shows the seller's limit.

### Test 10. A person without an agent

1. Call, say "challenge", and haggle with the seller's agent yourself. Name a price, ask what condition it's in,
   ask "what's the lowest you'd go?", stay silent once, and then settle.
2. Make a deal from **Sell something**. In the seller's brief, add "I paid 900 for it" to what the agent can say and
   "I'm moving on Sunday" to what it should keep. The seller calls in and listens.
3. The buyer calls in with their code and says "I'll talk to them myself". They ask why it's for sale, then
   something the listing doesn't cover, such as "do you have a dog?".

**Pass:** the agent says it's an AI and that the seller can hear. It answers within about two seconds of the end of
a sentence. It keeps the move private. For the dog, only the seller hears the question "What should I tell them?",
and the buyer then hears the seller's answer. The seller hears the buyer's words read out in the other
voice, a little later than they were said.

**Write down** every sentence the agent misunderstood, as you said it and as the page shows it.

### Test 11. A full house

Set `MAX_LIVE_HAGGLES=1`, restart, and start two practice calls at once.

**Pass:** the second caller hears "Every table is busy right now. Stay on the line, and you're next", and their
haggle starts by itself when the first one ends. Remove the setting afterwards.

### Tuning by ear

A haggle should last around 90 seconds. Change one thing at a time.

| If | Change |
| --- | --- |
| It drags on | Lower `MAX_TURNS` in `backend/hagglebot/engine.py` from 8 to 6 |
| Lines overlap, and playback reports are missing | Lower `chars_per_second` in `backend/hagglebot/leg.py` from 14 to 12 |
| Gaps are long, and playback reports are missing | Raise `chars_per_second` to 16 |

## Part 5. Connect the other services

Do one at a time, restarting the server and testing after each.

### Language model

Our own small model runs inside the server, so there is no key and no account.

```bash
cd backend && uv sync --extra test --extra local
```

The install compiles the engine, so it needs a C++ compiler and CMake and takes a few minutes. Then
download the model, which is about 640 MB:

```bash
cd backend && uv run python -m hagglebot.get_model
```

It prints a line that starts with `LOCAL_MODEL_PATH=`. Put that line in `.env` and restart the server.
If it says that no model has been published yet, ask Rat for the file.

The start page should now say **Your whispers stay here**. Check it before you call:

```bash
cd backend && LOCAL_MODEL_PATH=/full/path/to/the/file.gguf uv run python -m hagglebot.exam
```

**Pass:** over three calls the lines sound varied and react to each other, every price you hear matches
the chart, and `local model gave no answer` is rare in the log. Also whisper something looser, such as "I could
grab it tonight if that helps". When the agent isn't sure, it asks "Do you want me to...?" and does nothing
until you answer.

**If not:** `local whisper model did not load` means a wrong path or a missing install. `gave no answer:
TimeoutError` means the computer is too slow. `local line rejected` means our safety check caught a
line, which is fine now and then. Write down any whisper it misread, word for word. Those are the most
useful thing you can send back, because we can train on more of that kind.

### Stripe, in test mode

Create an account at https://dashboard.stripe.com, stay in test mode, and set `STRIPE_SECRET_KEY` to the
key starting `sk_test_`.

1. Create a deal as in test 4. As the buyer, choose **Enter a Stripe test card myself**.
2. Pay with `4242 4242 4242 4242`, any future date and any CVC. You should return to the deal page.
3. Finish the haggle.

**Pass:** Stripe's test dashboard first shows a payment for the buyer's limit as **uncaptured**. After
the deal, it shows only the agreed price captured and the rest released.

Then finish a deal with "no". The hold should show as **canceled**.

### Handoff, payout and refund

Turn on **Connect** in Stripe's test dashboard first.

1. After a paid deal, open the seller's page and press **Set up my payout account**. Fill in Stripe's form
   with its test values. You should return to the deal page.
2. The buyer reads out their four-digit code. The seller types it and presses **Confirm handoff**.
3. On a second paid deal, the buyer presses **Something's wrong** and the seller presses **Cancel and
   refund**.
4. On a third, choose **Pay in person** in the brief, then pay from the buyer's page after the deal.

**Pass:** the first deal shows a transfer to the seller in Stripe for the price less Stripe's fee. The
second shows a refund and no transfer. The third shows one charge. Both people get a closing email.

**If the payout doesn't go through:** search the log for `payout for`. The seller's page offers **Send my
payout** to try again.

### A seller's own term

List an oak desk with your own term, "Chair", and the choices "Chair included" and "No chair". Haggle by
phone and whisper "I'd like the chair".

**Pass:** the agents say the term clearly and trade it against the price.

### The marketplace

1. Call from the first phone and say "I offer deep cleaning in Pittsburgh, usually 150, I'd go down to 110." Answer
   the rest and ask to join each haggle. Note the six-digit code.
2. Call from the second phone and say "I need a deep clean on a weekday in Pittsburgh for under 140." Ask for the
   provider from step 1.
3. Pick up on the first phone when it rings. This needs `ENABLE_OUTBOUND_CALLS=true`. Otherwise call and key in the code.
4. Say no at the end, and check that the customer is offered the next provider.
5. Repeat and say yes. Then call back from either phone, key in the code and say "cancel".

**Pass:** the search reads out the first provider and labels every sample. Both people get the same price, job and
terms by email, then a cancellation email. Neither page or call reveals the other side's limit.

**If it mishears a price, day or place:** write down what you said and what it read back. These answers are read by
written rules, so each one is a small fix.

### Browsing, Google Maps and eBay

`docs/setup.md` covers the keys. The first two steps need none.

1. Call and say "browse deep cleaning in Pittsburgh". You should hear our own providers.
2. Say "look for a plumber in Pittsburgh" partway through. It should start the new search.
3. With a Google key, say "skip to local businesses", then ask for a number. Check it against the business's website.
4. With outbound calls on, say yes to being put through. **Use a business run by someone you know and tell them first.** Our
   AI should be gone before they answer.
5. With eBay keys, say "buy a used road bike under 300", then "what's the cheapest".
6. Call back, say "stop calling me", and check that no more calls come.

- [ ] Browsing finds our providers and local businesses
- [ ] Being put through works, with no AI on the line
- [ ] "Stop calling me" works

### SendGrid

Create an account at https://sendgrid.com, verify a single sender address, and make an API key that can
send mail. Set `SENDGRID_API_KEY` and `MAIL_FROM`. The free trial allows 100 emails a day for 60 days.

**Pass:** after a deal, the buyer and seller each get one email with the right price, terms and receipt.
The seller's email must not show the buyer's hold. Check the spam folder and how it looks on a phone.

### Hands-off mode and outbound calls

1. Make a deal where **both** sides tick hands-off mode. It should close within a couple of minutes with
   nobody on the phone.
2. Set `ENABLE_OUTBOUND_CALLS=true`. On a deal page, enter your own number and press **Call me**.

**Pass:** your phone rings and joins that deal. Only call people who have agreed to it.

## Part 6. Put it online (30 minutes)

The site must run without your laptop until February 16. These steps use Render, but any host works if
it runs a Dockerfile, supports websockets, never sleeps and has a disk.

1. In Render, create a **Web Service** from the GitHub repository, on branch `hagglebot`. It finds the
   `Dockerfile` by itself. The `image` job on GitHub builds and starts the same image for each change.
2. Choose a paid instance that doesn't sleep. A sleeping server makes a judge's call fail. Keep it to
   **one instance**.
3. Add a disk mounted at `/data`.
4. Add every value from your `.env` as an environment variable, and set `PUBLIC_URL` to the Render
   address.
5. Change the Twilio number's webhook to the new address with `/voice/incoming` on the end.
6. Repeat tests 1, 4 and 5 against the hosted version.

- [ ] Hosted version passes tests 1, 4 and 5
- [ ] Billing alerts are set for Twilio, the host and the language model

## Part 7. Ask outsiders

Give three to five people who haven't seen it only the phone number, and one sentence: "Call this and
haggle for a couch." Don't help them. Write down where they hesitated, what the agent misheard, and
whether they'd use it.

## Part 8. Record results and push your changes

Copy this table into a new file, `docs/test-results.md`, and fill it in.

```markdown
| Test | Pass or fail | Notes and log lines |
| --- | --- | --- |
| 1. One caller | | |
| 2. Two voices | | |
| 3. Playback reports | | |
| 4. Two phones in step | | |
| 5. Private whisper | | |
| 6. Background noise | | |
| 7. Dropped call | | |
| 8. No, and silence | | |
| 9. Private limits | | |
| 10. A person without an agent | | |
| 11. A full house | | |
| Language model | | |
| Stripe hold, charge and release | | |
| Handoff, payout and refund | | |
| A seller's own term | | |
| The marketplace | | |
| Emails | | |
| Hands-off and Call me | | |
| Hosted version | | |
| Outside callers | | |
```

If you changed code, run the checks again.

```bash
cd backend && uv run ruff check . && uv run pytest -q && cd ../frontend && npm run build && npm run e2e && cd ..
```

Look at what you're about to share. `.env` must not be listed, and no key, phone number or private link
should appear in the changes.

```bash
git status
```

```bash
git diff
```

Then commit the files you meant to change and push your branch.

```bash
git add docs/test-results.md backend/hagglebot backend/tests
```

```bash
git commit -m "Record live call results and fix playback timing"
```

```bash
git push -u origin testing
```

Write a message that describes your own change. Then open a pull request from `testing` into `hagglebot`
on GitHub and ask RatChakraborty to review it.

If a key ever gets committed, tell the team and replace it at the provider straight away. Deleting it in
a later commit doesn't help, because the history is public.

## Part 9. Before submitting

- [ ] `hagglebot` is merged into `main`. Judges see `main`, and it has no license or code until then
- [ ] The MIT license shows in the **About** box on the repository page
- [ ] The demo video is public on YouTube and under 3 minutes. `docs/demo.md` has a script
- [ ] The Devpost entry has the phone number, site link, repository link and testing steps
- [ ] Every teammate has joined the project on Devpost
- [ ] Twilio has enough balance to last until February 16
- [ ] The entry is submitted before January 25, 5:00 pm Pacific

If this guide and the [official rules](https://twilio.devpost.com/rules) disagree, follow the rules.

---

## Using an AI coding assistant

Open the assistant in the repository folder and paste this. It can't make phone calls or create accounts,
so you still do those parts.

```
Read CLAUDE.md, docs/testing.md, docs/setup.md and docs/architecture.md.

I'm doing the live testing in docs/testing.md on the `testing` branch. Guide me through it one step at
a time. Wait for me to tell you what I heard or paste the server log before you move on.

When a test fails:
1. Find the cause in the code or the settings and explain it in plain words.
2. Make the smallest fix, and add a test that would have caught it.
3. Run the backend tests, ruff and the frontend build.
4. Tell me which live test to repeat.

Keep the rules in CLAUDE.md. In particular, never let the language model choose a price or see a
private limit. Never print, ask for or commit a key. I keep those in .env myself.

Keep docs/test-results.md up to date as we go. Show me the changes and let me run the commit and push
commands myself.
```
