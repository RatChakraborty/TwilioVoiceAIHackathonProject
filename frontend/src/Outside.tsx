import { useEffect, useState } from "react";
import { call, type Config, dollars, type Item, type Place } from "./api";

const TERMS: [string, string][] = [
  ["Google Maps terms", "https://maps.google.com/help/terms_maps/"],
  ["Google privacy policy", "https://policies.google.com/privacy"],
];
const Out = ({ href, children }: { href: string; children: string }) => (
  <a href={href} target="_blank" rel="noopener noreferrer">
    {children}
    <span className="unseen"> (opens in a new tab)</span>
  </a>
);

function PlaceRow({ place }: { place: Place }) {
  const [number, setNumber] = useState<string | null>(null);
  const [problem, setProblem] = useState("");
  const show = () =>
    call<{ number: string }>("/outside/places/number", { id: place.id }).then(
      (found) => setNumber(found.number),
      (error: Error) => setProblem(error.message),
    );
  return (
    <li>
      <div>
        <strong>{place.name}</strong>
        <span className="quiet">{[place.kind, place.address].filter(Boolean).join(", ")}</span>
      </div>
      <div className="reach">
        {number ? (
          <a href={`tel:${number}`}>{number}</a>
        ) : number === "" || problem ? (
          <span className="quiet">{problem || "No number listed"}</span>
        ) : (
          <button type="button" className="plain small" onClick={show}>
            Show number
          </button>
        )}
        <Out href={place.url}>See on the map</Out>
      </div>
    </li>
  );
}

/** Local businesses, kept apart from our own providers and always credited to Google. */
export function PlaceList({ places }: { places: Place[] }) {
  if (!places.length) return null;
  return (
    <section className="outside" aria-label="Local businesses from Google Maps">
      <div className="heading">
        <h3>Local businesses</h3>
        <span className="google-maps" translate="no">
          Google Maps
        </span>
      </div>
      <p className="quiet">
        These haven't joined Hagglebot, so your agent can't haggle with them and won't call them. You can call
        them yourself.
      </p>
      <ul className="rows">
        {places.map((place) => (
          <PlaceRow key={place.id} place={place} />
        ))}
      </ul>
      <p className="quiet">
        Google was sent the kind of job and the place, never your budget.{" "}
        {TERMS.map(([name, href]) => (
          <span key={name}>
            <Out href={href}>{name}</Out>{" "}
          </span>
        ))}
      </p>
    </section>
  );
}

/** Looks up local businesses for a search, or asks for a place when there isn't one. */
export function Nearby({ config, text, area = "" }: { config: Config; text: string; area?: string }) {
  const [found, setFound] = useState<{ places: Place[]; needs_area: boolean } | null>(null);
  const [problem, setProblem] = useState("");
  const [near, setNear] = useState(area);
  useEffect(() => {
    if (!config.places) return;
    let current = true;
    setProblem("");
    call<{ places: Place[]; needs_area: boolean }>("/outside/places", { text, area: near }).then(
      (answer) => current && setFound(answer),
      (error: Error) => current && setProblem(error.message),
    );
    return () => {
      current = false;
    };
  }, [config.places, text, near]);
  if (!config.places) return null;
  if (problem) return <p className="quiet">{problem}</p>;
  if (!found) return null;
  if (!found.needs_area) return <PlaceList places={found.places} />;
  return (
    <form
      className="nearby"
      onSubmit={(event) => {
        event.preventDefault();
        setNear(String(new FormData(event.currentTarget).get("near")).trim());
      }}
    >
      <label className="field">
        <span>Add a city or ZIP code to see local businesses too</span>
        <div className="copy">
          <input name="near" required minLength={2} maxLength={60} placeholder="Pittsburgh" />
          <button type="submit" className="plain">
            Look nearby
          </button>
        </div>
      </label>
    </form>
  );
}

/** eBay's listings, on their own with nothing else mixed in. */
export function ItemList({ items, tests }: { items: Item[]; tests: boolean }) {
  return (
    <section className="outside" aria-label="Listings from eBay">
      <div className="heading">
        <h3>For sale on eBay</h3>
        {tests && <span className="quiet">Made-up listings from eBay's test site</span>}
      </div>
      {items.length ? (
        <ul className="rows">
          {items.map((item) => (
            <li key={item.url}>
              <div>
                <strong>{item.title}</strong>
                <span className="quiet">
                  {[
                    item.condition,
                    item.shipping_minor === 0
                      ? "free shipping"
                      : item.shipping_minor
                        ? `plus ${dollars(item.shipping_minor)} shipping`
                        : "shipping worked out on eBay",
                  ]
                    .filter(Boolean)
                    .join(", ")}
                </span>
              </div>
              <div className="reach">
                <strong>{dollars(item.price_minor)}</strong>
                <Out href={item.url}>View on eBay</Out>
              </div>
            </li>
          ))}
        </ul>
      ) : (
        <p>Nothing on eBay fits that. Try other words or a higher price.</p>
      )}
      <p className="quiet">
        You buy these on eBay, from its sellers. Your agent can't haggle over them. eBay was sent what you're
        looking for, never your budget.
      </p>
    </section>
  );
}
