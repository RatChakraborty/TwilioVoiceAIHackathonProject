import { useEffect, useState } from "react";

export type Role = "buyer" | "seller";
export type Status =
  | "DRAFT"
  | "NEGOTIATING"
  | "PROPOSED"
  | "ACCEPTED"
  | "PAID"
  | "NO_DEAL"
  | "CANCELLED";

export interface Option {
  id: string;
  label: string;
  phrase: string;
}
export interface Issue {
  id: string;
  label: string;
  options: Option[];
}
export interface Listing {
  kind: "item" | "service";
  // What the customer ordered, for a service.
  job: string[];
  cancel_hours: number;
  title: string;
  description: string;
  asking_minor: number;
  issues: Issue[];
}
export interface Terms {
  price_minor: number;
  options: Record<string, string>;
}
export interface Move {
  role: Role;
  action: string;
  terms: Terms | null;
  // The reason that came with the offer, in the words the agent was given.
  remark: string;
}
export interface Line {
  role: Role;
  text: string;
  turn: number;
  // Said by a person who has no agent.
  person?: boolean;
  // Said by an agent between offers, such as an answer to a question.
  talk?: boolean;
}
export interface View {
  deal_id: string;
  viewer: Role | "public";
  status: Status;
  listing: Listing;
  moves: Move[];
  max_turns: number;
  seated: Record<Role, boolean>;
  // The side that does its own talking, without an agent.
  direct: Role | null;
  // 1 for the haggle that starts next, when every table is taken.
  queue: number | null;
  connected: Record<Role, boolean>;
  names: Record<Role, string>;
  paused: boolean;
  asking: boolean;
  practice: boolean;
  mediated: boolean;
  // The host moved the agreed price nearer the middle.
  evened: boolean;
  // Nobody real is on the other side.
  with_sample: boolean;
  market: boolean;
  // How to reach the other side, once a service is agreed.
  contact?: string;
  can_cancel?: "now" | "ask" | false;
  terms: Terms | null;
  approvals: Partial<Record<Role, string>>;
  lines: Line[];
  payment: {
    status: string;
    provider: string;
    id?: string;
    url?: string | null;
    amount_minor?: number;
    captured_minor?: number;
  } | null;
  mail: string | null;
  mandate: {
    limit_minor: number;
    style: string;
    auto_close: boolean;
    say: string[];
    keep: string[];
  } | null;
  reveal: Record<string, number> | null;
  replay: { turn: number; text: string }[];
  handoff: {
    state: "WAITING" | "PROBLEM" | "COMPLETE" | "REFUNDED" | "CANCELLED";
    cancel_asked?: boolean;
    cancel_refused?: boolean;
    cancel_reason?: string;
    cancelled_by?: Role | "";
    note?: string;
    code?: string;
    payout_id?: string;
    payout_minor?: number;
    fee_minor?: number;
  } | null;
  me?: { name: string; email: string; code: string; payout_ready: boolean; invited: boolean; profile: string | null };
}
export type When = "weekday" | "evening" | "weekend";
export type Where = "visit" | "shop" | "remote";
export type Style = "friendly" | "tough" | "charming";
export interface Service {
  title: string;
  about: string;
  trade: string;
  price_minor: number;
  unit: "job" | "hour";
  floor_minor: number;
  when: Partial<Record<When, number>>;
  where: Partial<Record<Where, number>>;
  areas: string[];
  terms: { label: string; options: string[] }[];
  say: string[];
  keep: string[];
  style: Style;
  cancel_hours: 0 | 24 | 72;
  ask_first: boolean;
  paused: boolean;
}
export interface Request {
  need: string;
  trade: string;
  budget_minor: number;
  hours: number;
  when: When[];
  where: Where[];
  area: string;
  must: string[];
  say: string[];
  keep: string[];
  style: Style;
  hands_off: boolean;
  open: boolean;
}
export interface ServiceCard {
  id: string;
  name: string;
  simulated: boolean;
  title: string;
  about: string;
  price_minor: number;
  unit: "job" | "hour";
  // For the whole job.
  total_minor: number;
  over_minor: number;
  score: number;
  why: string[];
  unsure: string[];
  when: When[];
  where: Where[];
  areas: string[];
  cancel_hours: number;
  ask_first: boolean;
  tried: boolean;
}
export interface RequestCard {
  id: string;
  simulated: boolean;
  need: string;
  hours: number;
  when: When[];
  where: Where[];
  area: string;
  must: string[];
  answers_now: boolean;
  your_price_minor: number;
  tried: boolean;
}
export interface Found {
  in_budget: ServiceCard[];
  close: ServiceCard[];
  too_dear: number;
}
/** A business on Google Maps. It hasn't joined, so nobody can haggle with it. */
export interface Place {
  id: string;
  name: string;
  kind: string;
  address: string;
  url: string;
}
/** Something for sale on eBay. */
export interface Item {
  title: string;
  price_minor: number;
  shipping_minor: number | null;
  condition: string;
  number: string;
  url: string;
}
export interface Order {
  token: string;
  title: string;
  job: string[];
  with: string;
  simulated: boolean;
  status: Status;
  state: NonNullable<View["handoff"]>["state"] | null;
  price_minor: number | null;
}
export interface Profile {
  kind: "customer" | "provider";
  name: string;
  email: string;
  contact: string;
  code: string;
  service: Service | null;
  request: Request | null;
  orders: Order[];
  found?: Found;
  next?: string | null;
  customers?: RequestCard[];
}
export interface Config {
  phone_number: string | null;
  outbound_calls: boolean;
  browser_phone: boolean;
  payments: "simulated" | "stripe_test" | "stripe";
  email: boolean;
  model: boolean;
  private_whispers: boolean;
  // Whether searches also reach Google Maps and eBay.
  places: boolean;
  items: boolean;
  items_are_tests: boolean;
  samples: Record<string, Listing>;
  trades: Record<string, string>;
}

/** What to call one side on this page. */
export const speaker = (view: View, role: Role) => {
  const service = view.listing.kind === "service";
  const name = role === "buyer" ? (service ? "Customer" : "Buyer") : service ? "Provider" : "Seller";
  if (view.direct !== role) return `${name}'s agent`;
  return view.viewer === role ? "You" : name;
};

export const dollars = (minor: number) =>
  `$${(minor / 100).toLocaleString("en-US", {
    minimumFractionDigits: minor % 100 ? 2 : 0,
    maximumFractionDigits: 2,
  })}`;

/** Reads typed dollars as whole cents without floating point. Returns null if it isn't money. */
export function cents(text: string): number | null {
  const match = /^\$?\s*(\d{1,7})(?:\.(\d{1,2}))?$/.exec(text.replace(/,/g, "").trim());
  return match ? Number(match[1]) * 100 + Number((match[2] ?? "").padEnd(2, "0")) : null;
}

export async function call<T>(path: string, body?: unknown, token = ""): Promise<T> {
  const response = await fetch(`/api${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers: {
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(
      typeof data.detail === "string" ? data.detail : "Please check what you entered and try again.",
    );
  }
  return data as T;
}

/** The private link that replaced an invitation in this browser, so the old message still works. */
export const claimed = {
  get(invitation: string) {
    try {
      return localStorage.getItem(`claimed:${invitation}`) ?? invitation;
    } catch {
      return invitation;
    }
  },
  set(invitation: string, token: string) {
    try {
      localStorage.setItem(`claimed:${invitation}`, token);
    } catch {
      // Storage can be turned off. The new link is in the address bar either way.
    }
  },
};

export const socketUrl = (path: string) =>
  `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${path}`;

/** Follows one deal live and reconnects if the connection drops. */
export function useDeal(key: { token?: string; deal_id?: string }) {
  const [view, setView] = useState<View | null>(null);
  const [missing, setMissing] = useState(false);
  const { token, deal_id } = key;
  useEffect(() => {
    let socket: WebSocket;
    let timer = 0;
    let stopped = false;
    const connect = () => {
      socket = new WebSocket(socketUrl("/watch"));
      socket.onopen = () => socket.send(JSON.stringify(token ? { token } : { deal_id }));
      socket.onmessage = (event) => setView(JSON.parse(event.data));
      socket.onclose = (event) => {
        if (stopped) return;
        if (event.code === 4404) setMissing(true);
        else timer = window.setTimeout(connect, 1500);
      };
    };
    connect();
    return () => {
      stopped = true;
      clearTimeout(timer);
      socket.close();
    };
  }, [token, deal_id]);
  return { view, setView, missing };
}
