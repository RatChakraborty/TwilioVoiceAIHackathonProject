import { type KeyboardEvent, type PointerEvent, useEffect, useRef, useState } from "react";
import { type Role, type View, dollars } from "./api";

const HEIGHT = 300;
const PAD = { top: 28, right: 84, bottom: 34, left: 58 };
const NAMES: Record<Role, string> = { buyer: "Buyer's agent", seller: "Seller's agent" };

function ticks(low: number, high: number) {
  const rough = (high - low) / 4;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((n) => n * power).find((n) => n >= rough) ?? rough;
  const found = [];
  for (let at = Math.ceil(low / step) * step; at <= high; at += step) found.push(at);
  return found;
}

/** Both sides' offers, turn by turn, closing in on a price. */
export function OfferChart({ view }: { view: View }) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(640);
  const [active, setActive] = useState<number | null>(null);
  useEffect(() => {
    const watcher = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    if (box.current) watcher.observe(box.current);
    return () => watcher.disconnect();
  }, []);

  const offers = view.moves.flatMap((move, i) =>
    move.terms ? [{ turn: i + 1, role: move.role, price: move.terms.price_minor, move }] : [],
  );
  const asking = view.listing.asking_minor;
  const limit = view.mandate?.limit_minor;
  const agreed = view.terms?.price_minor;
  const prices = [asking, ...(limit ? [limit] : []), ...offers.map((o) => o.price)];
  const spread = Math.max(Math.max(...prices) - Math.min(...prices), asking * 0.2);
  const low = Math.max(0, Math.min(...prices) - spread * 0.18);
  const high = Math.max(...prices) + spread * 0.14;
  const turns = Math.max(6, view.moves.length);
  const x = (turn: number) =>
    PAD.left + ((turn - 1) / (turns - 1)) * (width - PAD.left - PAD.right);
  const y = (price: number) =>
    PAD.top + ((high - price) / (high - low)) * (HEIGHT - PAD.top - PAD.bottom);
  const shown = active === null ? null : (offers[Math.min(active, offers.length - 1)] ?? null);

  const point = (event: PointerEvent<SVGSVGElement>) => {
    const at = event.clientX - event.currentTarget.getBoundingClientRect().left;
    let best = 0;
    offers.forEach((offer, i) => {
      if (Math.abs(x(offer.turn) - at) < Math.abs(x(offers[best].turn) - at)) best = i;
    });
    setActive(offers.length ? best : null);
  };
  const step = (event: KeyboardEvent) => {
    const by = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (!by || !offers.length) return;
    event.preventDefault();
    setActive((now) => Math.max(0, Math.min(offers.length - 1, (now ?? (by > 0 ? -1 : 1)) + by)));
  };
  const words = (options: Record<string, string>) =>
    view.listing.issues
      .map((issue) => issue.options.find((o) => o.id === options[issue.id])?.phrase)
      .filter(Boolean)
      .join(", ");

  // Keep the labels on the right apart when the two prices are close.
  const askY = y(asking);
  const limitY = limit === undefined ? 0 : y(limit);
  const nudge = limitY >= askY ? 1 : -1;
  const limitLabelY = Math.abs(limitY - askY) < 16 ? askY + 16 * nudge : limitY;

  return (
    <section className="chart" aria-label="Offers so far">
      <div className="legend">
        {(["buyer", "seller"] as Role[]).map((role) => (
          <span key={role}>
            <i className={`dot ${role}`} /> {NAMES[role]}
          </span>
        ))}
        {limit !== undefined && (
          <span>
            <i className="dash" /> Your limit {dollars(limit)}, only you see this
          </span>
        )}
      </div>
      <div className="plot" ref={box}>
        <svg
          width={width}
          height={HEIGHT}
          role="application"
          aria-roledescription="chart"
          tabIndex={0}
          aria-label={`${offers.length} offers. Use the arrow keys to read each one.`}
          onPointerMove={point}
          onPointerDown={point}
          onPointerLeave={() => setActive(null)}
          onBlur={() => setActive(null)}
          onKeyDown={step}
        >
          {ticks(low, high).map((price) => (
            <g key={price}>
              <line className="grid" x1={PAD.left} x2={width - PAD.right} y1={y(price)} y2={y(price)} />
              <text className="tick" x={PAD.left - 10} y={y(price) + 4} textAnchor="end">
                {dollars(Math.round(price))}
              </text>
            </g>
          ))}
          {Array.from({ length: turns }, (_, i) => (
            <text key={i} className="tick" x={x(i + 1)} y={HEIGHT - 10} textAnchor="middle">
              {i + 1}
            </text>
          ))}
          <line className="ref" x1={PAD.left} x2={width - PAD.right} y1={askY} y2={askY} />
          <text className="ref-label" x={width - PAD.right + 8} y={askY + 4}>
            Asking
          </text>
          {limit !== undefined && (
            <>
              <line className="ref mine" x1={PAD.left} x2={width - PAD.right} y1={limitY} y2={limitY} />
              <text className="ref-label" x={width - PAD.right + 8} y={limitLabelY + 4}>
                Your limit
              </text>
            </>
          )}
          {shown && (
            <line className="cross" x1={x(shown.turn)} x2={x(shown.turn)} y1={PAD.top} y2={HEIGHT - PAD.bottom} />
          )}
          {(["buyer", "seller"] as Role[]).map((role) => (
            <polyline
              key={role}
              className={`series ${role}`}
              points={offers
                .filter((o) => o.role === role)
                .map((o) => `${x(o.turn)},${y(o.price)}`)
                .join(" ")}
            />
          ))}
          {offers.map((o) => (
            <circle
              key={o.turn}
              className={`mark ${o.role}`}
              cx={x(o.turn)}
              cy={y(o.price)}
              r={o === shown ? 7 : 5}
            />
          ))}
          {(["buyer", "seller"] as Role[]).map((role) => {
            const last = offers.filter((o) => o.role === role).at(-1);
            if (!last || agreed !== undefined) return null;
            return (
              <text
                key={role}
                className="value"
                x={x(last.turn)}
                y={y(last.price) + (role === "buyer" ? 22 : -12)}
                textAnchor="middle"
              >
                {dollars(last.price)}
              </text>
            );
          })}
          {agreed !== undefined && (
            <g>
              <circle className="deal-ring" cx={x(Math.max(1, view.moves.length))} cy={y(agreed)} r={11} />
              <text
                className="value deal"
                x={x(Math.max(1, view.moves.length))}
                y={y(agreed) + 32}
                textAnchor="middle"
              >
                {dollars(agreed)}
              </text>
            </g>
          )}
        </svg>
        <p className="unseen" role="status">
          {shown &&
            `Turn ${shown.turn}, ${NAMES[shown.role]}, ${dollars(shown.price)}. ${words(shown.move.terms?.options ?? {})}`}
        </p>
        {shown && (
          <div
            className="tip"
            aria-hidden="true"
            style={{
              left: Math.min(Math.max(x(shown.turn), 100), width - 100),
              top: y(shown.price) > 130 ? y(shown.price) - 96 : y(shown.price) + 18,
            }}
          >
            <strong>{dollars(shown.price)}</strong>
            <span>
              <i className={`dot ${shown.role}`} /> {NAMES[shown.role]}, turn {shown.turn}
            </span>
            <span>{words(shown.move.terms?.options ?? {})}</span>
          </div>
        )}
      </div>
      <details>
        <summary>Show offers as a table</summary>
        <table>
          <thead>
            <tr>
              <th>Turn</th>
              <th>Who</th>
              <th>Price</th>
              <th>Terms</th>
            </tr>
          </thead>
          <tbody>
            {offers.map((o) => (
              <tr key={o.turn}>
                <td>{o.turn}</td>
                <td>{NAMES[o.role]}</td>
                <td>{dollars(o.price)}</td>
                <td>{words(o.move.terms?.options ?? {})}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </section>
  );
}
