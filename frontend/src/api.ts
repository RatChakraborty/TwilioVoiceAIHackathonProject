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
    state: "WAITING" | "PROBLEM" | "COMPLETE" | "REFUNDED";
    note?: string;
    code?: string;
    payout_id?: string;
    payout_minor?: number;
    fee_minor?: number;
  } | null;
  me?: { name: string; email: string; code: string; payout_ready: boolean; invited: boolean };
}
export interface Market {
  id: string;
  best: string | null;
  steps: { seller: string; role: Role; price_minor: number | null; text: string }[];
  sellers: {
    id: string;
    title: string;
    description: string;
    asking_minor: number;
    terms: Terms | null;
    package: string;
  }[];
}
export interface Config {
  phone_number: string | null;
  outbound_calls: boolean;
  browser_phone: boolean;
  payments: "simulated" | "stripe_test" | "stripe";
  email: boolean;
  model: boolean;
  private_whispers: boolean;
  samples: Record<string, Listing>;
}

/** What to call one side on this page. */
export const speaker = (view: View, role: Role) => {
  const name = role === "buyer" ? "Buyer" : "Seller";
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
