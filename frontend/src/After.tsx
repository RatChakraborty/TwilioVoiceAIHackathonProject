import { type FormEvent, useState } from "react";
import { type Config, call, dollars, type View } from "./api";

export const MODE: Record<string, string> = {
  simulated: " in a simulation, so no real money moved",
  stripe_test: " in Stripe test mode, so no real money moved",
  stripe: "",
};

export function Replay({ view }: { view: View }) {
  if (!view.replay.length) return null;
  return (
    <section className="panel replay">
      <h2>How the deal turned</h2>
      <ol>
        {view.replay.map((point) => (
          <li key={point.turn + point.text}>
            <span>Turn {point.turn}</span>
            <p>{point.text}</p>
          </li>
        ))}
      </ol>
    </section>
  );
}

interface Props {
  view: View;
  token: string;
  config: Config;
  onDone: (view: View) => void;
}

/** Everything after the yes: paying, handing over, getting paid, or giving the money back. */
export function Finish({ view, token, config, onDone }: Props) {
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [reporting, setReporting] = useState(false);
  const [refunding, setRefunding] = useState(false);
  const handoff = view.handoff;
  if (!handoff || !token) return null;

  const run = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setProblem("");
    try {
      await work();
    } catch (error) {
      setProblem((error as Error).message);
    }
    setBusy(false);
  };
  const send = (path: string, body: unknown = {}) =>
    run(async () => onDone(await call<View>(`/me/${path}`, body, token)));
  const pay = (payment: string) =>
    run(async () => {
      const next = await call<View>("/me/pay", { payment }, token);
      onDone(next);
      if (next.payment?.status === "PENDING" && next.payment.url) location.href = next.payment.url;
    });
  const connect = () =>
    run(async () => {
      const { url } = await call<{ url: string | null }>("/me/payout-account", {}, token);
      if (url) location.href = url;
      else onDone(await call<View>("/me", undefined, token));
    });

  const buying = view.viewer === "buyer";
  const paid = view.status === "PAID";
  const open = handoff.state === "WAITING" || handoff.state === "PROBLEM";
  const price = dollars(view.terms?.price_minor ?? 0);
  const payout = view.practice ? null : handoff.payout_id ? (
    <p>
      {dollars(handoff.payout_minor ?? 0)} was sent to your payout account
      {handoff.fee_minor ? `, after a ${dollars(handoff.fee_minor)} card fee` : ""}.
    </p>
  ) : view.me?.payout_ready && open ? (
    <p>Your payout account is ready.</p>
  ) : (
    <button type="button" disabled={busy} onClick={connect}>
      {view.me?.payout_ready ? "Send my payout" : "Set up my payout account"}
    </button>
  );

  return (
    <section className="panel">
      <h2>
        {handoff.state === "COMPLETE"
          ? "Handed over"
          : handoff.state === "REFUNDED"
            ? "Refunded"
            : handoff.state === "PROBLEM"
              ? "The buyer reported a problem"
              : "Finish the handoff"}
      </h2>

      {handoff.state === "REFUNDED" && <p>{price} is going back to the buyer's card.</p>}
      {handoff.state === "PROBLEM" && <p>“{handoff.note}”</p>}
      {handoff.state === "PROBLEM" && paid && (
        <p className="quiet">The payout is on hold until the buyer confirms or gets a refund.</p>
      )}

      {buying && open && (
        <>
          {!paid && (
            <div className="quick">
              {config.payments !== "stripe" && (
                <button type="button" disabled={busy} onClick={() => pay("test_card")}>
                  Pay {price} with a test card
                </button>
              )}
              {config.payments !== "simulated" && !view.practice && (
                <button type="button" disabled={busy} onClick={() => pay("card")}>
                  Pay {price} by card
                </button>
              )}
            </div>
          )}
          {paid && (
            <p>
              Your handoff code is <strong className="code big">{handoff.code}</strong>
              <br />
              {view.practice
                ? "In a real deal, you'd read it to the seller to release their money."
                : "Read it to the seller once you have the item. That releases their money."}
            </p>
          )}
          <div className="quick">
            <button type="button" className="plain" disabled={busy} onClick={() => send("received")}>
              I have the item
            </button>
            {handoff.state === "WAITING" && !reporting && (
              <button type="button" className="plain" onClick={() => setReporting(true)}>
                Something's wrong
              </button>
            )}
          </div>
          {reporting && handoff.state === "WAITING" && (
            <form
              className="copy"
              onSubmit={(event: FormEvent<HTMLFormElement>) => {
                event.preventDefault();
                send("problem", { note: String(new FormData(event.currentTarget).get("note")) });
              }}
            >
              <input
                name="note"
                required
                minLength={3}
                maxLength={300}
                placeholder="One leg is broken"
                aria-label="What went wrong?"
              />
              <button type="submit" disabled={busy}>
                Report it
              </button>
            </form>
          )}
        </>
      )}

      {!buying && open && (
        <>
          {!paid && <p>The buyer hasn't paid here, so settle up when you meet.</p>}
          {handoff.state === "WAITING" && (
            <form
              className="copy"
              onSubmit={(event: FormEvent<HTMLFormElement>) => {
                event.preventDefault();
                send("handoff-code", { code: String(new FormData(event.currentTarget).get("code")) });
              }}
            >
              <input
                name="code"
                required
                inputMode="numeric"
                maxLength={4}
                placeholder="Buyer's 4-digit code"
                aria-label="Buyer's 4-digit code"
              />
              <button type="submit" disabled={busy}>
                Confirm handoff
              </button>
            </form>
          )}
          {paid &&
            (refunding ? (
              <div className="quick">
                <button type="button" disabled={busy} onClick={() => send("refund")}>
                  Refund {price}
                </button>
                <button type="button" className="plain" onClick={() => setRefunding(false)}>
                  Keep the deal
                </button>
              </div>
            ) : (
              <button type="button" className="plain" onClick={() => setRefunding(true)}>
                Cancel and refund
              </button>
            ))}
        </>
      )}
      {!buying && paid && handoff.state !== "REFUNDED" && payout}
      {problem && <p className="problem" role="alert">{problem}</p>}
    </section>
  );
}
