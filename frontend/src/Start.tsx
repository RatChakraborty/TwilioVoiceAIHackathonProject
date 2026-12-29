import { type FormEvent, useState } from "react";
import { type Config, call, cents, dollars } from "./api";

export function Home({ config }: { config: Config }) {
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const practice = async (sample: string) => {
    setBusy(true);
    setProblem("");
    try {
      const made = await call<{ token: string }>("/practice", { sample, email });
      location.hash = `#/me/${made.token}`;
    } catch (error) {
      setProblem((error as Error).message);
      setBusy(false);
    }
  };
  return (
    <>
      <section className="hero">
        <h1>
          Your agent haggles.
          <br />
          You listen in.
        </h1>
        <p className="lead">
          Tell your agent the most you'd pay. It calls the other side's agent, and you both hear
          them bargain out loud. Speak up any time and only your own agent hears you.
        </p>
        {config.phone_number && (
          <p className="dial">
            Call <a href={`tel:${config.phone_number}`}>{config.phone_number}</a> and say “practice”.
          </p>
        )}
      </section>

      <section>
        <h2>Haggle for one of these now</h2>
        <p className="quiet">The seller is simulated and has a secret lowest price.</p>
        <div className="tags">
          {Object.entries(config.samples).map(([id, item]) => (
            <article className="tag" key={id}>
              <span className="price">{dollars(item.asking_minor)}</span>
              <h3>{item.title}</h3>
              <p>{item.description}</p>
              <button type="button" disabled={busy} onClick={() => practice(id)}>
                Haggle for it
              </button>
            </article>
          ))}
        </div>
        <label className="field narrow">
          <span>Email for your receipt (optional)</span>
          <input
            type="email"
            value={email}
            autoComplete="email"
            onChange={(e) => setEmail(e.target.value)}
          />
        </label>
        {problem && <p className="problem" role="alert">{problem}</p>}
      </section>

      <section className="panel">
        <h2>Or send your agent to three sellers at once</h2>
        <p>It haggles for three couches together and brings you the best deal to approve.</p>
        <a className="button" href="#/market">
          Shop around
        </a>
      </section>

      <section className="how">
        <h2>What keeps it fair</h2>
        <dl>
          <dt>Your limit stays private</dt>
          <dd>The part that talks is never told your limit, so it can't let it slip.</dd>
          {config.private_whispers && (
            <>
              <dt>Your whispers stay here</dt>
              <dd>
                A small model on our own server works out what you meant. Your words aren't sent to an
                AI company.
              </dd>
            </>
          )}
          <dt>Code sets every price</dt>
          <dd>The AI only finds the words. Each offer is checked before it's spoken.</dd>
          <dt>No bluffing about facts</dt>
          <dd>Agents bargain hard, but they can't invent another buyer or a fake deadline.</dd>
          <dt>Both people say yes</dt>
          <dd>A deal needs a yes from each side to exactly the same terms.</dd>
        </dl>
      </section>
    </>
  );
}

export function NewDeal() {
  const [problem, setProblem] = useState("");
  const [own, setOwn] = useState(0);
  const [made, setMade] = useState<{ token: string; buyer_token: string } | null>(null);
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const text = (name: string) => String(form.get(name) ?? "").trim();
    const asking = cents(text("asking"));
    if (asking === null || asking < 100) return setProblem("Enter an asking price such as 250.");
    const terms = Array.from({ length: own }, (_, i) => ({
      label: text(`term-${i}`),
      options: [text(`first-${i}`), text(`second-${i}`)],
    })).filter((term) => term.label);
    try {
      setMade(
        await call("/deals", {
          title: text("title"),
          description: text("description"),
          asking_minor: asking,
          facts: text("facts").split("\n").map((f) => f.trim()).filter(Boolean),
          standard: ["pickup", "handoff"].filter((id) => form.get(id) === "on"),
          terms,
          name: text("name"),
          email: text("email"),
        }),
      );
    } catch (error) {
      setProblem((error as Error).message);
    }
  };
  if (made) {
    const link = `${location.origin}/#/me/${made.buyer_token}`;
    return (
      <section className="panel">
        <h1>Send this link to your buyer</h1>
        <p>
          Share it only with them. It works once, and then they get a private link that you can't
          open.
        </p>
        <CopyLink link={link} />
        <a className="button" href={`#/me/${made.token}`}>
          Go to my page
        </a>
      </section>
    );
  }
  return (
    <form className="panel" onSubmit={submit}>
      <h1>Sell something</h1>
      <label className="field">
        <span>What is it?</span>
        <input name="title" required minLength={2} maxLength={80} placeholder="Oak desk" />
      </label>
      <label className="field">
        <span>Asking price</span>
        <input name="asking" required inputMode="decimal" placeholder="250" />
      </label>
      <label className="field">
        <span>Description</span>
        <textarea name="description" maxLength={600} rows={2} />
      </label>
      <label className="field">
        <span>True facts your agent may use, one per line</span>
        <textarea name="facts" rows={3} placeholder="It has been in a smoke-free home." />
      </label>
      <fieldset>
        <legend>What can the agents trade besides price?</legend>
        <label className="check">
          <input type="checkbox" name="pickup" defaultChecked /> Pickup tonight or on Saturday
        </label>
        <label className="check">
          <input type="checkbox" name="handoff" defaultChecked /> Delivery or collection
        </label>
        {Array.from({ length: own }, (_, i) => (
          <div className="own" key={i}>
            <label className="field">
              <span>Your term</span>
              <input name={`term-${i}`} required minLength={2} maxLength={40} placeholder="Chair" />
            </label>
            <label className="field">
              <span>First choice</span>
              <input
                name={`first-${i}`}
                required
                minLength={2}
                maxLength={50}
                placeholder="Chair included"
              />
            </label>
            <label className="field">
              <span>Second choice</span>
              <input
                name={`second-${i}`}
                required
                minLength={2}
                maxLength={50}
                placeholder="No chair"
              />
            </label>
          </div>
        ))}
        <div className="quick">
          {own < 2 && (
            <button type="button" className="plain small" onClick={() => setOwn(own + 1)}>
              Add your own term
            </button>
          )}
          {own > 0 && (
            <button type="button" className="plain small" onClick={() => setOwn(own - 1)}>
              Remove the last one
            </button>
          )}
        </div>
      </fieldset>
      <div className="pair">
        <label className="field">
          <span>Your name</span>
          <input name="name" maxLength={60} autoComplete="given-name" />
        </label>
        <label className="field">
          <span>Email for the final deal</span>
          <input name="email" type="email" autoComplete="email" />
        </label>
      </div>
      {problem && <p className="problem" role="alert">{problem}</p>}
      <button type="submit">Create the deal</button>
    </form>
  );
}

function CopyLink({ link }: { link: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="copy">
      <input readOnly value={link} aria-label="Buyer's link" onFocus={(e) => e.target.select()} />
      <button
        type="button"
        className="plain"
        onClick={() => navigator.clipboard.writeText(link).then(() => setCopied(true))}
      >
        {copied ? "Copied" : "Copy"}
      </button>
    </div>
  );
}
