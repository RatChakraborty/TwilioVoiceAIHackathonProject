"""The haggling table: whose turn it is, what is on offer, and who has agreed to what.

This is a plain state machine without any network or audio, so the phone, the browser, the text
game and hands-off mode all run exactly the same rules. Moves are planned first and committed
second, which lets a private word from a person replace a move before anyone hears it.
"""

import secrets
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .domain import Listing, Mandate, Move, Role, Terms, other, shared_options
from .engine import MAX_TURNS, Agent, Directive, ceiling, fair_price, mediate
from .guard import Blocked, check_move, check_terms, contradicts
from .integrity import AuditLog, digest
from .points import next_point

# A person who does the talking gets more turns than an agent, and nobody splits the difference for them.
LONG_TALK = 24
# An agent facing a person gives ground over more turns than one facing another agent.
PATIENT_TURNS = 12

# DRAFT, NEGOTIATING, PROPOSED, ACCEPTED, PAID and CANCELLED match PACT's agreement states.
Status = Literal["DRAFT", "NEGOTIATING", "PROPOSED", "ACCEPTED", "PAID", "NO_DEAL", "CANCELLED"]


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int
    terms_digest: str
    # "voice" is a yes on the call, "standing" is a mandate confirmed in advance.
    method: Literal["voice", "web", "standing", "simulated"]


class TableError(Exception):
    """The request does not fit the current state."""


class Table:
    def __init__(self, deal_id: str, listing: Listing, max_turns: int = MAX_TURNS, seed=None):
        self.deal_id = deal_id
        self.listing = listing
        self.max_turns = max_turns
        self.seed = secrets.randbits(48) if seed is None else seed
        self.mandates: dict[Role, Mandate] = {}
        self.agents: dict[Role, Agent] = {}
        self.directives: dict[Role, Directive] = {}
        self.history: list[Move] = []
        self.status: Status = "DRAFT"
        self.version = 0
        self.terms: Terms | None = None
        self.mediated = False
        # The host moved an agreed price nearer the middle.
        self.evened = False
        self.approvals: dict[Role, Approval] = {}
        self.audit = AuditLog()
        # Points made between moves, such as in answer to a question.
        self.spent: set[str] = set()

    # Setup

    def seat(self, mandate: Mandate) -> None:
        self.check_seat(mandate)
        self._install(mandate)
        self.audit.add("mandate_confirmed", mandate.role, auto_close=mandate.auto_close)

    def check_seat(self, mandate: Mandate) -> None:
        if self.status != "DRAFT":
            raise TableError("the haggle has already started")
        partner = self.mandates.get(other(mandate.role))
        if mandate.direct and partner and partner.direct:
            raise TableError("the other side is doing the talking, so this side needs an agent")
        self._check_mandate(mandate)

    def _check_mandate(self, mandate: Mandate) -> None:
        for issue in self.listing.issues:
            accepted = set(mandate.values.get(issue.id, {}))
            if not accepted:
                raise TableError(f"{issue.label} needs at least one acceptable option")
            if not accepted <= {o.id for o in issue.options}:
                raise TableError(f"{issue.label} has an unknown option")
        if set(mandate.values) != {i.id for i in self.listing.issues}:
            raise TableError("the mandate names an unknown issue")

    def _install(self, mandate: Mandate) -> None:
        self.mandates[mandate.role] = mandate
        offset = 1 if mandate.role == "buyer" else 2
        turns = max(self.max_turns, PATIENT_TURNS) if self.direct else self.max_turns
        self.agents[mandate.role] = Agent(self.listing, mandate, self.seed + offset, turns)

    def start(self) -> None:
        if self.status != "DRAFT" or len(self.mandates) != 2:
            raise TableError("both sides must be briefed before the haggle starts")
        for mandate in list(self.mandates.values()):
            self._install(mandate)  # Whoever sat down first didn't know who they'd be facing.
        self.status = "NEGOTIATING"
        self.audit.add("haggle_started", "host")

    @property
    def shared(self) -> dict[str, list[str]]:
        return shared_options(self.listing, *self.mandates.values())

    @property
    def direct(self) -> Role | None:
        """The side whose person does the talking, if there is one."""
        return next((r for r, m in self.mandates.items() if m.direct), None)

    @property
    def last_turn(self) -> int:
        return max(self.max_turns, LONG_TALK) if self.direct else self.max_turns

    @property
    def turn(self) -> Role:
        return "seller" if len(self.history) % 2 == 0 else "buyer"

    # Haggling

    def plan(self) -> Move:
        """The next move, checked but not yet made."""
        if self.status != "NEGOTIATING":
            raise TableError("no haggle is running")
        role = self.turn
        move = self.agents[role].decide(self.history, self.shared, self.directives.get(role))
        try:
            return check_move(move, self.mandates[role], self.listing, self.shared, self.history)
        except Blocked as error:
            self.audit.add("move_blocked", "host", "host", role=role, reason=str(error))
            raise

    def menu(self) -> dict[str, Move]:
        """The tactics open to whoever is next, each one a checked move. "steady" is always there.

        If their person just gave an instruction, that decides the move and nothing is offered.
        """
        role = self.turn
        steady = self.plan()
        if role in self.directives:
            return {"steady": steady}
        found = {"steady": steady}
        for name, move in self.agents[role].menu(self.history, self.shared).items():
            try:
                check_move(move, self.mandates[role], self.listing, self.shared, self.history)
            except Blocked:
                continue
            found.setdefault(name, move)
        return found

    def argue(self, move: Move) -> Move:
        """Give a move one of the reasons that this person told their agent about, if one fits."""
        say = self.mandates[move.role].say
        used = self.spent | {m.remark for m in self.history}
        # "I can come tonight" waits for an offer that includes tonight.
        used |= {p for p in say if contradicts(p, move, self.listing)}
        point = next_point(self.mandates[move.role], move, self.history, used)
        return move.model_copy(update={"remark": point}) if point else move

    def commit(self, move: Move) -> None:
        if self.status != "NEGOTIATING":
            raise TableError("no haggle is running")
        check_move(move, self.mandates[move.role], self.listing, self.shared, self.history)
        self.history.append(move)
        self.directives.pop(move.role, None)
        self.audit.add("move", move.role, move=move.model_dump(exclude_none=True))
        if move.action == "accept":
            self._propose(self._even_out(move.terms))
        elif move.action == "walk":
            self._end("walked_away")
        elif len(self.history) >= self.last_turn:
            self._end("out_of_turns") if self.direct else self._mediate()

    def _even_out(self, terms: Terms) -> Terms:
        """Two strangers in the marketplace should both be glad of the price. If the agents land where one side
        gets less than a quarter of what there was to gain, the host moves the price nearer the middle."""
        if self.listing.kind != "service" or self.direct:
            return terms
        low = self.mandates["seller"].reservation(terms.options)
        high = self.mandates["buyer"].reservation(terms.options)
        high = ceiling(low, high, self.listing.asking_minor)
        if low + (high - low) / 4 <= terms.price_minor <= high - (high - low) / 4:
            return terms
        price = fair_price(low, high, self.listing.asking_minor, self.seed)
        self.evened = price != terms.price_minor
        return terms.model_copy(update={"price_minor": price})

    def _mediate(self) -> None:
        terms = mediate(
            self.listing, self.mandates["buyer"], self.mandates["seller"], self.shared, self.seed
        )
        if terms is None:
            self._end("no_overlap")
        else:
            self.mediated = True
            self._propose(terms)

    def _propose(self, terms: Terms) -> None:
        for mandate in self.mandates.values():
            check_terms(terms, mandate, self.listing, self.shared)
        self.version += 1
        self.terms = terms
        self.approvals = {}
        self.status = "PROPOSED"
        self.audit.add(
            "terms_proposed",
            "host",
            version=self.version,
            terms=terms.model_dump(),
            terms_digest=self.terms_digest,
            mediated=self.mediated,
        )
        for role, mandate in self.mandates.items():
            if mandate.auto_close:
                self.approve(role, self.terms_digest, "standing")

    def _end(self, reason: str) -> None:
        self.status = "NO_DEAL"
        # Say only that it ended. Which side fell short would hint at a private limit.
        self.audit.add("no_deal", "host")
        self.audit.add("no_deal_reason", "host", "host", reason=reason)

    @property
    def terms_digest(self) -> str | None:
        if self.terms is None:
            return None
        return digest(self.deal_id, self.version, self.listing, self.terms)

    # People

    def instruct(self, role: Role, directive: Directive) -> None:
        """Queue a private instruction for this person's next turn. Later ones win."""
        if self.status != "NEGOTIATING":
            raise TableError("no haggle is running")
        merged = self.directives.get(role, Directive()).model_dump()
        merged.update({k: v for k, v in directive.model_dump().items() if v})
        self.directives[role] = Directive(**merged)
        self.audit.add("private_instruction", role, role, **directive.model_dump())

    def revise(self, mandate: Mandate) -> None:
        """Replace one person's limits mid-haggle. Moves already made stay on the record."""
        if self.status != "NEGOTIATING":
            raise TableError("limits can only change while the haggle is running")
        self._check_mandate(mandate)
        standing = self.history[-1] if self.history else None
        if standing and standing.role == mandate.role and standing.action == "offer":
            # The other side may be about to accept this offer, so it has to stay valid.
            for terms in (standing.terms, standing.alternative):
                if terms and (not mandate.allows(terms.options) or mandate.surplus(terms) < 0):
                    raise TableError("that would go back on the offer already on the table")
        self._install(mandate)
        self.audit.add("mandate_changed", mandate.role, mandate.role, limit=mandate.limit_minor)

    def restore_mandate(self, mandate: Mandate) -> None:
        """Put a person's own limit back once terms are proposed. It can only be looser."""
        if self.status != "PROPOSED" or mandate.surplus(self.terms) < 0:
            raise TableError("this mandate does not cover the proposed terms")
        self.mandates[mandate.role] = mandate

    def approve(self, role: Role, terms_digest: str, method: str = "voice") -> None:
        if self.status != "PROPOSED":
            raise TableError("there is nothing to approve")
        if terms_digest != self.terms_digest:
            raise TableError("those terms are out of date")
        if method == "standing":
            check_terms(self.terms, self.mandates[role], self.listing, self.shared)
            if not self.mandates[role].auto_close:
                raise TableError("this person has not given standing permission")
        self.approvals[role] = Approval(
            version=self.version, terms_digest=terms_digest, method=method
        )
        self.audit.add("approved", role, version=self.version, method=method)
        if len(self.approvals) == 2:
            self.status = "ACCEPTED"
            self.audit.add("deal_accepted", "host", terms_digest=terms_digest)

    def decline(self, role: Role) -> None:
        if self.status != "PROPOSED":
            raise TableError("there is nothing to decline")
        self.audit.add("declined", role)
        self.status = "NO_DEAL"
        self.audit.add("no_deal", "host")

    def cancel(self, reason: str) -> None:
        if self.status in ("ACCEPTED", "PAID", "NO_DEAL", "CANCELLED"):
            raise TableError("the deal is already settled")
        self.status = "CANCELLED"
        self.audit.add("cancelled", "host", reason=reason)

    def mark_paid(self, receipt: dict) -> None:
        """Called only after the payment provider confirms the capture."""
        if self.status != "ACCEPTED":
            raise TableError("only an accepted deal can be paid")
        if receipt["amount_minor"] != self.terms.price_minor:
            raise TableError("the captured amount does not match the deal")
        self.status = "PAID"
        self.audit.add("paid", "host", **receipt)

    # Views

    def view(self, viewer: Role | Literal["public"] = "public") -> dict:
        """State for one viewer. Only that person's own mandate is ever included."""
        mandate = self.mandates.get(viewer)
        return {
            "deal_id": self.deal_id,
            "viewer": viewer,
            "status": self.status,
            "listing": self.listing.model_dump(),
            "moves": [m.model_dump() for m in self.history],
            "max_turns": self.max_turns,
            "turn": self.turn if self.status == "NEGOTIATING" else None,
            "seated": {r: r in self.mandates for r in ("buyer", "seller")},
            "version": self.version,
            "terms": self.terms.model_dump() if self.terms else None,
            "terms_digest": self.terms_digest,
            "mediated": self.mediated,
            "evened": self.evened,
            "approvals": {r: a.method for r, a in self.approvals.items()},
            "mandate": mandate.model_dump() if mandate and not mandate.direct else None,
            "direct": self.direct,
            "events": self.audit.visible(viewer),
        }

    def dump(self) -> dict:
        """Everything needed to restore this table. Contains private limits, so keep it on disk."""
        return {
            "deal_id": self.deal_id,
            "listing": self.listing.model_dump(),
            "max_turns": self.max_turns,
            "seed": self.seed,
            "mandates": {r: m.model_dump() for r, m in self.mandates.items()},
            "history": [m.model_dump() for m in self.history],
            "status": self.status,
            "version": self.version,
            "terms": self.terms.model_dump() if self.terms else None,
            "mediated": self.mediated,
            "evened": self.evened,
            "approvals": {r: a.model_dump() for r, a in self.approvals.items()},
            "events": self.audit.events,
        }

    @classmethod
    def load(cls, data: dict) -> "Table":
        table = cls(
            data["deal_id"], Listing(**data["listing"]), data["max_turns"], seed=data["seed"]
        )
        for mandate in data["mandates"].values():
            table._install(Mandate(**mandate))
        table.history = [Move(**m) for m in data["history"]]
        table.status = data["status"]
        table.version = data["version"]
        table.terms = Terms(**data["terms"]) if data["terms"] else None
        table.mediated = data["mediated"]
        table.evened = data.get("evened", False)
        table.approvals = {r: Approval(**a) for r, a in data["approvals"].items()}
        table.audit = AuditLog(data["events"])
        if not table.audit.verify():
            raise TableError("the stored audit log has been altered")
        return table

    def record(self) -> dict:
        """Finished deal in PACT's field names, for the later merge."""
        if self.status not in ("ACCEPTED", "PAID"):
            raise TableError("only an accepted deal can be exported")
        return {
            "id": self.deal_id,
            "version": self.version,
            "status": self.status,
            "objective": self.listing.title,
            "asking_minor": self.listing.asking_minor,
            "amount_minor": self.terms.price_minor,
            "currency": self.listing.currency,
            "criteria": [f"{i}:{o}" for i, o in sorted(self.terms.options.items())],
            "terms_digest": self.terms_digest,
            "offers": [m.model_dump(exclude_none=True) for m in self.history],
            "approvals": {r: a.model_dump() for r, a in self.approvals.items()},
        }

    def offer_from(self, role: Role) -> Move | None:
        """That side's most recent offer."""
        return next(
            (m for m in reversed(self.history) if m.role == role and m.action == "offer"), None
        )

    def waiting_on(self) -> list[Role]:
        return [r for r in ("buyer", "seller") if r not in self.approvals]

    def counterpart(self, role: Role) -> Mandate:
        return self.mandates[other(role)]
