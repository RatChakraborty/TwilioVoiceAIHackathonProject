"""The private side of the agent: taking a brief before the haggle and coaching during it.

Everything written here is heard by one person only.
"""

import re
from dataclasses import dataclass

from .domain import Listing, Mandate, Role, Style, Terms, describe_package, dollars, other
from .engine import Directive, step_size
from .guard import INVENTED, PRIVATE
from .listen import Heard, Listener, OptionWish
from .money import rejoin
from .points import MOST, merge, problem, to_client
from .points import listen as listen_for_points
from .table import Table, TableError

# A preference without an amount counts as this share of the asking price.
SOFT_PREFERENCE = 0.06

STYLE_TEXT = {"friendly": "friendly", "tough": "tough", "charming": "charming"}


def join(words: list[str], last: str = "or") -> str:
    if len(words) < 2:
        return "".join(words)
    return f"{', '.join(words[:-1])} {last} {words[-1]}"


def apply_wishes(
    values: dict[str, dict[str, int]], wishes: list[OptionWish], listing: Listing
) -> dict[str, dict[str, int]]:
    """Merge spoken preferences into option values. An issue never loses its last option."""
    merged = {issue: dict(options) for issue, options in values.items()}
    soft = int(listing.asking_minor * SOFT_PREFERENCE) // 100 * 100
    for wish in wishes:
        options = merged.setdefault(wish.issue, {})
        if not wish.acceptable:
            if len(options) > 1 or wish.option not in options:
                options.pop(wish.option, None)
            continue
        options.setdefault(wish.option, 0)
        worth = wish.worth_minor or (soft if wish.preferred else None)
        if worth is not None:
            rest = [v for o, v in options.items() if o != wish.option]
            options[wish.option] = min(rest, default=0) + worth
    return merged


class Briefing:
    """A short interview that ends with a mandate the person has heard and confirmed.

    The person can say what to argue with, and what to keep quiet about, in any answer. `quick` puts everything
    into one question.
    """

    def __init__(self, listing: Listing, role: Role, listener: Listener, quick: bool = False):
        self.quick = quick
        self.listing = listing
        self.role = role
        self.listener = listener
        self.limit: int | None = None
        self.values = {i.id: {o.id: 0 for o in i.options} for i in listing.issues}
        self.style: Style = "friendly"
        self.hands_off = False
        # What the agent may say out loud, and what it must not.
        self.say: list[str] = []
        self.keep: list[str] = []
        self.refused: list[tuple[str, str]] = []
        self.steps = ["limit"]
        if not quick:
            self.steps += [f"issue:{i.id}" for i in listing.issues if len(i.options) > 1]
            self.steps += ["points"]
        self.steps += ["confirm"]
        self.misses = 0
        self.confirmed = False

    @property
    def step(self) -> str:
        return self.steps[0]

    def question(self) -> str:
        if self.step == "limit":
            if self.quick:
                item = self.listing.title[:1].lower() + self.listing.title[1:]
                most = "most you'd pay" if self.role == "buyer" else "least you'd take"
                return (
                    f"It's a {item}, for {dollars(self.listing.asking_minor)}. "
                    f"What's the {most}, and what should I bring up? Your limit stays between us."
                )
            if self.role == "buyer":
                return (
                    f"They're asking {dollars(self.listing.asking_minor)}. "
                    "What's the most you'd pay? This stays between us."
                )
            return (
                f"You're asking {dollars(self.listing.asking_minor)}. "
                "What's the least you'd accept? This stays between us."
            )
        if self.step.startswith("issue:"):
            issue = self.listing.issue(self.step.partition(":")[2])
            labels = join([o.label for o in issue.options])
            return issue.ask.get(self.role) or f"{issue.label}: {labels}. Which works for you?"
        if self.step == "points":
            example = (
                "like paying cash or something wrong with it"
                if self.role == "buyer"
                else "like how well it works"
            )
            return f"What should I use to argue your case, {example}? And is there anything to keep quiet?"
        return self.read_back()

    def read_back(self) -> str:
        verb = "Up to" if self.role == "buyer" else "No less than"
        lines = [f"{verb} {dollars(self.limit)}."]
        for issue in self.listing.issues:
            options = self.values[issue.id]
            gain = max(options.values()) - min(options.values())
            if len(issue.options) < 2 or (len(options) == len(issue.options) and not gain):
                continue  # Anything goes, so there's nothing to check.
            labels = join([o.label for o in issue.options if o.id in options])
            line = f"{issue.label}: {labels}"
            if gain:
                best = issue.option(max(options, key=options.get)).label
                line += f", and {best} is worth about {dollars(gain)} to you"
            lines.append(line + ".")
        if self.say:
            lines.append(
                f"I'll bring up that {join([to_client(p) for p in self.say], 'and that')}."
            )
        if self.keep:
            lines.append(
                f"I'll keep quiet that {join([to_client(p) for p in self.keep], 'and that')}."
            )
        for point, why in self.refused[:1]:
            lines.append(f"I can't say {to_client(point)}, because {why}.")
        lines.append(
            "I can close inside your limit without asking you."
            if self.hands_off
            else "I'll check with you before I close."
        )
        return " ".join([*lines, "Right?"])

    async def hear(self, text: str) -> str:
        """Take one answer and return what to say next."""
        step = self.step
        text = rejoin(text, self.listing.asking_minor)
        noted, text = self._note(text, step)
        focus = step.partition(":")[2] if step.startswith("issue:") else step
        # An amount in answer to "what should I bring up?" is not a new limit.
        focus = None if step == "points" else focus
        heard = await self.listener.hear(text, self.listing, self.role, focus, self.question())
        if step == "points":
            heard = heard.model_copy(update={"counter_minor": None})
        changed = self._absorb(heard, step)
        if isinstance(changed, str):
            return changed
        changed = changed or noted

        if step == "confirm":
            self.refused = [] if not noted else self.refused
            if heard.answer == "yes" and not changed:
                self.confirmed = True
                return "" if self.quick else "Great."
            if changed:
                return self.read_back()
            self.misses += 1
            return (
                "What should I change?"
                if heard.answer == "no"
                else "Sorry, is that right? You can say yes, or tell me what to change."
            )

        answered = {"limit": self.limit is not None, "points": True}.get(
            step, bool(heard.wishes) or heard.answer is not None or self.misses > 0
        )
        if not answered:
            self.misses += 1
            return "Sorry, I didn't catch that. " + self.question()
        self.misses = 0
        self.steps.pop(0)
        return self.question()

    def _note(self, text: str, step: str) -> tuple[bool, str]:
        """Store any reasons and secrets in an answer. Returns whether there were any, and the rest."""
        told = listen_for_points(text, self.role, asked=step == "points", limit_minor=self.limit)
        if step == "confirm" and not told.any:
            return self._swap(text), text
        self.say = [p for p in merge(self.say, told.say) if p not in told.keep]
        self.keep = merge(self.keep, told.keep)
        self.refused = told.refused or self.refused
        return told.any, told.rest

    def _swap(self, text: str) -> bool:
        """ "You can mention that" and "don't mention that", said about what was just read back."""
        if self.keep and re.search(
            r"\b(?:can|do|should|please) (?:say|mention|tell)\b", text, re.IGNORECASE
        ):
            if not problem(self.keep[-1], self.limit) and not re.search(r"\b(?:don't|not)\b", text):
                self.say = [*self.say, self.keep.pop()][-MOST:]
                return True
        elif self.say and re.search(
            r"\b(?:don't|do not) (?:say|mention|tell|bring)\b", text, re.IGNORECASE
        ):
            self.keep = [*self.keep, self.say.pop()][-MOST:]
            return True
        return False

    def _absorb(self, heard: Heard, step: str) -> bool | str:
        """Store what was said. Returns a correction to speak if an answer cannot be right."""
        before = (self.limit, str(self.values), self.style, self.hands_off)
        limit = heard.limit_minor
        if limit is None and step in ("limit", "confirm"):
            limit = heard.counter_minor
        if limit is not None:
            asking = self.listing.asking_minor
            if self.role == "seller" and limit > asking:
                return (
                    f"{dollars(limit)} is more than your asking price of {dollars(asking)}. "
                    "What's the least you'd accept?"
                )
            if limit < 100 or limit > asking * 3:
                return f"I heard {dollars(limit)}, which seems off. What's the right amount?"
            self.limit = limit
        self.values = apply_wishes(self.values, heard.wishes, self.listing)
        self.style = heard.style or self.style
        if heard.hands_off is not None:
            self.hands_off = heard.hands_off
        return before != (self.limit, str(self.values), self.style, self.hands_off)

    def mandate(self) -> Mandate:
        if not self.confirmed:
            raise TableError("the brief has not been confirmed")
        return Mandate(
            role=self.role,
            limit_minor=self.limit,
            values=self.values,
            style=self.style,
            auto_close=self.hands_off,
            # The limit can change after a point was made, so look at each one again.
            say=[p for p in self.say if not problem(p, self.limit)],
            keep=self.keep,
        )


@dataclass
class Reply:
    text: str
    # False keeps the haggle paused while the person answers a question.
    resume: bool = True
    # Something to ask the other side out loud.
    ask: str = ""


class Coach:
    """Handles private words from one person while the haggle is running."""

    def __init__(self, table: Table, role: Role, listener: Listener, cap_minor: int | None = None):
        self.table = table
        self.role = role
        self.listener = listener
        # The size of the card hold. A buyer's limit can never be raised past it.
        self.cap = cap_minor
        self.pending: tuple[str, int | None, Directive | None] | None = None
        # What we think they meant, while we ask whether that is right.
        self.guess: Heard | None = None
        self.asked = ""

    @property
    def mandate(self) -> Mandate:
        return self.table.mandates[self.role]

    async def hear(self, text: str, early: bool = False) -> Reply:
        """`early` means this was said before the pending question was asked, so a yes in it
        cannot be the answer."""
        heard = await self.listener.hear(
            text, self.table.listing, self.role, "confirm" if self.pending else None, self.asked
        )
        bare = heard.bare
        if self.pending and early and bare:
            return Reply(self.asked, resume=False)
        if self.pending and (early or (heard.answer == "no" and not bare)):
            # A new instruction, such as "no, offer two hundred", replaces the question.
            self.pending = None
        if self.pending:
            if heard.answer:
                reply = self._settle(heard.answer == "yes")
                self.asked = "" if reply.resume else reply.text
                return reply
            if heard.empty:
                return Reply(f"Sorry, yes or no? {self.asked}", resume=False)
            self.pending = None
        reply = self._check(heard) or self._act(heard)
        self.asked = "" if reply.resume else reply.text
        return reply

    def _check(self, heard: Heard) -> Reply | None:
        """Ask first if the model hesitated. Walking away or a looser limit is always asked about,
        and repeating the offers does no harm."""
        if heard.sure or heard.bare or heard.walk or heard.ask:
            return None
        looser = heard.limit_minor is not None and self._loosens(heard.limit_minor)
        only_limit = heard == Heard(limit_minor=heard.limit_minor, sure=False)
        if heard == Heard(repeat=True, sure=False) or (looser and only_limit):
            return None
        self.pending = ("guess", None, None)
        self.guess = heard.model_copy(update={"sure": True})
        return Reply(f"Do you want me to {self._in_words(heard)}?", resume=False)

    def _in_words(self, heard: Heard) -> str:
        parts = []
        if heard.accept:
            parts.append("take their offer")
        if heard.limit_minor is not None:
            parts.append(f"set your limit to {dollars(heard.limit_minor)}")
        if heard.counter_minor is not None:
            parts.append(f"say {dollars(heard.counter_minor)}")
        if heard.hold:
            parts.append("hold firm")
        if heard.nudge:
            way = "meet them in the middle" if heard.nudge == "middle" else f"go {heard.nudge}"
            parts.append(way)
        if heard.style:
            parts.append(f"be {STYLE_TEXT[heard.style]}")
        if heard.hands_off is not None:
            parts.append(f"close {'without' if heard.hands_off else 'only after'} asking you")
        for wish in heard.wishes:
            options = self.table.listing.issue(wish.issue).options
            rest = [o for o in options if o.id != wish.option]
            if wish.acceptable or len(rest) == 1:
                # Ruling out one of two is clearer as asking for the other.
                option = (
                    rest[0] if not wish.acceptable else next(o for o in options if o not in rest)
                )
                parts.append(f"ask for {option.phrase}")
            else:
                parts.append(f"avoid {next(o for o in options if o not in rest).phrase}")
        if heard.remark:
            parts.append("pass that on")
        return join(list(dict.fromkeys(parts)), "and") or "tell you where we are"

    def _settle(self, yes: bool) -> Reply:
        kind, limit, directive = self.pending
        self.pending = None
        if not yes:
            return Reply("Okay, no change.")
        if kind == "guess":
            return self._act(self.guess)
        if kind == "walk":
            self.table.instruct(self.role, Directive(walk=True))
            return Reply("Okay, I'll end it politely.")
        self.table.revise(self._changed(limit_minor=limit))
        if directive:
            self.table.instruct(self.role, directive)
        return Reply(f"Done. {dollars(limit)} it is.")

    def _changed(self, **change) -> Mandate:
        """A checked copy, because model_copy alone would accept a negative limit."""
        return Mandate.model_validate({**self.mandate.model_dump(), **change})

    def _ask_limit(self, limit: int, directive: Directive | None = None) -> Reply:
        if self.role == "buyer" and self.cap is not None and limit > self.cap:
            return Reply(
                f"Your card hold only covers {dollars(self.cap)}, so I can't go past that."
            )
        asking = self.table.listing.asking_minor
        if limit < max(100, asking // 20) or limit > asking * 3:
            return Reply("That amount seems off, so I'll leave things as they are.")
        self.pending = ("limit", limit, directive)
        verb = "raise your limit to" if self.role == "buyer" else "go as low as"
        return Reply(f"Just to be sure, {verb} {dollars(limit)}?", resume=False)

    def _loosens(self, limit: int) -> bool:
        current = self.mandate.limit_minor
        return limit > current if self.role == "buyer" else limit < current

    def _act(self, heard: Heard) -> Reply:
        if heard.bare:
            return Reply(
                "I didn't catch an instruction. You can say hold firm, take it, "
                "or offer a different amount."
            )
        if heard.walk:
            self.pending = ("walk", None, None)
            return Reply("You want me to walk away from this?", resume=False)

        if heard == Heard(
            ask=heard.ask, answer=heard.answer, question=heard.question, sure=heard.sure
        ):
            return Reply("Okay, I'll ask them.", ask=heard.ask)

        done: list[str] = []
        # A remark is stored with the move, where the other side can read it, so check it here.
        unsafe = bool(PRIVATE.search(heard.remark) or INVENTED.search(heard.remark))
        directive = Directive(remark="" if unsafe else heard.remark, hold=heard.hold)
        try:
            if note := self._update_mandate(heard, directive):
                done.append(note)
        except TableError:
            return Reply(
                "I can't take back the offer we just made, but I'll go carefully from here."
            )

        if heard.limit_minor is not None and self._loosens(heard.limit_minor):
            return self._ask_limit(heard.limit_minor)

        if heard.accept:
            offer = self.table.offer_from(other(self.role))
            if offer is None:
                return Reply("There's no offer to take yet. I'll keep going.")
            best = max((t for t in (offer.terms, offer.alternative) if t), key=self._surplus)
            gap = self._surplus(best)
            if gap < 0:
                sign = 1 if self.role == "buyer" else -1
                return self._ask_limit(
                    self.mandate.limit_minor - sign * gap, Directive(accept=True)
                )
            directive.accept = True
            done.append("Okay, I'll take it.")
        elif heard.counter_minor is not None:
            needed = self._limit_for(heard.counter_minor, directive)
            if self._loosens(needed):
                directive.price_minor = heard.counter_minor
                return self._ask_limit(needed, directive)
            directive.price_minor = heard.counter_minor
            done.append(f"Okay, I'll say {dollars(heard.counter_minor)}.")
        elif heard.hold:
            done.append("Holding firm.")
        elif heard.nudge:
            price = self._nudged(heard.nudge)
            if price is None:
                directive.hold = True
                done.append("I won't give them any more this time.")
            else:
                needed = self._limit_for(price, directive)
                directive.price_minor = price
                if self._loosens(needed):
                    return self._ask_limit(needed, directive)
                done.append(f"Okay, I'll say {dollars(price)}.")
        if unsafe:
            done.append("I can't pass that on. It hints at your limit or at other offers.")
        elif heard.remark:
            done.append("I'll pass that on.")
        if directive != Directive():
            self.table.instruct(self.role, directive)
        if not done:
            done.append(self.status())
        return Reply(" ".join(done))

    def _nudged(self, way: str) -> int | None:
        """The next price for a vague instruction. None means giving no more ground, because an
        offer that was already made can't be made worse."""
        asking = self.table.listing.asking_minor
        step = 2 * step_size(asking)
        mine, theirs = self.table.offer_from(self.role), self.table.offer_from(other(self.role))
        buying = self.role == "buyer"
        if way == "middle" and mine and theirs:
            total = mine.terms.price_minor + theirs.terms.price_minor
            return round(total / 2 / (step // 2)) * (step // 2)
        generous = way == "middle" or (way == "higher") == buying
        if mine:
            if not generous:
                return None
            price = mine.terms.price_minor + (step if buying else -step)
            if theirs:
                # Never offer them more than they asked for.
                limit = min if buying else max
                price = limit(price, theirs.terms.price_minor)
            return max(step, price)
        if not buying:
            return asking if not generous else max(step, asking - step)
        opening = asking * (80 if generous else 60) // 100 // step * step
        return max(step, min(opening, self.mandate.limit_minor))

    def _surplus(self, terms: Terms) -> int:
        if not self.mandate.allows(terms.options):
            return -self.table.listing.asking_minor * 2
        return self.mandate.surplus(terms)

    def _limit_for(self, price: int, directive: Directive) -> int:
        """The limit this price would need for the package we would offer it with."""
        mine = self.table.offer_from(self.role)
        package = directive.options or (mine.terms.options if mine else None)
        gap = self.mandate.shortfall(package) if package and self.mandate.allows(package) else 0
        return price + gap if self.role == "buyer" else price - gap

    def _update_mandate(self, heard: Heard, directive: Directive) -> str:
        """Apply style, options and tighter limits. Looser limits need a spoken yes."""
        change: dict = {}
        notes: list[str] = []
        if heard.style and heard.style != self.mandate.style:
            change["style"] = heard.style
            notes.append(f"Switching to {STYLE_TEXT[heard.style]}.")
        limit = heard.limit_minor
        if limit is not None and limit >= 100 and not self._loosens(limit):
            change["limit_minor"] = limit
            notes.append(f"Your limit is now {dollars(limit)}.")
        if heard.wishes:
            change["values"] = apply_wishes(self.mandate.values, heard.wishes, self.table.listing)
        if change:
            self.table.revise(self._changed(**change))
        if heard.wishes:
            notes.append(self._raise_options(heard.wishes, directive))
        return " ".join(notes)

    def _raise_options(self, wishes: list[OptionWish], directive: Directive) -> str:
        """Put newly offered options on the table next turn, if the other side can do them."""
        listing, shared = self.table.listing, self.table.shared
        wanted = {w.issue: w.option for w in wishes if w.acceptable}
        possible = {i: o for i, o in wanted.items() if o in shared[i]}
        if not wanted:
            return "Noted. I'll avoid that."
        if not possible:
            return "They can't do that, but I'll keep it in mind."
        latest = self.table.history[-1].terms if self.table.history else None
        base = latest.options if latest else {i.id: shared[i.id][0] for i in listing.issues}
        package = {**base, **possible}
        if self.mandate.allows(package) and all(o in shared[i] for i, o in package.items()):
            directive.options = package
        return f"Good idea. I'll bring up {describe_package(listing, possible)}."

    def status(self) -> str:
        theirs = self.table.offer_from(other(self.role))
        mine = self.table.offer_from(self.role)
        parts = []
        if theirs:
            parts.append(f"They're at {dollars(theirs.terms.price_minor)}")
        if mine:
            parts.append(f"we're at {dollars(mine.terms.price_minor)}")
        text = " and ".join(parts) or "We're just getting started"
        return f"{text[:1].upper()}{text[1:]}. I'll keep going."
