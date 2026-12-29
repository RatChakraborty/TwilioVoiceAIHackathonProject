import { type FormEvent, useEffect, useState } from "react";
import { type Config, call, cents, dollars, type Market } from "./api";
import { Preferences, readValues, StyleField } from "./Preferences";

const STEP_MS = 650;

export function MarketPage({ config }: { config: Config }) {
  const [market, setMarket] = useState<Market | null>(null);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  if (market) return <Race market={market} onAgain={() => setMarket(null)} />;

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const limit = cents(String(form.get("limit")));
    if (limit === null || limit < 100) return setProblem("Enter your limit in dollars, such as 230.");
    setBusy(true);
    setProblem("");
    try {
      setMarket(
        await call<Market>("/market", {
          limit_minor: limit,
          values: readValues(form, config.samples.couch.issues),
          style: form.get("style"),
          email: String(form.get("email") ?? "").trim(),
        }),
      );
    } catch (error) {
      setProblem((error as Error).message);
    }
    setBusy(false);
  };
  return (
    <form className="panel" onSubmit={submit}>
      <h1>One agent, three sellers</h1>
      <p>
        Your agent haggles for three couches at once and brings back the best deal. All three
        sellers are simulated. Nothing is bought until you pick.
      </p>
      <label className="field">
        <span>The most you'd pay</span>
        <input name="limit" inputMode="decimal" required placeholder="230" />
      </label>
      <Preferences issues={config.samples.couch.issues} />
      <StyleField />
      <label className="field">
        <span>Email for your receipt (optional)</span>
        <input name="email" type="email" autoComplete="email" />
      </label>
      {problem && <p className="problem" role="alert">{problem}</p>}
      <button type="submit" disabled={busy}>
        Haggle with all three
      </button>
    </form>
  );
}

function Race({ market, onAgain }: { market: Market; onAgain: () => void }) {
  const [shown, setShown] = useState(1);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const over = shown >= market.steps.length;
  useEffect(() => {
    if (over) return;
    const timer = window.setTimeout(() => setShown(shown + 1), STEP_MS);
    return () => clearTimeout(timer);
  }, [shown, over]);
  const take = async (seller: string) => {
    setBusy(true);
    setProblem("");
    try {
      const deal = await call<{ token: string }>(`/market/${market.id}/take`, { seller });
      location.hash = `#/me/${deal.token}`;
    } catch (error) {
      setProblem((error as Error).message);
      setBusy(false);
    }
  };
  const best = market.sellers.find((s) => s.id === market.best);
  return (
    <>
      <header className="deal-head">
        <h1>
          {!over
            ? "Haggling with three sellers"
            : best?.terms
              ? `Best deal: ${best.title} for ${dollars(best.terms.price_minor)}`
              : "No seller could meet your limit"}
        </h1>
        <p className="quiet" role="status">
          {over
            ? "The best deal weighs the price and what each term is worth to you."
            : "When one seller agrees, your agent has to beat that deal at the other tables."}
        </p>
        <div className="quick">
          {over ? (
            <button type="button" className="plain" onClick={onAgain}>
              Start over
            </button>
          ) : (
            <button type="button" className="plain" onClick={() => setShown(market.steps.length)}>
              Skip to the end
            </button>
          )}
        </div>
        {problem && <p className="problem" role="alert">{problem}</p>}
      </header>
      <div className="stalls">
        {market.sellers.map((seller) => {
          const steps = market.steps.slice(0, shown).filter((s) => s.seller === seller.id);
          const won = over && seller.id === market.best;
          return (
            <article className={won ? "stall best" : "stall"} key={seller.id}>
              <h2>{seller.title}</h2>
              <p className="quiet">
                Asking {dollars(seller.asking_minor)}. {seller.description} Simulated seller.
              </p>
              {over &&
                (seller.terms ? (
                  <div className="offer">
                    <strong className="price">{dollars(seller.terms.price_minor)}</strong>
                    <p>{seller.package}</p>
                    <button
                      type="button"
                      className={won ? "" : "plain"}
                      disabled={busy}
                      onClick={() => take(seller.id)}
                    >
                      {won ? "Take the best deal" : "Take this one"}
                    </button>
                  </div>
                ) : (
                  <p className="offer">No deal here.</p>
                ))}
              <ol className="transcript">
                {steps.map((step, index) => (
                  <li key={`${seller.id}${index}`} className={step.role}>
                    <span>{step.role === "buyer" ? "Your agent" : "Seller's agent"}</span>
                    <p>{step.text}</p>
                  </li>
                ))}
              </ol>
            </article>
          );
        })}
      </div>
    </>
  );
}
