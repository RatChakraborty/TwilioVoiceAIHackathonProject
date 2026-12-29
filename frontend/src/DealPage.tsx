import { type FormEvent, useEffect, useState } from "react";
import { Finish, MODE, Replay } from "./After";
import { type Config, type Role, type View, call, cents, claimed, dollars, useDeal } from "./api";
import { OfferChart } from "./OfferChart";
import { canListen, usePhone } from "./phone";
import { Preferences, readValues, StyleField } from "./Preferences";

const DONE = ["ACCEPTED", "PAID", "NO_DEAL", "CANCELLED"];
const other = (role: Role): Role => (role === "buyer" ? "seller" : "buyer");

export function DealPage(props: { token?: string; dealId?: string; config: Config }) {
  const { token = "", dealId, config } = props;
  const { view, setView, missing } = useDeal({ token, deal_id: dealId });
  const phone = usePhone(token);
  const pending = view?.payment?.status === "PENDING";
  useEffect(() => {
    // Back from the card page. The server asks Stripe what really happened.
    if (token && pending) call<View>("/me/hold/refresh", {}, token).then(setView, () => {});
  }, [token, pending, setView]);

  if (missing) return <p className="problem" role="alert">This link doesn't match a deal.</p>;
  if (!view) return <p className="quiet">Loading…</p>;
  const role = view.viewer === "public" ? null : view.viewer;
  if (view.me?.invited) return <Invitation view={view} token={token} />;
  const done = DONE.includes(view.status);
  const started = view.moves.length > 0 || done;
  return (
    <>
      <header className="deal-head">
        <h1>{view.listing.title}</h1>
        <p>
          Asking {dollars(view.listing.asking_minor)}. {view.listing.description}
        </p>
        <Progress view={view} />
        {role && (
          <p className="quiet">
            <a href={`#/deal/${view.deal_id}`} target="_blank" rel="noreferrer">
              Open the view-only page
            </a>{" "}
            to show the haggle on a big screen. It has no private details.
          </p>
        )}
      </header>
      {done && <Result view={view} token={token} />}
      {done && <Finish view={view} token={token} config={config} onDone={setView} />}
      {done && <Replay view={view} />}
      <div className={role ? "room" : "room wide"}>
        <div>
          {started ? (
            <>
              <OfferChart view={view} />
              {/* On a browser call the handset already announces each line. */}
              <Transcript view={view} announce={phone.state !== "on"} />
            </>
          ) : role && !view.seated[role] ? (
            <Brief view={view} role={role} token={token} config={config} onDone={setView} />
          ) : (
            <Waiting view={view} role={role} />
          )}
        </div>
        {role && <Handset view={view} token={token} config={config} phone={phone} />}
      </div>
    </>
  );
}

/** The seller made this link, so the buyer swaps it for one the seller doesn't know. */
function Invitation({ view, token }: { view: View; token: string }) {
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const open = async () => {
    setBusy(true);
    try {
      const made = await call<{ token: string }>("/me/claim", {}, token);
      claimed.set(token, made.token);
      location.replace(`#/me/${made.token}`);
    } catch (error) {
      setProblem((error as Error).message);
      setBusy(false);
    }
  };
  return (
    <section className="panel">
      <h1>{view.listing.title}</h1>
      <p>
        Asking {dollars(view.listing.asking_minor)}. {view.listing.description}
      </p>
      <p>
        You're invited to haggle for this as the buyer. Opening your page gives you a new link and
        turns this one off, so the seller can't see your limit.
      </p>
      {problem && <p className="problem" role="alert">{problem}</p>}
      <button type="button" disabled={busy} onClick={open}>
        Open my private page
      </button>
      <p className="quiet">Are you the seller? Leave this for your buyer to press.</p>
    </section>
  );
}

function Progress({ view }: { view: View }) {
  const text: Record<string, string> = {
    DRAFT: "Getting ready",
    NEGOTIATING: view.paused ? "Paused while someone talks to their agent" : "Haggling live",
    PROPOSED: "Waiting for both people to say yes",
    ACCEPTED: "Deal agreed",
    PAID: "Deal agreed and paid",
    NO_DEAL: "No deal",
    CANCELLED: "Stopped without a deal",
  };
  return (
    <p className={`status ${view.status.toLowerCase()}`} role="status">
      {text[view.status]}
    </p>
  );
}

function Waiting({ view, role }: { view: View; role: Role | null }) {
  const them = role && other(role);
  let text = "The haggle starts when both people have briefed their agents.";
  if (role && them) {
    if (view.payment?.status === "PENDING") text = "Finish the card page to start.";
    else if (!view.connected[role] && !view.mandate?.auto_close)
      text = "Your agent is briefed. Pick up the phone to start.";
    else if (!view.seated[them]) text = `Your agent is ready. The ${them} is still getting set up.`;
    else text = `Your agent is ready. Waiting for the ${them} to pick up.`;
  }
  return (
    <section className="panel">
      <h2>{text}</h2>
      {view.payment?.status === "PENDING" && view.payment.url && (
        <a className="button" href={view.payment.url}>
          Open the card page
        </a>
      )}
      {role && view.mandate && (
        <p className="quiet">
          Your private limit is {dollars(view.mandate.limit_minor)}. The other side never sees it.
        </p>
      )}
    </section>
  );
}

interface BriefProps {
  view: View;
  role: Role;
  token: string;
  config: Config;
  onDone: (view: View) => void;
}

function Brief({ view, role, token, config, onDone }: BriefProps) {
  const [handsOff, setHandsOff] = useState(false);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const buying = role === "buyer";
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const text = (name: string) => String(form.get(name) ?? "").trim();
    const limit = cents(text("limit"));
    if (limit === null || limit < 100) return setProblem("Enter your limit in dollars, such as 230.");
    setBusy(true);
    setProblem("");
    try {
      await call("/me/contact", { name: text("name"), email: text("email") }, token);
      const next = await call<View>(
        "/me/mandate",
        {
          limit_minor: limit,
          values: readValues(form, view.listing.issues),
          style: text("style"),
          auto_close: handsOff,
          payment: buying && !view.practice ? text("payment") : "none",
        },
        token,
      );
      onDone(next);
      if (next.payment?.status === "PENDING" && next.payment.url) location.href = next.payment.url;
    } catch (error) {
      setProblem((error as Error).message);
      setBusy(false);
    }
  };
  return (
    <form className="panel" onSubmit={submit}>
      <h2>Brief your agent</h2>
      <p className="quiet">
        Fill this in, or pick up the phone and answer out loud. The other side never sees it.
      </p>
      <label className="field">
        <span>{buying ? "The most you'd pay" : "The least you'd accept"}</span>
        <input name="limit" inputMode="decimal" required placeholder={buying ? "230" : "180"} />
      </label>
      <Preferences issues={view.listing.issues} />
      <StyleField />
      <label className="check">
        <input type="checkbox" checked={handsOff} onChange={(e) => setHandsOff(e.target.checked)} />
        <span>
          Hands-off mode. Close any deal inside these limits without asking me again. I don't need to
          be on the call.
        </span>
      </label>
      {buying && !view.practice && (
        <label className="field">
          <span>Payment</span>
          <select name="payment" defaultValue={config.payments === "stripe" ? "card" : "test_card"}>
            {config.payments !== "stripe" && (
              <option value="test_card">Hold my limit on a ready-made test card</option>
            )}
            {config.payments === "stripe_test" && (
              <option value="card">Enter a Stripe test card myself</option>
            )}
            {config.payments === "stripe" && <option value="card">Hold my limit on my card</option>}
            <option value="none">Pay in person</option>
          </select>
        </label>
      )}
      <div className="pair">
        <label className="field">
          <span>Your name</span>
          <input name="name" maxLength={60} defaultValue={view.me?.name} autoComplete="given-name" />
        </label>
        <label className="field">
          <span>Email for the final deal</span>
          <input name="email" type="email" defaultValue={view.me?.email} autoComplete="email" />
        </label>
      </div>
      {problem && <p className="problem" role="alert">{problem}</p>}
      <button type="submit" disabled={busy}>
        {handsOff ? "Let my agent handle it" : "Brief my agent"}
      </button>
    </form>
  );
}

function Transcript({ view, announce }: { view: View; announce: boolean }) {
  if (!view.lines.length) return null;
  return (
    <ol
      className="transcript"
      aria-label="What the agents said"
      aria-live={announce ? "polite" : "off"}
    >
      {view.lines.map((line) => (
        <li key={line.turn} className={line.role}>
          <span>{line.role === "buyer" ? "Buyer's agent" : "Seller's agent"}</span>
          <p>{line.text}</p>
        </li>
      ))}
    </ol>
  );
}

function Result({ view, token }: { view: View; token: string }) {
  if (!view.terms || !["ACCEPTED", "PAID"].includes(view.status))
    return (
      <section className="result">
        <h2>No deal this time</h2>
        <p>Nobody was charged.</p>
      </section>
    );
  const price = view.terms.price_minor;
  const saved = view.listing.asking_minor - price;
  const terms = view.listing.issues
    .map((i) => i.options.find((o) => o.id === view.terms?.options[i.id])?.phrase)
    .filter(Boolean)
    .join(", ");
  const held = view.payment?.amount_minor ?? 0;
  const released = held - (view.payment?.captured_minor ?? 0);
  return (
    <section className="result won">
      <h2>Deal at {dollars(price)}</h2>
      <p>
        {terms}
        {saved > 0 && `. That's ${dollars(saved)} below asking`}.
      </p>
      {view.status === "PAID" && (
        <p>
          Paid{MODE[view.payment?.provider ?? ""]}
          {released > 0 && `, and ${dollars(released)} of the hold was released`}.
          {view.payment?.id && ` Receipt ${view.payment.id}.`}
        </p>
      )}
      {view.mail === "sent" && <p>The terms and receipt are in your inbox.</p>}
      {view.mail === "saved" && (
        <p>Your email was written but not sent, because no mail account is connected yet.</p>
      )}
      {view.mail === "failed" && <p>The email couldn't be sent. This page has the full deal.</p>}
      {view.reveal && (
        <p className="reveal">
          The simulated seller would have gone down to {dollars(view.reveal.seller)} for its
          favourite terms.
        </p>
      )}
      {token && (
        <a className="button plain" href="#/">
          Haggle again
        </a>
      )}
    </section>
  );
}

interface HandsetProps {
  view: View;
  token: string;
  config: Config;
  phone: ReturnType<typeof usePhone>;
}

function Handset({ view, token, config, phone }: HandsetProps) {
  const [text, setText] = useState("");
  const role = view.viewer as Role;
  const mine = role === "buyer" ? "en-US" : "en-GB";
  const live = phone.state === "on";
  const send = (words: string) => {
    phone.say(words);
    setText("");
  };
  const quick =
    view.asking
      ? ["Yes", "No thanks"]
      : view.status === "NEGOTIATING"
        ? ["Hold firm", "Take that deal", "Walk away"]
        : [];
  if (DONE.includes(view.status) && phone.state === "idle") return null;
  return (
    <aside className="handset" aria-label="Your phone">
      <div className="handset-top">
        <strong>Your phone</strong>
        {live && (
          <button type="button" className="plain small" onClick={phone.mute} aria-pressed={phone.muted}>
            {phone.muted ? "Sound off" : "Sound on"}
          </button>
        )}
      </div>
      <div className="screen" aria-live="polite" ref={(el) => void el?.scrollTo(0, el.scrollHeight)}>
        {phone.said.length === 0 && (
          <p className="quiet">
            Pick up to hear both agents. Whatever you say here goes only to your own agent.
          </p>
        )}
        {phone.said.map((line) => (
          <p
            key={line.id}
            className={`said ${line.from === "me" ? "me" : line.from === "en-US" ? "buyer" : "seller"}`}
          >
            <small>
              {line.from === "me"
                ? "You, in private"
                : line.from === mine
                  ? "Your agent"
                  : "Their agent"}
            </small>
            {line.text}
          </p>
        ))}
      </div>
      {live ? (
        <>
          {quick.length > 0 && (
            <div className="quick">
              {quick.map((words) => (
                <button type="button" className="plain small" key={words} onClick={() => send(words)}>
                  {words}
                </button>
              ))}
            </div>
          )}
          <form
            className="copy"
            onSubmit={(e) => {
              e.preventDefault();
              send(text);
            }}
          >
            <input
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder="Whisper to your agent"
              aria-label="Whisper to your agent"
            />
            <button type="submit">Send</button>
          </form>
          {canListen && (
            <button
              type="button"
              className={phone.listening ? "talk on" : "talk"}
              onClick={phone.listening ? phone.stopTalking : phone.talk}
            >
              {phone.listening ? "Listening, tap when done" : "Tap to talk"}
            </button>
          )}
          <button type="button" className="plain" onClick={phone.hangUp}>
            Hang up
          </button>
        </>
      ) : (
        !DONE.includes(view.status) && (
          <>
            {config.browser_phone && (
              <button type="button" onClick={phone.dial}>
                {phone.state === "ended" ? "Pick up again" : "Pick up here"}
              </button>
            )}
            {config.phone_number && (
              <p className="quiet">
                Or call <a href={`tel:${config.phone_number}`}>{config.phone_number}</a> and key in{" "}
                <strong className="code">{view.me?.code}</strong>
              </p>
            )}
            {config.outbound_calls && <CallMe token={token} />}
          </>
        )
      )}
    </aside>
  );
}

function CallMe({ token }: { token: string }) {
  const [note, setNote] = useState("");
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const digits = String(new FormData(event.currentTarget).get("phone")).replace(/[^\d]/g, "");
    const phone = `+${digits.length === 10 ? "1" : ""}${digits}`;
    try {
      await call("/me/call", { phone, consent: true }, token);
      setNote("Calling you now.");
    } catch (error) {
      setNote((error as Error).message);
    }
  };
  return (
    <form onSubmit={submit}>
      <div className="copy">
        <input name="phone" type="tel" autoComplete="tel" aria-label="Your phone number" required />
        <button type="submit" className="plain">
          Call me
        </button>
      </div>
      <p className="quiet">{note || "You'll get a call from an AI agent about this deal only."}</p>
    </form>
  );
}
