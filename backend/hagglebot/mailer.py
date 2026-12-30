"""The one final email: terms, receipt and what happens next."""

import json
import logging
import re
import time
from html import escape
from pathlib import Path

import httpx

from .config import Settings
from .domain import Listing, Role, Terms, dollars
from .handoff import Handoff
from .payments import Hold

log = logging.getLogger(__name__)
# Anyone can type any address, so nobody can use this site to flood an inbox.
PER_ADDRESS_PER_DAY = 5
PER_DAY = 90
MODES = {
    "simulated": " (simulated, no real money moved)",
    "stripe_test": " (Stripe test mode)",
    "stripe": "",
}
ADDRESS = re.compile(r"[^@\s<>,;:\"']{1,64}@[^@\s<>,;:\"']+\.[^@\s<>,;:\"'.]{2,}")


def compose(
    role: Role,
    listing: Listing,
    terms: Terms,
    names: dict[Role, str],
    hold: Hold | None,
    digest: str,
    approvals: dict[Role, str],
    payment_problem: bool = False,
    handoff_code: str = "",
    contact: str = "",
    order_code: str = "",
    page: str = "",
) -> tuple[str, str, str]:
    """Return subject, plain text and HTML for one side. Private limits are never passed in."""
    price = dollars(terms.price_minor)
    paid = bool(hold and hold.status == "CAPTURED")
    service = listing.kind == "service"
    rows = [("Service" if service else "Item", listing.title), ("Agreed price", price)]
    if service:
        rows.insert(1, ("The job", ". ".join(listing.job)))
    rows += [
        (issue.label, issue.option(terms.options[issue.id]).phrase)
        for issue in listing.issues
        if issue.id in terms.options
    ]
    rows.append(("Asking price", dollars(listing.asking_minor)))
    if paid:
        rows.append(("Payment", f"{price} charged{MODES[hold.provider]}"))
        rows.append(("Receipt", hold.id))
        if role == "buyer" and hold.amount_minor > hold.captured_minor:
            released = dollars(hold.amount_minor - hold.captured_minor)
            rows.append(("Released from your hold", released))
    elif payment_problem:
        rows.append(("Payment", "The charge did not go through. Please arrange payment directly."))
    else:
        when = (
            "Pay on your page or when the job's done."
            if service
            else "Pay when you hand over the item."
        )
        rows.append(("Payment", f"Not collected. {when}"))
    if paid and role == "buyer" and handoff_code:
        give = (
            "Give it to the provider once the job is done."
            if service
            else "Give it to the seller once you have the item."
        )
        rows.append(("Job code" if service else "Handoff code", f"{handoff_code}. {give}"))
    elif paid:
        who, code = ("customer", "job") if service else ("buyer", "handoff")
        rows.append(("Your payout", f"Sent after the {who} gives you their {code} code."))
    how = {
        "voice": "spoken yes on the call",
        "web": "confirmed on the website",
        "standing": "approved in advance (hands-off mode)",
        "simulated": "simulated person",
    }
    for side in ("buyer", "seller"):
        who = names.get(side) or side.title()
        title = {"buyer": "Customer", "seller": "Provider"}[side] if service else side.title()
        rows.append((f"{title} approval", f"{who}, {how[approvals[side]]}"))
    if service:
        them = "Provider" if role == "buyer" else "Customer"
        rows.append((f"{them}'s contact", contact or "They'll see yours and get in touch."))
        hours = listing.cancel_hours
        free = f"The customer can cancel for free for {hours} hours. After that the provider has to agree."
        rows.append(("Cancelling", free if hours else "The provider has to agree once it's paid."))
    if page:
        rows.append(("Your page", page))
        rows.append(("Manage it by phone", f"Call and key in {order_code}."))
    rows.append(("Deal fingerprint", digest[:16]))

    verb = "bought" if role == "buyer" else "sold"
    if service:
        verb = "booked" if role == "buyer" else "got the job for"
    subject = " ".join(f"You {verb} it: {listing.title} for {price}".split())
    if service:
        subject = f"Order confirmed: {listing.title} for {price}"
    intro = (
        f"Your agent closed the deal. You {verb} the {listing.title} for {price}."
        if approvals[role] == "standing"
        else f"It's a deal. You {verb} the {listing.title} for {price}."
    )
    return subject, *_layout(intro, rows)


def compose_closing(
    role: Role, listing: Listing, terms: Terms, hold: Hold | None, handoff: Handoff
) -> tuple[str, str, str]:
    """The last word on a deal: handed over and paid out, refunded or cancelled."""
    payout_minor, fee_minor = handoff.payout_minor, handoff.fee_minor
    price = dollars(terms.price_minor)
    refunded = bool(hold and hold.status == "REFUNDED")
    service = listing.kind == "service"
    rows = [("Service" if service else "Item", listing.title), ("Agreed price", price)]
    if handoff.cancelled_by:
        side = {
            "buyer": "customer" if service else "buyer",
            "seller": "provider" if service else "seller",
        }
        by = "you" if handoff.cancelled_by == role else f"the {side[handoff.cancelled_by]}"
        rows.append(("Cancelled by", by))
        if handoff.cancel_reason:
            rows.append(("Reason", handoff.cancel_reason))
    if handoff.state == "CANCELLED":
        intro = f"The deal for the {listing.title} was called off. Nobody was charged."
    elif refunded:
        intro = f"The deal for the {listing.title} was called off and refunded."
        rows.append(("Refund", f"{price} back to the buyer's card{MODES[hold.provider]}"))
    else:
        intro = f"All done. The {listing.title} was handed over."
        if service:
            intro = f"All done. The customer confirmed the {listing.title}."
        if role == "seller" and payout_minor:
            if fee_minor:
                rows.append(("Card processing fee", dollars(fee_minor)))
            rows.append(("Paid out to you", f"{dollars(payout_minor)}{MODES[hold.provider]}"))
    if hold:
        rows.append(("Receipt", hold.id))
    word = {"REFUNDED": "Refunded", "CANCELLED": "Cancelled"}.get(handoff.state, "Complete")
    return " ".join(f"{word}: {listing.title} for {price}".split()), *_layout(intro, rows)


def notice(subject: str, intro: str, rows: list[tuple[str, str]]) -> tuple[str, str, str]:
    """A short message about something that needs a person, such as an invitation or a request to cancel."""
    return " ".join(subject.split()), *_layout(intro, rows, note="")


FAIR = "Two AI agents haggled this deal inside limits that each person set. Neither side can see the other's limit."


def _layout(intro: str, rows: list[tuple[str, str]], note: str = FAIR) -> tuple[str, str]:
    text = "\n".join([intro, "", *(f"{k}: {v}" for k, v in rows), "", "Hagglebot"])
    cells = "".join(
        "<tr>"
        f'<td style="padding:10px 16px 10px 0;color:#666;vertical-align:top">{escape(k)}</td>'
        f'<td style="padding:10px 0;color:#191919"><strong>{escape(v)}</strong></td></tr>'
        for k, v in rows
    )
    html = (
        '<div style="font-family:system-ui,-apple-system,Segoe UI,sans-serif;max-width:560px;'
        'margin:0 auto;padding:24px">'
        f'<h1 style="font-size:22px;color:#191919;margin:0 0 16px">{escape(intro)}</h1>'
        f'<table style="border-collapse:collapse;font-size:15px;width:100%">{cells}</table>'
        f'<p style="color:#666;font-size:13px;margin-top:24px">{note}</p></div>'
    )
    return text, html


class Mailer:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.client = httpx.AsyncClient(timeout=10, transport=transport)
        self.recent: list[tuple[float, str]] = []

    async def send(self, to: str, subject: str, text: str, html: str) -> str:
        """Returns "sent", "saved" when no mail account is set up, or "failed"."""
        if not ADDRESS.fullmatch(to):
            return "failed"
        if not self.settings.mail_ready:
            folder = Path(self.settings.outbox_path)
            folder.mkdir(parents=True, exist_ok=True)
            name = f"{time.time_ns()}.json"
            message = {"to": to, "subject": subject, "text": text, "html": html}
            (folder / name).write_text(json.dumps(message, indent=2))
            return "saved"
        now, address = time.time(), to.lower()
        self.recent = [entry for entry in self.recent if entry[0] > now - 86_400]
        to_them = sum(entry[1] == address for entry in self.recent)
        if to_them >= PER_ADDRESS_PER_DAY or len(self.recent) >= PER_DAY:
            log.warning("email limit reached")
            return "failed"
        self.recent.append((now, address))
        body = {
            "personalizations": [{"to": [{"email": to}]}],
            "from": {"email": self.settings.mail_from, "name": "Hagglebot"},
            "subject": subject,
            "content": [
                {"type": "text/plain", "value": text},
                {"type": "text/html", "value": html},
            ],
        }
        try:
            response = await self.client.post(
                "https://api.sendgrid.com/v3/mail/send",
                headers={"Authorization": f"Bearer {self.settings.sendgrid_api_key}"},
                json=body,
            )
            response.raise_for_status()
        except httpx.HTTPError as error:
            status = getattr(getattr(error, "response", None), "status_code", "")
            log.warning("email failed: %s %s", type(error).__name__, status)
            return "failed"
        return "sent"
