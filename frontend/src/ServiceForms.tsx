import { type FormEvent, type ReactNode, useState } from "react";
import { call, cents, type Profile, type Request, type Service, type When, type Where } from "./api";

export const WHEN: Record<When, string> = {
  weekday: "Weekdays",
  evening: "Evenings",
  weekend: "Weekends",
};
export const WHERE: Record<Where, string> = {
  visit: "At the customer's place",
  shop: "At the provider's shop",
  remote: "Online",
};
const names = <T extends string>(all: Record<T, string>) => Object.keys(all) as T[];
const rows = (text: string) =>
  text
    .split("\n")
    .map((row) => row.trim())
    .filter(Boolean);
const money = (minor?: number) => (minor ? String(minor / 100) : "");

/** Reads typed dollars, or throws a message for the person. */
function amount(form: FormData, name: string, what: string, least = 100): number {
  const value = cents(String(form.get(name) ?? ""));
  if (value === null || value < least) throw new Error(`Enter ${what} in dollars, such as 120.`);
  return value;
}

interface Contact {
  name?: string;
  email?: string;
  contact?: string;
}

function ContactFields({ who, about }: { who: Contact; about: string }) {
  return (
    <fieldset>
      <legend>How to reach you</legend>
      <div className="pair">
        <label className="field">
          <span>Your name</span>
          <input name="name" maxLength={60} defaultValue={who.name} placeholder={about} required />
        </label>
        <label className="field">
          <span>Email for orders and changes</span>
          <input name="email" type="email" autoComplete="email" defaultValue={who.email} />
        </label>
      </div>
      <label className="field">
        <span>Phone or address for the other side</span>
        <input name="contact" maxLength={100} defaultValue={who.contact} aria-describedby="contact-hint" />
        <small id="contact-hint">They only see this once you both agree on a deal.</small>
      </label>
    </fieldset>
  );
}

function AgentFields({ say, keep, style, examples }: {
  say?: string[];
  keep?: string[];
  style?: string;
  examples: [string, string];
}) {
  return (
    <>
      <label className="field">
        <span>What can your agent say to help your case?</span>
        <textarea name="say" rows={2} maxLength={640} defaultValue={say?.join("\n")} placeholder={examples[0]} />
      </label>
      <label className="field">
        <span>Anything it should keep to itself?</span>
        <textarea name="keep" rows={2} maxLength={640} defaultValue={keep?.join("\n")} placeholder={examples[1]} />
      </label>
      <label className="field">
        <span>How should your agent haggle?</span>
        <select name="style" defaultValue={style ?? "friendly"}>
          <option value="friendly">Friendly, settles sooner</option>
          <option value="charming">Charming, takes its time</option>
          <option value="tough">Tough, gives up little</option>
        </select>
      </label>
    </>
  );
}

function Checks({ legend, name, options, on, note }: {
  legend: string;
  name: string;
  options: Record<string, string>;
  on: string[];
  note?: string;
}) {
  return (
    <fieldset>
      <legend>{legend}</legend>
      <div className="choices">
        {names(options).map((id) => (
          <label key={id}>
            <input type="checkbox" name={name} value={id} defaultChecked={on.includes(id)} />
            <span>{options[id]}</span>
          </label>
        ))}
      </div>
      {note && <p className="quiet">{note}</p>}
    </fieldset>
  );
}

interface FormProps {
  title: string;
  button: string;
  // Set when changing a profile that exists.
  token?: string;
  onDone: (token: string) => void;
  read: (form: FormData) => { service: Service } | { request: Request };
  children: ReactNode;
}

function ProfileForm({ title, button, token = "", onDone, read, children }: FormProps) {
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const text = (name: string) => String(form.get(name) ?? "").trim();
    setBusy(true);
    setProblem("");
    try {
      const body = {
        ...read(form),
        name: text("name"),
        email: text("email"),
        contact: text("contact"),
      };
      if (token) {
        await call<Profile>("/market/me", body, token);
        onDone(token);
      } else onDone((await call<{ token: string }>("/market/profiles", body)).token);
    } catch (error) {
      setProblem((error as Error).message);
    }
    setBusy(false);
  };
  return (
    <form className="panel" onSubmit={submit}>
      <h2>{title}</h2>
      {children}
      {problem && <p className="problem" role="alert">{problem}</p>}
      <button type="submit" disabled={busy}>
        {button}
      </button>
    </form>
  );
}

interface RequestFormProps {
  start: Partial<Request>;
  who?: Contact;
  title: string;
  button: string;
  token?: string;
  onDone: (token: string) => void;
}

export function RequestForm({ start, who = {}, title, button, token, onDone }: RequestFormProps) {
  const read = (form: FormData) => {
    const text = (name: string) => String(form.get(name) ?? "").trim();
    const request: Request = {
      need: text("need"),
      // A changed description may be about another trade, so the server looks again.
      trade: text("need") === start.need ? (start.trade ?? "") : "",
      budget_minor: amount(form, "budget", "the most you'd pay"),
      hours: Number(text("hours")) || 2,
      when: form.getAll("when") as When[],
      where: form.getAll("where") as Where[],
      area: text("area"),
      must: rows(text("must")),
      say: rows(text("say")),
      keep: rows(text("keep")),
      style: text("style") as Request["style"],
      hands_off: form.get("hands_off") === "on",
      open: form.get("open") === "on",
    };
    return { request };
  };
  return (
    <ProfileForm title={title} button={button} token={token} onDone={onDone} read={read}>
      <label className="field">
        <span>What do you need done?</span>
        <input name="need" required minLength={3} maxLength={160} defaultValue={start.need} />
      </label>
      <div className="pair">
        <label className="field">
          <span>The most you'd pay for the whole job</span>
          <input name="budget" inputMode="decimal" required defaultValue={money(start.budget_minor)} placeholder="150" />
          <small>Private. Providers never see it.</small>
        </label>
        <label className="field">
          <span>About how many hours?</span>
          <input name="hours" type="number" min={1} max={40} defaultValue={start.hours ?? 2} />
          <small>Used when a provider charges by the hour.</small>
        </label>
      </div>
      <Checks legend="When works for you?" name="when" options={WHEN} on={start.when ?? []} note="Leave all of them off if any time is fine." />
      <Checks legend="Where?" name="where" options={{ ...WHERE, visit: "At my place" }} on={start.where ?? []} />
      <label className="field">
        <span>City or ZIP code</span>
        <input name="area" maxLength={60} defaultValue={start.area} placeholder="Pittsburgh" />
      </label>
      <label className="field">
        <span>What must it include? One per line.</span>
        <textarea name="must" rows={2} maxLength={640} defaultValue={start.must?.join("\n")} placeholder="Supplies included" />
      </label>
      <details>
        <summary>What your agent says, and how it haggles</summary>
        <div className="stack">
          <AgentFields {...start} examples={["I can pay on the day\nIt could become a regular job", "I need it before Friday"]} />
        </div>
      </details>
      <label className="check">
        <input type="checkbox" name="hands_off" defaultChecked={start.hands_off} />
        <span>Hands-off. Close any deal inside my budget, and move on to the next provider without asking me.</span>
      </label>
      <label className="check">
        <input type="checkbox" name="open" defaultChecked={start.open} />
        <span>Let providers find me too. They see the job, never my budget or my name.</span>
      </label>
      <ContactFields who={who} about="Kim" />
    </ProfileForm>
  );
}

interface ServiceFormProps {
  start?: Service;
  who?: Contact;
  token?: string;
  onDone: (token: string) => void;
}

export function ServiceForm({ start, who = {}, token, onDone }: ServiceFormProps) {
  const read = (form: FormData) => {
    const text = (name: string) => String(form.get(name) ?? "").trim();
    const extra = <T extends string>(field: string) =>
      Object.fromEntries(
        form.getAll(field).map((id) => {
          const typed = text(`extra-${id}`);
          return [id, typed ? amount(form, `extra-${id}`, "the extra cost", 0) : 0];
        }),
      ) as Partial<Record<T, number>>;
    const when = extra<When>("when");
    const where = extra<Where>("where");
    if (!Object.keys(when).length) throw new Error("Pick at least one time that you work.");
    if (!Object.keys(where).length) throw new Error("Pick at least one way that you work.");
    const service: Service = {
      title: text("title"),
      about: text("about"),
      trade: text("title") === start?.title ? start.trade : "",
      price_minor: amount(form, "price", "your usual price"),
      unit: text("unit") as Service["unit"],
      floor_minor: amount(form, "floor", "the least you'd take"),
      when,
      where,
      areas: text("areas").split(",").map((a) => a.trim()).filter(Boolean),
      terms: start?.terms ?? [],
      say: rows(text("say")),
      keep: rows(text("keep")),
      style: text("style") as Service["style"],
      cancel_hours: Number(text("cancel_hours")) as Service["cancel_hours"],
      ask_first: form.get("ask_first") === "on",
      paused: start?.paused ?? false,
    };
    return { service };
  };
  return (
    <ProfileForm
      title={start ? "Change your service" : "What do you offer?"}
      button={start ? "Save" : "Put me in the marketplace"}
      token={token}
      onDone={onDone}
      read={read}
    >
      <label className="field">
        <span>Your service</span>
        <input name="title" required minLength={3} maxLength={80} defaultValue={start?.title} placeholder="Deep home cleaning" />
      </label>
      <label className="field">
        <span>What's included, and how you do it</span>
        <textarea name="about" rows={3} maxLength={600} defaultValue={start?.about} placeholder="Kitchen, bathrooms and floors. Supplies included." />
      </label>
      <div className="pair">
        <label className="field">
          <span>Your usual price</span>
          <input name="price" inputMode="decimal" required defaultValue={money(start?.price_minor)} placeholder="150" />
        </label>
        <label className="field">
          <span>That's for</span>
          <select name="unit" defaultValue={start?.unit ?? "job"}>
            <option value="job">the job</option>
            <option value="hour">an hour</option>
          </select>
        </label>
        <label className="field">
          <span>The least you'd take</span>
          <input name="floor" inputMode="decimal" required defaultValue={money(start?.floor_minor)} placeholder="110" />
          <small>Private. It never affects where you show up.</small>
        </label>
      </div>
      <Checks legend="When do you work?" name="when" options={WHEN} on={start ? Object.keys(start.when) : ["weekday"]} />
      <Checks
        legend="How do you deliver it?"
        name="where"
        options={{ visit: "I go to the customer", shop: "They come to me", remote: "Online" }}
        on={start ? Object.keys(start.where) : ["visit"]}
      />
      <label className="field">
        <span>Cities or ZIP codes you cover</span>
        <input name="areas" maxLength={400} defaultValue={start?.areas.join(", ")} placeholder="Pittsburgh, 15213" />
        <small>Leave it empty if you work anywhere.</small>
      </label>
      <label className="field">
        <span>Free cancellation</span>
        <select name="cancel_hours" defaultValue={start?.cancel_hours ?? 24}>
          <option value="24">For 24 hours after booking</option>
          <option value="72">For 3 days after booking</option>
          <option value="0">Only if I agree</option>
        </select>
      </label>
      <details>
        <summary>Extra costs, and how your agent haggles</summary>
        <div className="stack">
          <div className="pair">
            {[
              ["evening", "Evenings cost me extra"],
              ["weekend", "Weekends cost me extra"],
              ["visit", "Travel costs me extra"],
            ].map(([id, label]) => (
              <label className="field" key={id}>
                <span>{label}</span>
                <input
                  name={`extra-${id}`}
                  inputMode="decimal"
                  defaultValue={money(start?.when[id as When] ?? start?.where[id as Where])}
                  placeholder="0"
                />
              </label>
            ))}
          </div>
          <AgentFields {...start} examples={["Ten years of experience\nEvery job comes with a guarantee", "I'm short on work this month"]} />
        </div>
      </details>
      <label className="check">
        <input type="checkbox" name="ask_first" defaultChecked={start?.ask_first} />
        <span>Call me into every haggle. Without this, my agent can close deals in my range by itself.</span>
      </label>
      <ContactFields who={who} about="Brightside Cleaning" />
    </ProfileForm>
  );
}
