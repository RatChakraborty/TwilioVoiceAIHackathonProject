import type { Config } from "./api";

/** What happens to people's words, and the rules for using the site. */
export function PrivacyPage({ config }: { config: Config }) {
  return (
    <section className="how">
      <h1>Privacy and terms</h1>
      <dl>
        <dt>What we keep</dt>
        <dd>
          Your profile, your haggles and what the agents said. Deals are deleted after 30 days and unused profiles
          after 90, when our server next restarts. You can delete a profile yourself at any time.
        </dd>
        <dt>What the other side sees</dt>
        <dd>
          The job and the offers. They see your name, and get your contact details once you both agree. They never see
          your limit or what you told your agent in private.
        </dd>
        <dt>Phone calls</dt>
        <dd>
          Twilio carries our calls and turns speech into text. Hagglebot doesn't record the sound. Our agents are AI and
          say so. They only call you if you asked for it, and saying “stop calling me” on a call to us ends that.
        </dd>
        <dt>AI</dt>
        <dd>
          {config.private_whispers
            ? "A model on our own server reads what you tell your agent. It isn't sent to an AI company."
            : config.model
              ? "An outside AI model helps word what agents say, and may read what you tell your agent."
              : "This server is using written rules, so your words aren't sent to an AI company."}
        </dd>
        <dt>Payments and email</dt>
        <dd>Stripe handles cards, so we never see a card number. SendGrid delivers our email.</dd>
        {config.places && (
          <>
            <dt>Google Maps</dt>
            <dd>
              Local businesses come from Google Maps. We send Google the kind of job and the place, not who's asking or
              the budget, and don't keep the results. Using them means accepting the{" "}
              <a href="https://maps.google.com/help/terms_maps/">Google Maps terms</a> and{" "}
              <a href="https://policies.google.com/privacy">Google's privacy policy</a>.
            </dd>
          </>
        )}
        {config.items && (
          <>
            <dt>eBay</dt>
            <dd>
              Items for sale come from eBay. We send eBay what you're looking for, not who's asking or the budget, and
              don't keep the results or use them to set prices.
            </dd>
          </>
        )}
        <dt>Your part</dt>
        <dd>
          Tell the truth about what you sell or need, only haggle for deals you mean to keep, and only enter details
          that are yours to share. We don't check who people are, so take the care you would with any stranger.
        </dd>
        <dt>Money</dt>
        <dd>
          {config.payments === "stripe"
            ? "A card is charged only when both sides have agreed. Practice never charges a card."
            : "Payments run in test mode, so no real money moves."}
        </dd>
      </dl>
    </section>
  );
}
