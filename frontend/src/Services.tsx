import { type FormEvent, useCallback, useEffect, useState } from "react";
import {
  type Config,
  call,
  dollars,
  type Found,
  type Item,
  type Order,
  type Profile,
  type Request,
  type RequestCard,
  type ServiceCard,
} from "./api";
import { ItemList, Nearby, PlaceList } from "./Outside";
import { PhoneBox } from "./PhoneBox";
import { type Heard, usePhone } from "./phone";
import { RequestForm, ServiceForm, WHEN, WHERE } from "./ServiceForms";

const EXAMPLES = ["Deep clean this weekend for 150", "Math tutor online, 2 hours, 90 dollars", "Fix a leaking sink for under 160"];
const list = (parts: string[]) => parts.join(", ").toLowerCase();

function ServiceTag({ card, onPick, busy }: { card: ServiceCard; onPick: () => void; busy: boolean }) {
  return (
    <article className="tag">
      <span className="price">{dollars(card.total_minor)}</span>
      <h3>{card.name || card.title}</h3>
      <p>
        {card.title}. {card.about}
      </p>
      <ul className="facts">
        {card.unit === "hour" && <li>{dollars(card.price_minor)} an hour</li>}
        {card.over_minor > 0 && <li>{dollars(card.over_minor)} over your budget</li>}
        <li>
          {list(card.when.map((w) => WHEN[w]))}
          {card.where.length === 1 && card.where[0] === "remote" && ", online"}
        </li>
        <li>{card.cancel_hours ? `Cancel free for ${card.cancel_hours} hours` : "Cancelling takes their yes"}</li>
        {card.why.slice(1).map((why) => (
          <li key={why}>{why}</li>
        ))}
        {card.unsure.map((must) => (
          <li key={must}>Doesn't mention: {must}</li>
        ))}
        {card.ask_first && <li>Joins every haggle in person</li>}
        {card.simulated && <li>Simulated provider</li>}
      </ul>
      <button type="button" className={card.tried ? "plain" : ""} disabled={busy} onClick={onPick}>
        {card.tried ? "Haggle again" : "Haggle with them"}
      </button>
    </article>
  );
}

function Results({ found, onPick, busy }: { found: Found; onPick: (id: string) => void; busy: boolean }) {
  const groups: [string, ServiceCard[]][] = [
    ["In your budget", found.in_budget],
    ["Just over, but worth a haggle", found.close],
  ];
  if (!found.in_budget.length && !found.close.length)
    return (
      <p>
        Nobody fits yet.
        {found.too_dear > 0 && ` ${found.too_dear} cost well over your budget.`} Try other words, more days
        or a higher budget, or let providers find you.
      </p>
    );
  return (
    <>
      {groups.map(
        ([title, cards]) =>
          cards.length > 0 && (
            <div key={title}>
              <h3>{title}</h3>
              <div className="tags">
                {cards.map((card) => (
                  <ServiceTag key={card.id} card={card} busy={busy} onPick={() => onPick(card.id)} />
                ))}
              </div>
            </div>
          ),
      )}
      <p className="quiet">
        Best matches come first: how well the job fits, the price, the times, and the provider's record.
        {found.too_dear > 0 && ` ${found.too_dear} more cost well over your budget.`}
      </p>
    </>
  );
}

const open = async (token: string, id: string) => {
  const deal = await call<{ token: string }>("/market/me/haggle", { id }, token);
  location.hash = `#/me/${deal.token}`;
};

const wantsItem = /\b(buy|buying|purchase|for sale|second[- ]?hand|ebay)\b/i;

/** Search first. A profile is only needed once there is someone to haggle with. */
export function ServicesPage({ config }: { config: Config }) {
  const [text, setText] = useState("");
  // Hiring someone and buying a thing are separate searches, and eBay's listings stay on their own.
  const [buying, setBuying] = useState(false);
  const [items, setItems] = useState<Item[] | null>(null);
  const [heard, setHeard] = useState<Heard | null>(null);
  const [searched, setSearched] = useState("");
  const [found, setFound] = useState<(Found & { heard: Partial<Request> }) | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const clear = () => {
    setFound(null);
    setItems(null);
    setHeard(null);
    setPicked(null);
    setProblem("");
  };
  const search = async (words: string) => {
    const thing = config.items && (buying || wantsItem.test(words));
    clear();
    setBuying(thing);
    setSearched(words);
    setText(words);
    setBusy(true);
    try {
      if (thing) setItems((await call<{ items: Item[] }>("/outside/items", { text: words })).items);
      else setFound(await call("/market/search", { text: words }));
    } catch (error) {
      setProblem((error as Error).message);
    }
    setBusy(false);
  };
  // What the phone is reading out replaces a typed search.
  const show = useCallback((now: Heard) => {
    setPicked(null);
    setProblem("");
    setHeard(now);
    setBuying(Boolean(now.items));
    setItems(now.items ?? null);
    setFound(now.found ?? null);
    if (now.found?.heard.need) setText(now.found.heard.need);
  }, []);
  const joined = async (token: string) => {
    if (picked) {
      try {
        await open(token, picked);
        return;
      } catch {
        // The answers in the form ruled them out, so show who does fit.
      }
    }
    location.hash = `#/services/${token}`;
  };
  const card = found && [...found.in_budget, ...found.close].find((c) => c.id === picked);
  return (
    <>
      <header className="deal-head">
        <h1>{buying ? "What do you want to buy?" : "What do you need done?"}</h1>
        <p className="lead">
          {buying
            ? "Search what's on eBay by typing here or by talking to Hagglebot. You buy it there."
            : "Say it in your own words. Your agent finds who fits, haggles with them for you, and moves on to the next one until a price works for both of you."}
        </p>
      </header>
      <div className="room">
        <div>
          {config.items && (
            <fieldset className="choices kind">
              <legend className="unseen">What are you looking for?</legend>
              {[false, true].map((thing) => (
                <label key={String(thing)}>
                  <input
                    type="radio"
                    name="kind"
                    checked={buying === thing}
                    onChange={() => {
                      clear();
                      setBuying(thing);
                    }}
                  />
                  <span>{thing ? "Buy something" : "Hire someone"}</span>
                </label>
              ))}
            </fieldset>
          )}
          <form
            className="copy search"
            onSubmit={(event: FormEvent<HTMLFormElement>) => {
              event.preventDefault();
              search(text);
            }}
          >
            <input
              value={text}
              onChange={(e) => setText(e.target.value)}
              minLength={3}
              maxLength={300}
              required
              aria-label={buying ? "What do you want to buy?" : "What do you need done?"}
              placeholder={buying ? "Used road bike under 300" : "Deep clean on Saturday in Pittsburgh for under 150"}
            />
            <button type="submit" disabled={busy}>
              Search
            </button>
          </form>
          {!found && !items && !heard && !buying && (
            <div className="quick examples">
              {EXAMPLES.map((words) => (
                <button type="button" className="plain small" key={words} onClick={() => search(words)}>
                  {words}
                </button>
              ))}
            </div>
          )}
          {problem && <p className="problem" role="alert">{problem}</p>}
          {found && picked === null && (
            <div className="found">
              <Results found={found} busy={busy} onPick={setPicked} />
              <button type="button" className="plain" onClick={() => setPicked("")}>
                Set up my agent
              </button>
              {!heard && <Nearby key={searched} config={config} text={searched} />}
            </div>
          )}
          {picked === null && heard?.places && (
            <div className="found">
              <PlaceList places={heard.places} />
            </div>
          )}
          {items && (
            <div className="found">
              <ItemList items={items} tests={config.items_are_tests} />
            </div>
          )}
          {found && picked !== null && (
            <div className="found">
              <RequestForm
                start={{ ...found.heard, need: found.heard.need || text }}
                title={card ? `Brief your agent for ${card.name || card.title}` : "Brief your agent"}
                button={card ? "Start haggling" : "Save and see who fits"}
                onDone={joined}
              />
              <button type="button" className="plain" onClick={() => setPicked(null)}>
                Back to the results
              </button>
            </div>
          )}
          <p className="aside">
            Do you provide a service? <a href="#/offer">Put it in the marketplace</a>, and customers' agents
            come to yours.
          </p>
        </div>
        <DeskPhone config={config} onHeard={show} />
      </div>
    </>
  );
}

/** The same thing by voice, for customers and providers. */
function DeskPhone({ config, onHeard }: { config: Config; onHeard: (now: Heard) => void }) {
  const phone = usePhone("market");
  const { heard } = phone;
  useEffect(() => {
    if (heard) onHeard(heard);
  }, [heard, onHeard]);
  return (
    <PhoneBox
      phone={phone}
      who={(from) => (from === "me" ? "You" : from === "en-US" ? "Hagglebot" : "Provider's agent")}
      placeholder="Type instead of talking"
      hint="Pick up and say what you need or offer, or say browse to look around. Results show up on this page as you hear them."
    >
      {phone.page && (
        <a className="button" href={`#/services/${phone.page}`}>
          Open your page
        </a>
      )}
      {config.browser_phone && (
        <button type="button" className={phone.page ? "plain" : ""} onClick={phone.dial}>
          {phone.state === "ended" ? "Pick up again" : "Do it by voice"}
        </button>
      )}
      {config.phone_number && (
        <p className="quiet">
          Or call <a href={`tel:${config.phone_number}`}>{config.phone_number}</a>.
        </p>
      )}
    </PhoneBox>
  );
}

export function OfferPage() {
  return (
    <>
      <header className="deal-head">
        <h1>Let customers come to you</h1>
        <p className="lead">
          Set your range once. Your agent haggles with every customer who fits, and you get the finished order.
        </p>
      </header>
      <ServiceForm onDone={(token) => (location.hash = `#/services/${token}`)} />
    </>
  );
}

const STATE: Record<string, string> = {
  WAITING: "Agreed",
  PROBLEM: "Problem reported",
  COMPLETE: "Done",
  REFUNDED: "Cancelled and refunded",
  CANCELLED: "Cancelled",
  NO_DEAL: "No deal",
  DRAFT: "Waiting for someone to join",
};

function Orders({ orders }: { orders: Order[] }) {
  if (!orders.length) return null;
  return (
    <section>
      <h2>Your haggles and orders</h2>
      <ul className="orders">
        {orders.map((order) => (
          <li key={order.token}>
            <a href={`#/me/${order.token}`}>{order.with || order.title}</a>
            <span>{order.job[0] ?? order.title}</span>
            <strong>{order.price_minor ? dollars(order.price_minor) : ""}</strong>
            <span className="quiet">
              {STATE[order.state ?? order.status] ?? (order.status === "CANCELLED" ? "Stopped" : "Haggling now")}
              {order.simulated && ", simulated"}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function CustomerTag({ card, onPick, busy }: { card: RequestCard; onPick: () => void; busy: boolean }) {
  return (
    <article className="tag">
      <h3>{card.need}</h3>
      <ul className="facts">
        {card.when.length > 0 && <li>{list(card.when.map((w) => WHEN[w]))}</li>}
        {card.where.length > 0 && <li>{list(card.where.map((w) => WHERE[w]))}</li>}
        {card.area && <li>{card.area}</li>}
        {card.must.map((must) => (
          <li key={must}>Must include: {must}</li>
        ))}
        <li>Your usual price for this is {dollars(card.your_price_minor)}</li>
        <li>{card.answers_now ? "Their agent can start now" : "They'll be asked to join"}</li>
        {card.simulated && <li>Simulated customer</li>}
      </ul>
      <button type="button" className={card.tried ? "plain" : ""} disabled={busy} onClick={onPick}>
        {card.tried ? "Haggle again" : "Haggle for this job"}
      </button>
    </article>
  );
}

const ACTIVE = ["DRAFT", "NEGOTIATING", "PROPOSED"];

/** One customer's or provider's own page. */
export function ProfilePage({ token, config }: { token: string; config: Config }) {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [missing, setMissing] = useState(false);
  const [editing, setEditing] = useState(false);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(
    () => call<Profile>("/market/me", undefined, token).then(setProfile, () => setMissing(true)),
    [token],
  );
  const active = profile?.orders.some((o) => ACTIVE.includes(o.status)) ?? false;
  const booked = profile?.orders.some((o) => o.state === "WAITING") ?? false;
  useEffect(() => {
    load();
    // Orders come in by themselves, and faster while an agent is working down the list.
    const timer = window.setInterval(load, active ? 1500 : 10_000);
    return () => clearInterval(timer);
  }, [load, active]);
  if (missing) return <p className="problem" role="alert">This link doesn't match a profile.</p>;
  if (!profile) return <p className="quiet">Loading…</p>;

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
  const next = () =>
    run(async () => {
      const deal = await call<{ token: string }>("/market/me/next", {}, token);
      location.hash = `#/me/${deal.token}`;
    });
  const change = (paused: boolean) =>
    run(async () => {
      const { name, email, contact, service } = profile;
      const body = { name, email, contact, service: { ...service, paused } };
      setProfile(await call<Profile>("/market/me", body, token));
    });
  const leave = () =>
    run(async () => {
      await call("/market/me/delete", {}, token);
      location.hash = "#/services";
    });
  const saved = () => {
    setEditing(false);
    load();
  };
  const { request, service } = profile;
  return (
    <>
      <header className="deal-head">
        <h1>{request?.need ?? service?.title}</h1>
        {request && (
          <p>
            Up to {dollars(request.budget_minor)}, which only your agent knows.
            {request.when.length > 0 && ` ${request.when.map((w) => WHEN[w]).join(" or ")}.`}
            {request.area && ` ${request.area}.`}
            {request.must.length > 0 && ` Must include: ${request.must.join(", ")}.`}
          </p>
        )}
        {service && (
          <p>
            Usually {dollars(service.price_minor)}
            {service.unit === "hour" ? " an hour" : ""}. Your agent goes no lower than{" "}
            {dollars(service.floor_minor)}, which only it knows.
            {service.paused && " Hidden from search right now."}
          </p>
        )}
        <p className="quiet">
          This page is private, so save the link. By phone, key in{" "}
          <strong className="code">{profile.code}</strong> to pick up where you left off.
        </p>
        <div className="quick">
          <button type="button" className="plain small" onClick={() => setEditing(!editing)}>
            {editing ? "Stop editing" : "Change it"}
          </button>
          {service && (
            <button type="button" className="plain small" disabled={busy} onClick={() => change(!service.paused)}>
              {service.paused ? "Show me in search" : "Pause"}
            </button>
          )}
          <button type="button" className="plain small" disabled={busy} onClick={leave}>
            Delete
          </button>
        </div>
        {problem && <p className="problem" role="alert">{problem}</p>}
      </header>
      {editing && request && (
        <RequestForm start={request} who={profile} token={token} title="Change your request" button="Save" onDone={saved} />
      )}
      {editing && service && <ServiceForm start={service} who={profile} token={token} onDone={saved} />}
      <Orders orders={profile.orders} />
      {profile.found && !editing && (
        <section>
          <div className="heading">
            <h2>Who fits</h2>
            {profile.next && !booked && (
              <button type="button" disabled={busy || active} onClick={next}>
                Start with the best match
              </button>
            )}
          </div>
          <Results found={profile.found} busy={busy || active} onPick={(id) => run(() => open(token, id))} />
          {request && !profile.next && !booked && !(request.where.length === 1 && request.where[0] === "remote") && (
            <Nearby key={request.need + request.area} config={config} text={request.need} area={request.area} />
          )}
        </section>
      )}
      {profile.customers && !editing && (
        <section>
          <h2>Customers looking for this</h2>
          {profile.customers.length ? (
            <div className="tags">
              {profile.customers.map((card) => (
                <CustomerTag key={card.id} card={card} busy={busy} onPick={() => run(() => open(token, card.id))} />
              ))}
            </div>
          ) : (
            <p className="quiet">No open requests fit right now. Customers can already find you.</p>
          )}
        </section>
      )}
    </>
  );
}
