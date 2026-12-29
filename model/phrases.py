"""Hand-written pieces of haggling talk, put together to fit a move. These compete in the debate."""

import random
import re

from hagglebot.domain import Listing, Move, describe_package

FLAW = re.compile(r"scratch|chip|crack|worn|scuff|squeak|bowed|dent|missing|stick|stiff|faded|ring|loose|broken|spots|taken", re.I)


def bank(text: str) -> list[str]:
    return [" ".join(p.split()) for p in text.split("|") if p.strip()]


# What to say first, by tone and by what just happened.
REACT = {
    ("friendly", "start"): "Hi there, thanks for joining.|Hello, good to talk to you.|Hi, happy to be doing this.|Good to meet you.|Hello there, let's see if we can work something out.|Hi, thanks for taking the time.",
    ("tough", "start"): "Let's not waste time.|Right, straight to it.|I'll keep this short.|Let's get to the point.|I'll be direct with you.|No small talk from me.",
    ("charming", "start"): "Well, hello there.|Oh good, somebody fun.|I've been looking forward to this.|Be still, my circuits.|Hello, and may I say, lovely voice.|Ah, a worthy opponent.",
    ("friendly", "first"): "Thanks, that gives us a place to start.|I get where you're coming from.|That's a fair opening.|Okay, thanks for being upfront.|I appreciate the offer.|Got it, and thank you.|That's helpful to know.",
    ("tough", "first"): "That's quite an opening.|You can't be serious.|That's not where this ends.|Ambitious. Not realistic.|I've heard better openings.|We're a long way apart.|Let's come back down to earth.",
    ("charming", "first"): "Oh, you came to play.|Bold. I respect it.|You almost had me there.|That was delightful, and also no.|I do admire your confidence.|You said that with such a straight face.|Now that's a dramatic entrance.",
    ("friendly", "moved"): "Thank you, that helps.|I can see you're trying, and so are we.|That's a good step.|We're getting closer.|I really appreciate you moving.|Nice, I think we can get there.|That's kind of you.|Okay, let's keep this going.",
    ("tough", "moved"): "Better, but not enough.|You'll have to do more than that.|That's a start, not a finish.|Keep going.|You moved an inch. I need more.|Still not there.|I noticed. I'm not impressed.|Warmer, but no.",
    ("charming", "moved"): "See, I knew you had a soft side.|Look at us, practically friends.|Oh, now we're dancing.|You're warming up to me, I can tell.|That was almost romantic.|Careful, I might start to like you.|I felt that one, thank you.|You're good at this, annoyingly good.",
    ("friendly", "held"): "I understand you like that number.|I hear you, you're comfortable there.|That's okay, I know it matters to you.|Fair enough, let me try to help.|I respect that.|No hard feelings, I'd probably do the same.",
    ("tough", "held"): "Repeating it doesn't make it better.|I heard you the first time.|You didn't move. I noticed.|So we're standing still now.|Same number, same answer.|Digging in won't help you.",
    ("charming", "held"): "Stubborn. I like it.|You're really committed to that number.|Ah, the old statue routine.|I could listen to you say that all day.|You two should get married, you and that number.|Not even a wiggle? Impressive.",
    ("friendly", "choice"): "Oh, I like that you gave us options.|Thanks for thinking about it both ways.|That's a creative idea.|I appreciate the choice.",
    ("tough", "choice"): "Two offers, and neither one lands.|Options don't change the math.|I only need one good offer.|Dressing it up won't help.",
    ("charming", "choice"): "Two options? You're spoiling me.|Ooh, a menu.|I do love a choice.|Now you're just showing off.",
}
# How to make the move. {o} is the amount with whatever comes with it.
OPEN = {
    "seller": "My client is asking {o}.|We're asking {o}.|My client would like {o} for it.|We're looking for {o}.|For this {i}, we're asking {o}.|It can be yours for {o}.|Let's start at {o}.",
    "buyer": "My client can offer {o}.|We'd start at {o}.|We can do {o}.|My client is thinking {o}.|How does {o} sound?|We'd be happy to pay {o}.|Our offer is {o}.",
}
OFFER = {
    "seller": "We could come down to {o}.|My client would take {o}.|How about {o}?|Let's say {o}.|I can do {o}.|We'd let it go for {o}.|Would {o} work for you?|Meet us at {o}.|What if we said {o}?",
    "buyer": "We could go up to {o}.|My client would pay {o}.|How about {o}?|Let's say {o}.|I can do {o}.|We'd be happy with {o}.|Would {o} work for you?|Meet us at {o}.|What if we said {o}?",
}
HOLD = "We're staying at {o}.|Our number is still {o}.|It's still {o} from us.|We're comfortable at {o}.|I'm keeping us at {o}.|Let's stick with {o}.|{o}, same as before.|My client is happy where we are, at {o}."
SWITCH = "We could do {o}, or {p} instead.|How about {o}? Or, if it suits you better, {p}.|Pick one. {o}, or {p}.|It's {o}, or we could make it {p}.|You choose. {o}, or {p}.|Either {o}, or {p}."
ACCEPT = {
    "friendly": "That works for us. {o}, and it's a deal.|You've got a deal at {o}.|Lovely, let's do {o}.|My client is happy with {o}. Thank you.|Yes, {o} it is. That was a pleasure.",
    "tough": "Fine. {o}. Done.|All right, {o}. Let's not drag it out.|I'll take {o}. We're finished here.|{o}. You've got your deal.|Okay, {o}. Shake on it.",
    "charming": "You win, and somehow so do we. {o} it is.|How could I say no to {o}? Deal.|{o}, and I'll miss our little chats.|Sold on you and on {o}. Deal.|Oh, go on then. {o}.",
}
LEAVE = {
    "friendly": "I don't think we'll get there today, but thank you for your time.|We're going to leave it here. Thanks, and good luck with it.|I'm sorry we couldn't make it work. Take care.",
    "tough": "This isn't going anywhere. We're out.|We're too far apart. We'll leave it there.|That's it from us. Good luck.",
    "charming": "It breaks my heart, but we have to go. Good luck to you.|We'll always have this phone call. Goodbye.|You were wonderful, the deal wasn't. Take care.",
}
SELLING = bank("{f}|And remember, {g}|Keep in mind, {g}|Don't forget, {g}")
POINTING = bank("You did say {g}|There's one thing, though, {g}|Let's be fair, {g}|And {g}")


def small(text: str) -> str:
    return text[:1].lower() + text[1:]


def compose(rng: random.Random, listing: Listing, move: Move, tone: str, history: list[Move]) -> str:
    mine = [m for m in history if m.role == move.role]
    theirs = [m for m in history if m.role != move.role and m.action == "offer"]
    before = history[-1].terms if history and mine else None

    def terms(mark: str, terms, against) -> str:
        package = describe_package(listing, terms.options, against.options if against else None)
        return f"{mark} with {package}" if package else mark

    parts = []
    if move.action == "offer":
        if not theirs:
            kind = "start"
        elif theirs[-1].alternative:
            kind = "choice"
        elif len(theirs) == 1:
            kind = "first"
        else:
            kind = "held" if theirs[-1].terms.price_minor == theirs[-2].terms.price_minor else "moved"
        if rng.random() < 0.9:
            parts.append(rng.choice(bank(REACT[tone, kind])))
    if move.remark:
        remark = move.remark.rstrip(".")
        ways = ["{r}.", "{r}.", "Just so you know, {s}.", "I should mention, {s}.", "By the way, {s}.",
                "And remember, {s}.", "Keep in mind, {s}."]
        parts.append(rng.choice(ways).format(r=remark, s=small(remark)))
    elif move.action == "offer" and rng.random() < 0.4:
        flaws = [f for f in listing.facts if FLAW.search(f)]
        points = flaws if move.role == "buyer" else [f for f in listing.facts if f not in flaws]
        if points:
            fact = rng.choice(points)
            parts.append(rng.choice(SELLING if move.role == "seller" else POINTING).format(f=fact, g=small(fact)))
    if move.action == "walk":
        way = rng.choice(bank(LEAVE[tone]))
    elif move.action == "accept":
        way = rng.choice(bank(ACCEPT[tone])).format(o=terms("PRICE", move.terms, None))
    elif move.alternative:
        way = rng.choice(bank(SWITCH)).format(
            o=terms("PRICE", move.terms, before), p=terms("OTHER", move.alternative, move.terms)
        )
    elif mine and mine[-1].terms == move.terms:
        way = rng.choice(bank(HOLD)).format(o=terms("PRICE", move.terms, before))
    else:
        ways = OFFER if mine else OPEN
        choices = bank(ways[move.role])
        if before and move.terms.options != before.options:
            # A different package can cost more or less, so don't claim to be moving.
            choices = [c for c in choices if "come down" not in c and "go up" not in c]
        way = rng.choice(choices).format(o=terms("PRICE", move.terms, before), i=small(listing.title))
    return " ".join([*parts, way])
