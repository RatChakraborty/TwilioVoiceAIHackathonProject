"""Runs one haggle live across both phone lines.

Both people hear the same lines in the same order. The next line starts only after every open line
has finished the last one. When someone speaks, the haggle pauses, the other person is told to hold
on, and only that person's own agent answers.

One side can also be a person without an agent. Then the other side's agent talks with them directly, and the
person it works for listens in and whispers as usual.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from .advisor import Coach
from .answers import DUNNO, as_answer, look_up, passed_on, private, spoken_question
from .domain import Move, Role, Terms, describe_package, dollars, other
from .guard import Blocked
from .leg import Leg, Timing
from .listen import Listener, by_rule
from .money import amounts
from .points import problem
from .quality import Quality
from .speech import Speaker
from .strategy import Strategist
from .table import Table, TableError
from .talk import Talker

log = logging.getLogger(__name__)

ROLES: tuple[Role, Role] = ("buyer", "seller")
# After this many silences in a row the agent gives up on someone who isn't talking.
SILENCES = 4


@dataclass
class Prepared:
    revision: int
    move: Move
    line: str


class Room:
    def __init__(
        self,
        table: Table,
        listener: Listener,
        speaker: Speaker,
        *,
        simulated: set[Role] | None = None,
        keep_on_line: set[Role] | None = None,
        cap_minor: int | None = None,
        on_change: Callable[[dict], None] | None = None,
        settle: Callable[[], Awaitable[str]] | None = None,
        timing: Timing | None = None,
        strategist: Strategist | None = None,
    ):
        self.table = table
        self.listener = listener
        self.speaker = speaker
        self.strategist = strategist or Strategist()
        self.simulated = simulated or set()
        self.keep_on_line = keep_on_line or set()
        self.timing = timing or Timing()
        self.on_change = on_change or (lambda event: None)
        self.settle = settle
        self.legs: dict[Role, Leg] = {}
        self._goodbyes: set[asyncio.Task] = set()
        self.coaches = {
            role: Coach(table, role, listener, cap_minor if role == "buyer" else None)
            for role in ROLES
        }
        self.whispering: set[Role] = set()
        self._told_to_hold = False
        self._quiet = asyncio.Event()
        self._quiet.set()
        # When each person was last asked something. Words said before that are not an answer.
        self._asked_at: dict[Role, float] = {}
        self._joined = asyncio.Event()
        self._decided = asyncio.Event()
        self._timers: dict[Role, asyncio.TimerHandle] = {}
        self._locks = {role: asyncio.Lock() for role in ROLES}
        self.asking = False
        # For a person without an agent: what they said and we haven't answered yet.
        self.talker: Talker | None = None
        self._words: asyncio.Queue[str | None] = asyncio.Queue()
        self._came_back = False
        # Lines still playing to someone who listens in on that conversation.
        self._feeds: dict[Role, asyncio.Task] = {}
        # Questions that a person wants asked, and questions that an agent has for its own person.
        self._questions: list[tuple[Role, str]] = []
        self._wanted: dict[Role, asyncio.Future[str]] = {}
        # What each agent found out by asking its person, so nobody is asked twice.
        self.learned: dict[Role, list[str]] = {role: [] for role in ROLES}
        self.revision = 0
        self._silences = 0
        self.lines: list[dict] = []
        self.quality = Quality()
        self.done = asyncio.Event()
        self.task: asyncio.Task | None = None

    # People coming and going

    @property
    def open_legs(self) -> list[Leg]:
        return [leg for leg in self.legs.values() if leg.open]

    def _needed(self, role: Role) -> bool:
        """Someone who has not given standing permission must be on the line."""
        mandate = self.table.mandates.get(role)
        return role not in self.simulated and not (mandate and mandate.auto_close)

    def missing(self) -> list[Role]:
        return [
            r
            for r in ROLES
            if r not in self.table.mandates
            or (self._needed(r) and not (r in self.legs and self.legs[r].open))
        ]

    def join(self, leg: Leg) -> None:
        previous = self.legs.get(leg.role)
        if previous and previous is not leg:
            # End that call too. Otherwise it stays connected, silent and billed.
            self._goodbyes.add(task := asyncio.create_task(previous.hang_up()))
            task.add_done_callback(self._goodbyes.discard)
            self._came_back = leg.role == self.table.direct
        self.legs[leg.role] = leg
        self._joined.set()
        self.emit("joined", role=leg.role)

    def leave(self, leg: Leg) -> None:
        if self.legs.get(leg.role) is not leg:
            return
        leg.close()
        self._resume(leg.role)
        self._decided.set()
        if leg.role == self.table.direct:
            self._words.put_nowait(None)  # Stop waiting for them to say something.
        if (wanted := self._wanted.get(leg.role)) and not wanted.done():
            wanted.set_result("not sure")
        self.emit("left", role=leg.role)

    def start(self) -> asyncio.Task:
        """Run the haggle once. Calling again returns the same task."""
        if self.task is None:
            self.task = asyncio.create_task(self._run())
        return self.task

    def emit(self, kind: str, **details) -> None:
        self.on_change({"kind": kind, **details})

    # The haggle

    async def _run(self) -> None:
        try:
            self.table.start()
            self.emit("started")
            await self._introduce()
            await self._haggle()
            if self.table.status == "PROPOSED":
                await self._ask_for_approval()
            await self._wrap_up()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("haggle %s failed", self.table.deal_id)
            self._cancel("internal error")
            await self._everyone("Sorry, something went wrong on our side. Nothing was agreed.")
        finally:
            for timer in self._timers.values():
                timer.cancel()
            self.done.set()
            self.quality.unreported = sum(leg.unreported for leg in self.legs.values())
            self.quality.log(self.table.deal_id, self.table.status)
            self.emit("finished", status=self.table.status)
            for leg in self.open_legs:
                if leg.role not in self.keep_on_line:
                    await leg.hang_up()

    async def _introduce(self) -> None:
        direct = self.table.direct
        if direct is None:
            await self._everyone("Here we go. Speak up any time. Only I hear you.")
            return
        self.talker = Talker(self.table, direct, self.listener)
        agent = other(direct)
        hello = f"Hi, I'm an AI agent, and I haggle for the {agent}. "
        if self._here(agent):
            hello += "They can hear us both. "
        greetings = {direct: hello + "Just talk to me.", agent: None}
        greetings[agent] = (
            "Here we go. I'll talk with them. Whisper to me any time, and only I hear you."
        )
        voices = {direct: agent, agent: agent}
        await asyncio.gather(
            *(leg.tell(greetings[leg.role], voices[leg.role]) for leg in self.open_legs)
        )

    async def _haggle(self) -> None:
        upcoming: asyncio.Task[Prepared] | None = None
        try:
            while self.table.status == "NEGOTIATING":
                await self._quiet.wait()
                # A "one moment" may still be playing to the other person.
                await asyncio.gather(*(leg.finished() for leg in self.open_legs))
                if not await self._wait_for_missing():
                    return
                if self._questions:
                    await self._put_question(*self._questions.pop(0))
                    continue
                if self.table.turn == self.table.direct:
                    await self._their_turn()
                    continue
                ready = await upcoming if upcoming else await self._prepare()
                upcoming = None
                if self.whispering or ready.revision != self.revision:
                    # Someone spoke while this line was being written, so think again.
                    continue
                said = ready.line
                role = ready.move.role
                self.table.commit(ready.move)
                self.revision += 1
                self.lines.append({"role": role, "text": said, "turn": len(self.table.history)})
                self.emit("line", role=role, text=said)
                if self.table.status == "NEGOTIATING":
                    # Write the next line while this one is being heard.
                    upcoming = asyncio.create_task(self._prepare())
                self.quality.line_started()
                await self._everyone(said, voice=role, measure=True)
                await asyncio.sleep(self.timing.gap_seconds)
        finally:
            if upcoming:
                upcoming.cancel()

    async def _prepare(self) -> Prepared:
        revision = self.revision
        began = asyncio.get_running_loop().time()
        move = await self.strategist.next_move(self.table)
        said = next((s["text"] for s in reversed(self.lines) if s["role"] != move.role), "")
        line = await self.speaker.say(
            self.table.listing,
            move,
            self.table.mandates[move.role].style,
            list(self.table.history),
            said,
            self.table.seed,
            [spoken["text"] for spoken in self.lines],
            self.table.mandates[move.role].keep,
        )
        self.quality.writing.append(asyncio.get_running_loop().time() - began)
        return Prepared(revision, move, line)

    async def _everyone(self, text: str, voice: Role | None = None, measure: bool = False) -> None:
        """Speak on every open line and wait until all of them have finished."""
        ends: list[float] = []

        async def tell(leg: Leg) -> None:
            await leg.tell(text, voice)
            if leg.open and not leg.cut_short:
                ends.append(asyncio.get_running_loop().time())

        direct = self.table.direct
        if direct and voice:
            # A conversation can't wait until the person who listens in has caught up.
            for leg in self.open_legs:
                if leg.role != direct:
                    self._feed(leg, text, voice)
            await asyncio.gather(*(tell(leg) for leg in self.open_legs if leg.role == direct))
            return
        await self._caught_up()
        await asyncio.gather(*(tell(leg) for leg in self.open_legs))
        if measure:
            self.quality.line_ended(ends, disturbed=bool(self.whispering))

    # Talking with someone who has no agent

    def _feed(self, leg: Leg, text: str, voice: Role) -> None:
        """Play a line to someone who listens in, after everything they haven't heard yet."""
        before = self._feeds.get(leg.role)

        async def play() -> None:
            if before:
                await asyncio.wait({before})
            await leg.finished()
            await leg.tell(text, voice)

        self._feeds[leg.role] = asyncio.create_task(play())

    async def _caught_up(self, role: Role | None = None) -> None:
        waiting = [t for r, t in self._feeds.items() if role in (None, r) and not t.done()]
        if waiting:
            await asyncio.wait(waiting)

    async def _speak(self, role: Role, text: str) -> None:
        """Something an agent says between moves."""
        self.lines.append(
            {"role": role, "text": text, "turn": len(self.table.history), "talk": True}
        )
        self.emit("line", role=role, text=text)
        await self._everyone(text, voice=role)

    async def _next_words(self) -> str | None:
        """What the person without an agent says next, or None if they left or said nothing."""
        role = self.table.direct
        try:
            text = await asyncio.wait_for(self._words.get(), self.timing.silence_seconds)
        except TimeoutError:
            return ""
        while text is not None and not self._words.empty():
            more = self._words.get_nowait()  # Speech recognition can cut one sentence in two.
            text = None if more is None else f"{text} {more}"
        if text:
            self.lines.append(
                {"role": role, "text": text, "turn": len(self.table.history), "person": True}
            )
            self.emit("line", role=role, text=text)
            listener = self.legs.get(other(role))
            if listener and listener.open:
                self._feed(listener, text[:240], role)
        return text

    async def _their_turn(self) -> None:
        """Listen to the person without an agent, and answer or make their move."""
        table, role = self.table, self.table.direct
        agent = other(role)
        if not table.history and role == "seller":
            # The listing is the seller's opening offer, so nobody has to say it.
            options = {i: o[0] for i, o in table.shared.items()}
            table.commit(
                Move(
                    role=role,
                    action="offer",
                    terms=Terms(price_minor=table.listing.asking_minor, options=options),
                )
            )
            return
        if self._came_back:
            self._came_back = False
            await self._speak(agent, f"Welcome back. {self.talker.where_we_are()}")
        text = await self._next_words()
        if text is None:
            return
        if not text:
            self._silences += 1
            if self._silences >= SILENCES:
                self._cancel("the person stopped talking")
                return
            nudges = [
                f"Take your time. {self.talker.where_we_are()}",
                "Are you still there?",
                "I'll wait a little longer. If it's a no, you can just say so.",
            ]
            await self._speak(agent, nudges[min(self._silences, len(nudges)) - 1])
            return
        self._silences = 0
        await self._quiet.wait()
        self.talker.overheard = self._here(agent)
        turn = await self.talker.hear(text)
        if turn.question:
            line = await self._find_answer(agent, turn.question)
            await self._speak(agent, f"{line} {self.talker.ask()}")
        elif turn.say:
            await self._speak(agent, turn.say)
        elif turn.move:
            try:
                table.commit(turn.move)
            except Blocked as error:
                log.info("a spoken move was refused: %s", error)
                await self._speak(agent, f"I can't do that one. {self.talker.ask()}")
                return
            self.revision += 1
            self.emit("moved", role=role)

    # Questions about the deal

    async def _put_question(self, role: Role, ask: str) -> None:
        """Ask the other side something for one person, out loud."""
        them = other(role)
        await self._speak(role, spoken_question(ask, role))
        if them != self.table.direct:
            await self._speak(them, await self._find_answer(them, ask))
            return
        text = await self._next_words()
        if text and amounts(text):
            self._words.put_nowait(text)  # They named a price as well, so deal with that next.

    async def _find_answer(self, role: Role, question: str) -> str:
        """What this side's agent can say to a question. It asks its person if it doesn't know."""
        table, mandate = self.table, self.table.mandates[role]
        if private(question, mandate):
            return "My client would rather keep that private."
        fact = await look_up(
            question, table.listing, mandate, self.learned[role], self.listener.local
        )
        if fact:
            table.spent.add(fact)
            return fact.rstrip(".!") + "."
        leg = self.legs.get(role)
        if role in self.simulated or not (leg and leg.open):
            return "I don't know that one, and I won't guess."
        await self._speak(role, "Good question. Let me ask my client.")
        return await self._ask_person(role, leg, question)

    async def _ask_person(self, role: Role, leg: Leg, question: str) -> str:
        wanted = self._wanted[role] = asyncio.get_running_loop().create_future()
        try:
            await self._caught_up(role)
            self._asked_at[role] = asyncio.get_running_loop().time()
            self.emit("asked", role=role)
            await leg.tell(f"{passed_on(question)} What should I tell them?")
            reply = await asyncio.wait_for(wanted, self.timing.answer_seconds)
        except TimeoutError:
            return "My client isn't sure about that one."
        finally:
            self._wanted.pop(role, None)
        if DUNNO.search(reply):
            return "My client isn't sure about that one."
        answer = as_answer(reply, question, role)
        if not answer:
            return "My client isn't sure about that one."
        if why := problem(answer, self.table.mandates[role].limit_minor):
            await leg.tell(f"I can't say that, because {why}.")
            return "I can't say more about that."
        self.learned[role].append(answer)
        return f"{answer}."

    def _is_answer(self, role: Role, text: str, said_at: float) -> bool:
        """True if these words answer what this person's agent just asked them."""
        wanted = self._wanted.get(role)
        if not wanted or wanted.done() or self._too_soon(role, said_at):
            return False
        heard = by_rule(text, self.table.listing, role)
        # "Offer 200" or "take it" is still an instruction.
        return not (heard.counter_minor or heard.limit_minor or heard.accept or heard.walk)

    async def _wait_for_missing(self) -> bool:
        """Give a dropped caller time to come back. Returns False if they do not."""
        while missing := [r for r in self.missing() if r in self.table.mandates]:
            self._joined.clear()
            self.emit("waiting", role=missing[0])
            await self._everyone("Hold on, we lost the other line. Giving them a moment.")
            try:
                await asyncio.wait_for(self._joined.wait(), self.timing.rejoin_seconds)
            except TimeoutError:
                self._cancel("a caller did not return")
                return False
        return True

    # Private words

    def heard_noise(self, role: Role) -> None:
        """The person started talking. Pause at once, before we know what they said."""
        if role == self.table.direct or role in self._wanted:
            return  # They are talking to the other side, or answering us.
        if self.table.status != "NEGOTIATING" or self.done.is_set():
            return
        self._pause(role)
        self._arm(role, self.timing.noise_seconds)

    async def hear(self, role: Role, text: str, said_at: float | None = None) -> None:
        """A finished sentence from one person. `said_at` is when it reached us."""
        said_at = asyncio.get_running_loop().time() if said_at is None else said_at
        if self.table.status == "NEGOTIATING":
            if role == self.table.direct:
                if text.strip():
                    self._words.put_nowait(text.strip())
                return
            if self._is_answer(role, text, said_at):
                self._wanted[role].set_result(text)
                return
        async with self._locks[role]:
            if self.table.status == "NEGOTIATING":
                await self._whisper(role, text, said_at)
            elif self.table.status == "PROPOSED" and self.asking:
                if not self._too_soon(role, said_at):
                    await self._answer(role, text)
                elif role in self.table.waiting_on():
                    # A yes from before the question does not count, but it still gets a reply.
                    await self.legs[role].tell(
                        f"Just checking, do you accept {self._terms_text()}?"
                    )

    def _too_soon(self, role: Role, said_at: float) -> bool:
        asked = self._asked_at.get(role)
        return asked is not None and said_at < asked + self.timing.reaction_seconds

    async def _whisper(self, role: Role, text: str, said_at: float) -> None:
        self._pause(role)
        self._disarm(role)
        leg = self.legs[role]
        missed = leg.cut_short and self.lines and self.lines[-1]["role"] != role
        self.emit("whisper", role=role)
        began = asyncio.get_running_loop().time()
        reply = await self.coaches[role].hear(text, early=self._too_soon(role, said_at))
        self.quality.whispers.append(asyncio.get_running_loop().time() - began)
        self.revision += 1
        spoken = reply.text
        latest = self.table.history[-1] if self.table.history else None
        if missed and reply.resume and latest and latest.terms:
            # They talked over the other side, so say what they missed.
            theirs = dollars(latest.terms.price_minor)
            if theirs not in spoken:
                spoken += f" They'd just said {theirs}."
        if reply.ask:
            self._questions.append((role, reply.ask))
        await self._caught_up(role)
        if not reply.resume:
            self._asked_at[role] = asyncio.get_running_loop().time()
        await leg.tell(spoken)
        if reply.resume:
            self._resume(role)
        else:
            self._arm(role, self.timing.answer_seconds)

    def _pause(self, role: Role) -> None:
        first = not self.whispering
        self.whispering.add(role)
        self._quiet.clear()
        if first:
            self.emit("paused", role=role)
            self._told_to_hold = False
        partner = self.legs.get(other(role))
        listening = self.table.direct and self.table.turn == self.table.direct
        if partner and partner.open and not self._told_to_hold and not listening:
            self._told_to_hold = True
            asyncio.create_task(self._ask_to_hold(role, partner))

    async def _ask_to_hold(self, role: Role, partner: Leg) -> None:
        # Let the current line finish first, then explain the silence.
        await partner.finished()
        await asyncio.sleep(self.timing.gap_seconds)
        if role in self.whispering and partner.role not in self.whispering:
            await partner.tell("One moment, I'm checking with my client.", voice=role)

    def _resume(self, role: Role) -> None:
        self._disarm(role)
        if role not in self.whispering:
            return
        self.whispering.discard(role)
        if not self.whispering:
            self.emit("resumed")
            self._quiet.set()

    def _arm(self, role: Role, seconds: float) -> None:
        self._disarm(role)
        self._timers[role] = asyncio.get_running_loop().call_later(seconds, self._give_up, role)

    def _disarm(self, role: Role) -> None:
        if timer := self._timers.pop(role, None):
            timer.cancel()

    def _give_up(self, role: Role) -> None:
        """No instruction followed the noise, or no answer came to a question."""
        self.coaches[role].pending = None
        self._resume(role)

    # Closing

    def _terms_text(self) -> str:
        package = describe_package(self.table.listing, self.table.terms.options)
        price = dollars(self.table.terms.price_minor)
        return f"{price} with {package}" if package else price

    async def _ask_for_approval(self) -> None:
        for role in self.simulated:
            if role in self.table.waiting_on():
                self.table.approve(role, self.table.terms_digest, "simulated")
        lead = ""
        if self.table.mediated:
            lead = "The agents got stuck, so here's a neutral suggestion. "
        elif self.table.evened:
            lead = "I've nudged the price so it's fair to both of you. "
        question = f"{lead}The deal is {self._terms_text()}. Do you accept?"
        # A yes to an earlier line, from someone who is still catching up, must not count as approval.
        await self._caught_up()
        now = asyncio.get_running_loop().time()
        self._asked_at = {role: now for role in ROLES}
        self.asking = True
        self.emit("proposed")
        await asyncio.gather(
            *(self.legs[r].tell(question) for r in self.table.waiting_on() if self._here(r))
        )
        clock = asyncio.get_running_loop().time
        deadline = clock() + self.timing.approval_seconds
        while self.table.status == "PROPOSED":
            if absent := [r for r in self.table.waiting_on() if not self._here(r)]:
                if not await self._wait_for_return(absent):
                    self._cancel("a caller did not return")
                    return
                # Someone who dropped may have missed the question, so ask again.
                self._asked_at.update(dict.fromkeys(absent, clock()))
                await asyncio.gather(
                    *(self.legs[r].tell(question) for r in absent if self._here(r))
                )
                deadline = clock() + self.timing.approval_seconds
                continue
            self._decided.clear()
            try:
                await asyncio.wait_for(self._decided.wait(), max(0.0, deadline - clock()))
            except TimeoutError:
                self._cancel("no answer to the final terms")
                return

    def _here(self, role: Role) -> bool:
        return role in self.legs and self.legs[role].open

    async def _wait_for_return(self, absent: list[Role]) -> bool:
        """Hold the final terms open for a dropped caller."""
        self.emit("waiting", role=absent[0])
        others = [leg for leg in self.open_legs if leg.role not in absent]
        await asyncio.gather(
            *(leg.tell("Hold on, we lost the other line. The offer stays open.") for leg in others)
        )
        deadline = asyncio.get_running_loop().time() + self.timing.rejoin_seconds
        while not all(self._here(r) for r in absent):
            self._joined.clear()
            left = deadline - asyncio.get_running_loop().time()
            try:
                await asyncio.wait_for(self._joined.wait(), max(0.0, left))
            except TimeoutError:
                return False
            if self.table.status != "PROPOSED":
                break
        return True

    async def _answer(self, role: Role, text: str) -> None:
        leg = self.legs[role]
        if role not in self.table.waiting_on():
            await leg.tell("You're all set. We're waiting for the other side.")
            return
        # Bind the yes to the terms that were on the table when the person spoke.
        terms_digest = self.table.terms_digest
        heard = await self.listener.hear(
            text, self.table.listing, role, "confirm", f"Do you accept {self._terms_text()}?"
        )
        yes = heard.answer == "yes" or (heard.accept and heard.answer != "no")
        no = heard.answer == "no" or heard.walk
        try:
            if yes:
                self.table.approve(role, terms_digest, "voice")
                self.emit("approved", role=role)
                if self.table.status == "PROPOSED":
                    await leg.tell("Got it. Waiting for the other side.")
            elif no:
                self.table.decline(role)
            else:
                await leg.tell(f"Is that a yes or a no to {self._terms_text()}?")
        except TableError:
            log.info("late answer from %s ignored", role)
        self._decided.set()

    async def _wrap_up(self) -> None:
        if self.table.status == "ACCEPTED":
            self.emit("accepted")
            note = await self.settle() if self.settle else ""
            await self._everyone(f"It's a deal at {self._terms_text()}. {note}".strip())
        elif self.table.status == "NO_DEAL":
            if self.settle:
                await self.settle()
            thanks = "" if self.keep_on_line else " Thanks for haggling."
            await self._everyone(f"No deal this time, and nobody was charged.{thanks}")
        elif self.table.status == "CANCELLED":
            if self.settle:
                await self.settle()
            await self._everyone("We've stopped here. Nothing was agreed and nobody was charged.")

    def _cancel(self, reason: str) -> None:
        try:
            self.table.cancel(reason)
        except TableError:
            log.info("deal %s was already settled", self.table.deal_id)
