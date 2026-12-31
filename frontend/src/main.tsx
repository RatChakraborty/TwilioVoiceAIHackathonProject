import "@fontsource-variable/bricolage-grotesque";
import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { type Config, call, claimed } from "./api";
import { DealPage } from "./DealPage";
import { PrivacyPage } from "./Privacy";
import { OfferPage, ProfilePage, ServicesPage } from "./Services";
import { Home, NewDeal } from "./Start";
import "./styles.css";

function App() {
  const [hash, setHash] = useState(location.hash);
  const [config, setConfig] = useState<Config | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const changed = () => {
      setHash(location.hash);
      scrollTo(0, 0);
    };
    addEventListener("hashchange", changed);
    call<Config>("/config").then(setConfig, () => setFailed(true));
    return () => removeEventListener("hashchange", changed);
  }, []);

  const [, page = "", link = ""] = hash.split("/");
  const key = page === "me" ? claimed.get(link) : link;
  let body = <p className="quiet">Loading…</p>;
  if (failed) body = <p className="problem" role="alert">The server isn't answering. Please reload the page.</p>;
  else if (config && page === "new") body = <NewDeal />;
  else if (config && page === "services")
    body = link ? <ProfilePage key={link} token={link} config={config} /> : <ServicesPage config={config} />;
  else if (config && page === "privacy") body = <PrivacyPage config={config} />;
  else if (config && page === "offer") body = <OfferPage />;
  else if (config && page === "me") body = <DealPage key={key} token={key} config={config} />;
  else if (config && page === "deal") body = <DealPage key={key} dealId={key} config={config} />;
  else if (config) body = <Home config={config} />;

  return (
    <>
      <header className="top">
        <a href="#/" className="brand">
          <span className="logo" aria-hidden="true" />
          Hagglebot
        </a>
        <nav>
          <a href="#/services">Find a service</a>
          <a href="#/offer">Offer one</a>
          <a href="#/new">Sell something</a>
        </nav>
      </header>
      <main>{body}</main>
      <footer>
        Hagglebot's agents are AI.{" "}
        {config?.payments === "stripe"
          ? "Practice deals never charge a real card."
          : "Payments run in test mode, so no real money moves."}{" "}
        <a href="#/privacy">Privacy and terms</a>
      </footer>
    </>
  );
}

const root = document.getElementById("root");
if (root)
  createRoot(root).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
