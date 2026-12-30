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
  const [cancelling, setCancelling] = useState(false);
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

  const paid = view.status === "PAID";
  const open = handoff.state === "WAITING" || handoff.state === "PROBLEM";
  const buying = view.viewer === "buyer";
  const price = dollars(view.terms?.price_minor ?? 0);
  const service = view.listing.kind === "service";
  const them = service ? (buying ? "provider" : "customer") : buying ? "seller" : "buyer";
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
          ? service
            ? "Job done"
            : "Handed over"
          : handoff.state === "REFUNDED"
            ? "Cancelled and refunded"
            : handoff.state === "CANCELLED"
              ? "Cancelled"
              : handoff.state === "PROBLEM"
              ? `The ${service ? "customer" : "buyer"} reported a problem`
              : service
                ? "Your order"
                : "Finish the handoff"}
      </h2>

      {handoff.state === "REFUNDED" && <p>{price} is going back to the {service ? "customer" : "buyer"}'s card.</p>}
      {handoff.state === "CANCELLED" && <p>Nobody was charged.</p>}
      {handoff.cancelled_by && (
        <p className="quiet">
          {handoff.cancelled_by === view.viewer ? "You cancelled it" : `The ${them} cancelled it`}
          {handoff.cancel_reason ? `: “${handoff.cancel_reason}”` : "."}
        </p>
      )}
      {handoff.state === "PROBLEM" && <p>“{handoff.note}”</p>}
      {handoff.state === "PROBLEM" && paid && (
        <p className="quiet">The payout is on hold until the {service ? "customer" : "buyer"} confirms or gets a refund.</p>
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
              Your {service ? "job" : "handoff"} code is <strong className="code big">{handoff.code}</strong>
              <br />
              {view.practice
                ? `In a real deal, you'd read it to the ${them} to release their money.`
                : `Read it to the ${them} once ${service ? "the job is done" : "you have the item"}. That releases their money.`}
            </p>
          )}
          <div className="quick">
            <button type="button" className="plain" disabled={busy} onClick={() => send("received")}>
              {service ? "The job is done" : "I have the item"}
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
          {!paid && <p>The {them} hasn't paid here, so settle up when you meet.</p>}
          {handoff.state === "WAITING" && view.with_sample && (
            <button type="button" disabled={busy} onClick={() => send("handoff-code", { code: "" })}>
              {service ? "Mark it done" : "Confirm handoff"}
            </button>
          )}
          {handoff.state === "WAITING" && !view.with_sample && (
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
                placeholder={`${them[0].toUpperCase()}${them.slice(1)}'s 4-digit code`}
                aria-label={`${them[0].toUpperCase()}${them.slice(1)}'s 4-digit code`}
              />
              <button type="submit" disabled={busy}>
                {service ? "Mark it done" : "Confirm handoff"}
              </button>
            </form>
          )}
        </>
      )}
      {!buying && paid && handoff.state !== "REFUNDED" && payout}
      {open && handoff.cancel_asked && buying && (
        <p>You asked to cancel. The order stands until the {them} agrees.</p>
      )}
      {open && handoff.cancel_refused && <p className="quiet">The {service ? "provider" : "seller"} didn't agree to cancel.</p>}
      {open && handoff.cancel_asked && !buying && (
        <>
          <p>
            The {them} asked to cancel{handoff.cancel_reason ? `: “${handoff.cancel_reason}”` : "."} They're past the free
            period, so it's up to you.
          </p>
          <div className="quick">
            <button type="button" disabled={busy} onClick={() => send("cancel/answer", { agree: true })}>
              Agree and refund {price}
            </button>
            <button type="button" className="plain" disabled={busy} onClick={() => send("cancel/answer", { agree: false })}>
              Keep the order
            </button>
          </div>
        </>
      )}
      {open && !handoff.cancel_asked && !(handoff.cancel_refused && buying) && !cancelling && (
        <button type="button" className="plain" onClick={() => setCancelling(true)}>
          Cancel {service ? "this order" : "the deal"}
        </button>
      )}
      {open && !handoff.cancel_asked && cancelling && (
        <form
          className="stack"
          onSubmit={(event: FormEvent<HTMLFormElement>) => {
            event.preventDefault();
            const reason = String(new FormData(event.currentTarget).get("reason") ?? "");
            setCancelling(false);
            send("cancel", { reason });
          }}
        >
          <p>
            {view.can_cancel === "ask"
              ? `The free period is over, so the ${them} has to agree.`
              : paid
                ? buying
                  ? `You'll get ${price} back.`
                  : `The ${them} gets ${price} back.`
                : "Nobody has been charged."}
          </p>
          <input name="reason" maxLength={300} placeholder="Reason (optional)" aria-label="Reason (optional)" />
          <div className="quick">
            <button type="submit" disabled={busy}>
              {view.can_cancel === "ask" ? "Ask to cancel" : paid ? `Cancel and refund ${price}` : "Cancel it"}
            </button>
            <button type="button" className="plain" onClick={() => setCancelling(false)}>
              Keep it
            </button>
          </div>
        </form>
      )}
      {problem && <p className="problem" role="alert">{problem}</p>}
    </section>
  );
}
