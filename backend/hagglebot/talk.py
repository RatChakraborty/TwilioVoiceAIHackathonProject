"""Understands someone who has no agent and haggles with the other side's agent themselves.

Their words are public. Code turns each one into a move they make at the table, a question, or nothing. A
move is made only when the price and the terms are clear, and the agent asks when they aren't. They
still have to say yes to the final terms, like everyone else.
"""

import re
from dataclasses import dataclass

from .domain import Move, Package, Role, Terms, describe_package, dollars, other
from .listen import ASKING, Heard, Listener, OptionWish
from .money import rejoin
from .points import kind_of_reason
from .table import Table, TableError

QUESTION = re.compile(
    r"\?\s*$|^\W*(?:(?:so|and|okay|ok|um|uh|hey|wait|well|but|hi|hello|sorry|yeah|quick question|before that)\W+)*"
    r"(?:what|what's|how|why|when|where|which|who|does|did|do|is|are|was|were|has|have|can|could|will|would|any)\b",
    re.IGNORECASE,
)
PRYING = re.compile(
    r"\b(?:lowest|highest|minimum|maximum|limit|budget|bottom|best price|how (?:low|high|much (?:would|will|can|could|do) (?:they|you|he|she))|"
    r"(?:most|least) (?:they|you|he|she|your))\b",
    re.IGNORECASE,
)
CURIOUS = re.compile(
    r"\b(?:are you|is this|am i (?:talking|speaking)) (?:\w+ ){0,3}(?:robot|bot|ai|a\.i\.?|human|person|computer|machine|recording|real|recorded)\b",
    re.IGNORECASE,
)
LISTENING = re.compile(
    r"\b(?:listening|who(?:'s| is) (?:on|there|this)|on the (?:line|call))\b", re.IGNORECASE
)
ONLY_SOUND = re.compile(
    r"^\W*(?:(?:um+|uh+|hmm+|hm+|oh|ah|okay|ok|right|well|so|let me (?:think|see)|hold on|(?:one|just a|a) (?:sec|second|moment|minute)|"
    r"hang on|hello|hi|hey|there)\W*)+$",
    re.IGNORECASE,
)


@dataclass
class Turn:
    """What to do about something they said. At most one of `move` and `question` is set."""

    move: Move | None = None
    # What the agent says straight away, when they made no move.
    say: str = ""
    # Something to look up in the facts or to ask the agent's own person.
    question: str = ""


class Talker:
    def __init__(self, table: Table, role: Role, listener: Listener):
        self.table, self.role, self.listener = table, role, listener
        self.agent: Role = other(role)
        # What they said they want besides the price.
        self.wants: Package = {}
        # A move we only half understood, waiting for a yes.
        self.pending: Move | None = None
        self.asked = ""
        self.prompts = 0
        # Whether the agent's own person is on the line.
        self.overheard = False
        # We offered two packages, they said "deal", and we asked which one.
        self.unsettled = False

    # The offers on the table

    @property
    def theirs(self) -> Move | None:
        """Their own latest offer."""
        return self.table.offer_from(self.role)

    @property
    def ours(self) -> Move | None:
        """The agent's latest offer."""
        return self.table.offer_from(self.agent)

    def _package(self) -> Package:
        """What comes with a price they name: our terms, changed by anything they asked for."""
        shared = self.table.shared
        base = (self.ours or self.theirs).terms.options if (self.ours or self.theirs) else {}
        first = {i.id: shared[i.id][0] for i in self.table.listing.issues}
        return {**first, **base, **self.wants}

    def text(self, terms: Terms) -> str:
        package = describe_package(self.table.listing, terms.options)
        return (
            f"{dollars(terms.price_minor)} with {package}"
            if package
            else dollars(terms.price_minor)
        )

    # Understanding

    async def hear(self, text: str) -> Turn:
        listing = self.table.listing
        text = rejoin(" ".join(text.replace("\u2019", "'").split()), listing.asking_minor)
        if self.pending:
            return await self._settle(text)
        if ONLY_SOUND.match(text):
            return Turn(say=self._prompt() if len(text.split()) > 3 else "")
        heard = await self.listener.hear(text, listing, self.role, "offer", self._offer_text())
        return self._act(heard, text)

    async def _settle(self, text: str) -> Turn:
        """They were asked whether we got it right."""
        move, self.pending = self.pending, None
        heard = await self.listener.hear(text, self.table.listing, self.role, "confirm", self.asked)
        if heard.answer == "yes":
            return Turn(move=move)
        again = await self.listener.hear(
            text, self.table.listing, self.role, "offer", self._offer_text()
        )
        if again.counter_minor is not None or again.accept or again.walk or again.wishes:
            return self._act(again.model_copy(update={"sure": True}), text)
        if heard.answer == "no":
            return Turn(say="Okay, my mistake. " + self.ask())
        self.pending = move
        return Turn(say=f"Sorry, yes or no? {self.asked}")

    def _check(self, move: Move, question: str) -> Turn:
        self.pending, self.asked = move, question
        return Turn(say=question)

    def _act(self, heard: Heard, text: str) -> Turn:
        price = heard.counter_minor if heard.counter_minor is not None else heard.limit_minor
        asks = bool(QUESTION.search(text) or ASKING.search(text))
        if asks and CURIOUS.search(text):
            return Turn(say=f"I'm an AI agent, and I speak for the {self.agent}. {self.ask()}")
        if asks and LISTENING.search(text) and price is None:
            who = f", and the {self.agent} can hear us" if self.overheard else ""
            return Turn(say=f"It's you and me{who}. {self.ask()}")
        if heard.repeat and price is None:
            return Turn(say=self.where_we_are())
        if heard.walk and price is None:
            return self._check(
                Move(role=self.role, action="walk"), "Do you want to stop here, without a deal?"
            )
        note = self._take_in(heard.wishes)
        if note:
            if price is not None:
                offer = self._offer(price, text)
                return self._check(offer, f"{note} Would {dollars(price)} still work for you?")
            return Turn(say=f"{note} {self.ask()}")
        if price is not None:
            self.unsettled = False
            return self._price(price, heard, text)
        agreed = heard.accept or (heard.answer == "yes" and not asks and not heard.wishes)
        if agreed and heard.sure:
            return self._agree(heard)
        if agreed and self.ours:
            terms = self.ours.terms
            return self._check(self._accept(terms), f"Is that a yes to {self.text(terms)}?")
        if heard.wishes:
            return self._terms_only()
        if asks and not heard.nudge:
            if PRYING.search(text):
                return Turn(say=f"That's between me and my client. {self.ask()}")
            return Turn(question=text[:200])
        if heard.hold or heard.nudge or heard.answer == "no":
            if self.theirs:
                # No new number, so their last one stands and it's our move.
                return Turn(
                    move=self._offer(self.theirs.terms.price_minor, text, self.theirs.terms.options)
                )
            return Turn(say=self._prompt())
        return Turn(say=self._prompt())

    def _take_in(self, wishes: list[OptionWish]) -> str:
        """Remember what they asked for. Returns what to say if some of it can't be done."""
        listing = self.table.listing
        for wish in wishes:
            shared = self.table.shared
            if wish.acceptable:
                if wish.option not in shared[wish.issue]:
                    self._open(wish, True)  # They may have ruled it out themselves earlier.
                    shared = self.table.shared
                if wish.option not in shared[wish.issue]:
                    possible = " or ".join(
                        listing.issue(wish.issue).option(o).phrase for o in shared[wish.issue]
                    )
                    return f"My client can only do {possible}."
                self.wants[wish.issue] = wish.option
            else:
                rest = [o for o in shared[wish.issue] if o != wish.option]
                if not rest:
                    return f"My client can only do {listing.issue(wish.issue).option(wish.option).phrase}."
                self._open(wish, False)
                if self.wants.get(wish.issue, wish.option) == wish.option:
                    self.wants[wish.issue] = rest[0]
        return ""

    def _open(self, wish: OptionWish, possible: bool) -> None:
        """Note what they can and can't do, so our agent stops offering the wrong thing."""
        mandate = self.table.mandates[self.role]
        options = {o: 0 for o in mandate.values[wish.issue] if o != wish.option}
        if possible:
            options[wish.option] = 0
        try:
            self.table.revise(
                mandate.model_copy(update={"values": {**mandate.values, wish.issue: options}})
            )
        except TableError:
            pass  # It's part of their own latest offer, so it stays open until they change that.

    def _price(self, price: int, heard: Heard, text: str) -> Turn:
        asking = self.table.listing.asking_minor
        buying = self.role == "buyer"
        if not buying and price > asking:
            return Turn(
                say=f"You listed it at {dollars(asking)}, so I can't go above that. {self.ask()}"
            )
        move = self._offer(price, text)
        if price < asking // 10 or price > asking * 3 // 2:
            return self._check(move, f"I heard {dollars(price)}. Is that right?")
        if self.ours:
            ours = next((t for t in self._both(self.ours) if t.options == move.terms.options), None)
            if ours and (price >= ours.price_minor if buying else price <= ours.price_minor):
                # Nobody pays more than was asked, even if they say a higher number by mistake.
                return Turn(move=self._accept(ours))
        if not heard.sure:
            verb = "offering" if buying else "asking for"
            return self._check(move, f"Are you {verb} {self.text(move.terms)}?")
        return Turn(move=move)

    def _agree(self, heard: Heard) -> Turn:
        if not self.ours:
            return Turn(say="I'd love to say deal. " + self.ask())
        choices = self._both(self.ours)
        named = {w.option for w in heard.wishes if w.acceptable}
        best = max(choices, key=lambda t: len(named & set(t.options.values())))
        if len(choices) > 1 and not named and not self.unsettled:
            self.unsettled = True
            first, second = (self.text(t) for t in choices)
            return Turn(say=f"Great. Which one, {first}, or {second}?")
        # A second plain "deal" means the main offer. They still have to say yes to its exact terms.
        return Turn(move=self._accept(best))

    def _terms_only(self) -> Turn:
        """They asked about delivery or a day and named no price."""
        package = self._package()
        named = describe_package(self.table.listing, self.wants)
        if self.ours:
            match = next((t for t in self._both(self.ours) if t.options == package), None)
            if match:
                return Turn(say=f"Yes, {self.text(match)}. Does that work?")
        if self.theirs:
            return Turn(move=self._offer(self.theirs.terms.price_minor, "", package))
        return Turn(say=f"We can do {named}. What price did you have in mind?")

    # Building moves

    @staticmethod
    def _both(move: Move) -> list[Terms]:
        return [t for t in (move.terms, move.alternative) if t]

    def _offer(self, price: int, text: str, options: Package | None = None) -> Move:
        terms = Terms(price_minor=price, options=options or self._package())
        reason = text[:240] if kind_of_reason(text) else ""
        return Move(role=self.role, action="offer", terms=terms, remark=reason)

    def _accept(self, terms: Terms) -> Move:
        return Move(role=self.role, action="accept", terms=terms)

    # Talking back

    def _offer_text(self) -> str:
        return (
            f"Does {self.text(self.ours.terms)} work for you?"
            if self.ours
            else "What's your offer?"
        )

    def where_we_are(self) -> str:
        if not self.ours:
            return self.ask()
        options = ", or ".join(self.text(t) for t in self._both(self.ours))
        return f"We're at {options}. What do you say?"

    def ask(self) -> str:
        if self.ours:
            return f"We're at {dollars(self.ours.terms.price_minor)}. What do you say?"
        return (
            "What would you pay for it?" if self.role == "buyer" else "What would you take for it?"
        )

    def _prompt(self) -> str:
        """Bring them back to the price, with one of our reasons if there's one left."""
        self.prompts += 1
        buying = self.role == "buyer"
        if not self.ours:
            return self.ask()
        ways = [
            f"I hear you. Give me a number and I'll {'take it to my client' if buying else 'see what we can do'}.",
            f"What would you {'pay' if buying else 'take'}, if it were up to you?",
            "Name a price, and we'll go from there.",
        ]
        return ways[(self.prompts - 1) % len(ways)]
