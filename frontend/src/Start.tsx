import { type FormEvent, useState } from "react";
import { type Config, call, cents, dollars } from "./api";

export function Home({ config }: { config: Config }) {
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const practice = async (sample: string, direct: boolean) => {
    setBusy(true);
    setProblem("");
    try {
      const made = await call<{ token: string }>("/practice", { sample, email, direct });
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
          Tell your agent what you need and the most you'd pay. It finds who fits, bargains out loud while
          you listen, and moves on until a price works for both sides. Speak up any time and only your agent
          hears you.
        </p>
        <div className="quick doors">
          <a className="button" href="#/services">
            Find a service
          </a>
          <a className="button plain" href="#/offer">
            Offer a service
          </a>
        </div>
        {config.phone_number && (
          <p className="dial">
            Call <a href={`tel:${config.phone_number}`}>{config.phone_number}</a> and say what you need, “practice” to try it, or “challenge” to face the agent yourself.
          </p>
        )}
      </section>

      <section>
        <h2>Or practice on one of these</h2>
        <p className="quiet">The seller is simulated and has a secret lowest price.</p>
        <div className="tags">
          {Object.entries(config.samples).map(([id, item]) => (
            <article className="tag" key={id}>
              <span className="price">{dollars(item.asking_minor)}</span>
              <h3>{item.title}</h3>
              <p>{item.description}</p>
              <div className="quick">
                <button type="button" disabled={busy} onClick={() => practice(id, false)}>
                  Send my agent
                </button>
                <button
                  type="button"
                  className="plain"
                  disabled={busy}
                  onClick={() => practice(id, true)}
                >
                  Haggle it myself
                </button>
              </div>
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

      <section className="how">
        <h2>How your agent knows what to argue</h2>
        <dl>
          <dt>You brief it first</dt>
          <dd>
            Before the haggle, it asks for your limit and for anything on your side. Answer out loud or
            on your page: “Up to 230. I can pay cash tonight, but don't say I'm moving on Sunday.”
          </dd>
          <dt>It reads that back</dt>
          <dd>
            You hear what it will bring up and what it will keep quiet, and nothing starts until you say
            that's right. If something sounds like a weak spot, it stays quiet unless you say otherwise.
          </dd>
          <dt>It argues one point at a time</dt>
          <dd>
            A reason to pay less or more goes with an offer, where it helps most. Your points win people
            over. Only your limit and your choices set the price.
          </dd>
          <dt>It asks when it doesn't know</dt>
          <dd>
            If the other side wants to know something you never mentioned, your agent asks you in private
            and passes on your answer. It doesn't guess.
          </dd>
        </dl>
      </section>

      <section className="how">
        <h2>If the other person has no agent</h2>
        <p>
          <a href="#/new">List what you're selling</a> and send the link. They can brief an agent of
          their own, or talk to yours directly, by phone or in the browser. Your agent tells them that
          it's an AI and that you can hear them.
        </p>
      </section>

      <section className="how">
        <h2>What keeps it fair</h2>
        <dl>
          <dt>Your limit stays private</dt>
          <dd>
            Your agent never says it, and it varies where it opens and where it stops, so its offers
            don't point to the number. Someone who listens closely can still make a rough guess.
          </dd>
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
          <dt>Neither side gets squeezed</dt>
          <dd>
            When agents agree on a service at a price that leaves one side with little, the host moves it
            nearer the middle before anyone says yes.
          </dd>
          <dt>Plans change</dt>
          <dd>
            Either side can cancel on their page or by phone. A paid order is refunded in full, and after the
            free period the provider has to agree.
          </dd>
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
