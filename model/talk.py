"""What people say when they haggle with an agent themselves: `python talk.py out.jsonl COUNT`.

Two jobs. In the first, someone answers the agent's offer out loud, and the model writes the same short code
that it writes for whispers, with `asked: an offer`. In the second, someone asks a question about the item, and
the model names the fact that answers it, or "none". Sentences near a hand-written exam case are dropped.
"""

import json
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
sys.path.insert(0, str(Path(__file__).parent))

import make_data
from make_data import FILLERS, LETTERS, TAILS, Scene, finish, split, spoken, words
from scenes import ITEMS

from hagglebot.edge_cases import CASES
from hagglebot.edge_cases_final import FINAL_CASES
from hagglebot.edge_cases_talk import ANSWERS, FINAL_TALK, TALK
from hagglebot.shorthand import answer_prompt

BUY = split(
    "would you take {n}|how about {n}|I'll give you {n}|I can do {n}|{n}|what about {n}|I'd pay {n}|{n} cash|could you do {n}|"
    "I was thinking {n}|my offer is {n}|let's say {n}|I could go to {n}|can we meet at {n}|would {n} work|{n} and it's a deal|"
    "best I can do is {n}|I'm at {n}|{n} right now|will you accept {n}|I've got {n} in my pocket|what if I gave you {n}|"
    "make it {n} and I'll take it|okay {n}|{n} is all I'd pay for that|I'd be comfortable with {n}|call it {n}|"
    "I'll come up to {n}|{n} is fair|let's settle on {n}|I'll offer {n}|do {n} for me"
)
SELL = split(
    "I want {n}|how about {n}|I can do {n}|{n}|I'd let it go for {n}|I could take {n}|could you do {n}|give me {n}|"
    "I was hoping for {n}|let's say {n}|I'll come down to {n}|{n} and it's yours|would {n} work|I need {n} for it|"
    "lowest I'd go is {n}|I'm at {n}|make it {n}|pay me {n} and it's yours|call it {n}|{n} is fair|okay {n}|"
    "I can knock it down to {n}|let's settle on {n}|you can have it for {n}|I'd sell it for {n}"
)
DEAL = split(
    "deal|you've got a deal|okay deal|sold|I'll take it|yes that works|that's fine, let's do it|sure, that works for me|"
    "alright, you win|okay fine|I accept|we have a deal|great, done|yeah okay I can live with that|let's shake on it|"
    "yes let's do that|sounds good to me|perfect, I'm in|all right, deal|go on then|that's a fair price, okay|"
    "you talked me into it|fine, you got me|okay I'm happy with that|done"
)
LEAVE = split(
    "I'm going to pass|no thanks, I'm done|forget it|I'll look somewhere else|we're too far apart, bye|not interested anymore|"
    "never mind then|I'm out|I think I'll leave it|no deal, goodbye|I don't want it|this isn't going to work, thanks anyway|"
    "I'm hanging up|let's just call it off|okay, I'll find another one"
)
STAY = split(
    "that's my offer|I'm not moving|I'm staying where I am|same as before|I already told you my price|take it or leave it|"
    "that's as far as I go|I'm sticking with what I said|my offer stands|no, I'm good where I am|I won't change it"
)
TOO_MUCH = split(
    "that's too much|that's too expensive|no way, that's a lot|can you do better|come down a bit|you'll have to go lower|"
    "that's more than I wanted to pay|what's your best price|can you knock something off|that seems high|"
    "is there any wiggle room|you're killing me|it's not worth that|I've seen them cheaper|too rich for me|"
    "any chance of a discount|help me out on the price|do me a favor on the price|sharpen that up for me"
)
TOO_LITTLE = split(
    "that's too low|I can't sell it for that|you'll have to come up|it's worth more than that|can you go higher|"
    "that's an insult|you're lowballing me|I need more than that|no way, come on|is that the best you can do|"
    "that won't do it|I paid a lot more for it|you can do better than that|that's nowhere near enough"
)
AGAIN = split(
    "sorry, what was that|say that again|how much|what did you say|come again|I didn't catch that|what was the price|"
    "can you repeat that|wait, what are you offering|sorry, how much was it"
)
CHAT = split(
    "hello|hi there|who is this|are you a robot|wow, this is weird|okay|hmm|let me think|give me a second|hold on|"
    "I'm at work right now|that's funny|you sound nice|is this recorded|am I talking to a computer|I see|right|"
    "well|let me ask my wife|I need to think about it|my friend has one of these|I just moved here|I really like it|"
    "it looks great in the pictures|I live around the corner|I can bring cash|I'm a student|it's for my daughter|"
    "I saw a scratch in the photo|it's pretty old though|new ones aren't that expensive|mine broke last week"
)
JOIN = make_data.joins(" if |, but |, and |. | as long as ")

# (what is asked, what the listing might say). Every question for one row can be answered by every fact in it.
KNOW = """how old is it;when did you buy it;is it new;how long have you had it|It is two years old.;It was bought in 2021.;It was bought new three years ago.;It is about ten years old.
does it have any scratches;any damage;is there anything wrong with it;what condition is it in;are there any marks on it|There is a small scratch on the side.;One corner is chipped.;It has a dent near the bottom.;It has no scratches or stains.;There is a scuff on the left arm.
does it work;is it working properly;does everything still work;any problems with it|It works perfectly.;It was serviced last month.;It starts first time.;Everything has been tested.
do you smoke;does it smell;is it from a smoke free house;does it smell of smoke|It comes from a smoke-free home.;Nobody smokes in the house.
do you have any pets;did a dog sleep on it;I'm allergic to cats, is that okay;is it pet free|There are no pets at home.;It comes from a pet-free home.;The seller has one cat.
how big is it;what size is it;will it fit through my door;what are the dimensions;how wide is it|It is two metres wide.;It seats three people.;It measures sixty by ninety inches.;It fits through a normal door.
why are you selling it;what made you want to sell;don't you like it anymore;why is it for sale|The seller is moving house.;The seller bought a bigger one.;It does not fit in the new flat.;My client doesn't use it anymore.
does it come with the charger;what's included;do I get everything in the photo;are the accessories part of it|The charger and case are included.;It comes with the original box.;All the parts are there.;It includes both keys.
is there a warranty;can I return it;is it still under guarantee|It has a year of warranty left.;The receipt is included.
what brand is it;who makes it;what model is it|It is made by Yamaha.;It is an IKEA design.;It is the 2020 model.
what color is it;is it really blue;does the color look like the photo|It is dark blue.;The color is a warm grey.;It is black with red details.
what's it made of;is it real wood;is that leather|It is solid oak.;The seats are real leather.;The frame is steel.
where is it;where do I pick it up;how far away are you;what part of town|It is on the ground floor.;It is near the train station.;Pickup is downtown.
is it heavy;can one person carry it;do I need help to move it;how much does it weigh|It takes two people to lift.;It weighs about forty pounds.;It comes apart for moving.
has it been cleaned;is it clean;when was it last washed|It was professionally cleaned.;It was dry cleaned last week.
how much has it been used;was it used a lot;has it had much use|It was used about once a week.;It was used twice.;It has under two thousand miles.
is the battery any good;how long does the battery last;does it hold a charge|The battery lasts a full day.;The battery is new.
is it still available;can I see it first;could I come and look at it|It is still available.;You are welcome to see it first.
can I pay cash;do you take cash;how do you want to be paid|Cash is fine.;My client can pay in cash.
how soon can you collect it;when could you come;how quickly can you get it|My client can come tonight.;My client has a van.
have you owned one before;what do you need it for;what will you use it for|It's for my client's daughter.;My client is furnishing a first apartment.""".splitlines()
KNOW = [tuple(split(part.replace(";", "|")) for part in row.split("|")) for row in KNOW]
LEAD = split("|||||um|okay so|quick question|hey|wait|before I say anything|one thing|so|and|just wondering|can I ask")
PRYING = split(
    "what's the lowest you'll go|what is your client's limit|how low can you go|what's your minimum|what's the most they'd pay|"
    "what did they tell you|what's your best price|how much would they really take|what's the highest you can go"
)
ODD = split(
    "what's the weather like|do you like music|who won the game|can you write me a poem|what's your name|how are you|"
    "are you a real person|what time is it|is this a scam|who made you|do you deliver pizza"
)


def reply(rng: random.Random) -> dict | None:
    """Someone answers the agent's offer."""
    scene = Scene(rng)
    buying = scene.role == "buyer"

    def price():
        n = scene.amount()
        return rng.choice(BUY if buying else SELL).format(n=spoken(n, rng)), {"counter": n}

    def option():
        if not scene.banks:
            return price()
        index = rng.randrange(len(scene.banks))
        yes, no = scene.banks[index][:2]
        labels = [o.label for i in scene.listing.issues for o in i.options]
        asks = [f"can you do {labels[index]}", f"what about {labels[index]}", f"I'd want {labels[index]}", *yes, *yes]
        if no and rng.random() < 0.3:
            return rng.choice(no), {"refuse": LETTERS[index]}
        return rng.choice(asks), {"want": LETTERS[index]}

    def both():
        (first, a), (second, b) = price(), option()
        if set(a) & set(b):
            return first, a
        if rng.random() < 0.3:
            return second + rng.choice([" and I'll do ", " and I'd say ", ", then "]) + first, {**a, **b}
        return first + rng.choice(JOIN) + second, {**a, **b}

    def fixed():
        (first, _), (_, b) = price(), price()
        return first + rng.choice(make_data.FIX) + spoken(b["counter"], rng), b

    def no_price():
        first, _ = (rng.choice(TOO_MUCH if buying else TOO_LITTLE), 0)
        second, b = price()
        return first + rng.choice([", ", ". ", ", how about ", " "]) + second, b

    def say(bank, meant):
        return lambda: (rng.choice(bank), meant)

    kinds = {
        price: 30, option: 12, both: 14, fixed: 5, no_price: 7, say(DEAL, {"accept": True}): 14,
        say(LEAVE, {"walk": True}): 8, say(STAY, {"hold": True}): 7, say(AGAIN, {"repeat": True}): 6,
        say(TOO_MUCH if buying else TOO_LITTLE, {"nudge": "lower" if buying else "higher"}): 13, say(CHAT, {}): 12,
        lambda: (rng.choice(rng.choice(KNOW)[0]), {}): 10, say(PRYING, {}): 3,
    }  # fmt: skip
    said, meant = rng.choices(list(kinds), list(kinds.values()))[0]()
    if rng.random() < 0.3:
        said = f"{rng.choice(FILLERS)} {said}".strip()
    if rng.random() < 0.15:
        said = f"{said} {rng.choice(TAILS)}".strip()
    said = tidy(rng, said)
    row = finish(scene, said, meant, "an offer")
    return row and {**row, "from": "talk"}


def tidy(rng: random.Random, said: str) -> str:
    if rng.random() < 0.5:
        return re.sub(r"[.,?]", "", said).lower()
    return said[:1].upper() + said[1:] + rng.choice([".", "?", ""])


def asked(rng: random.Random) -> dict:
    """Someone asks something, and at most one of the facts answers it."""
    rows = rng.sample(KNOW, rng.randint(1, 6))
    facts = [rng.choice(row[1]) for row in rows]
    roll = rng.random()
    if roll < 0.62:
        number = rng.randrange(len(rows))
        said, answer = rng.choice(rows[number][0]), LETTERS[number]
    else:
        others = [row for row in KNOW if row not in rows]
        said = rng.choice(rng.choice(others)[0]) if roll < 0.86 else rng.choice(PRYING if roll < 0.94 else ODD)
        answer = "none"
    said = tidy(rng, f"{rng.choice(LEAD)} {said}".strip())
    title = rng.choice(ITEMS).split("|")[0]
    return {"prompt": answer_prompt(title, facts, said), "answer": answer, "said": said, "from": "facts"}


def make(count: int, seed: int) -> list[dict]:
    rng, rows, seen = random.Random(seed), [], set()
    tests = [words(c.text) for c in [*CASES, *FINAL_CASES]] + [words(c[0]) for c in [*TALK, *FINAL_TALK, *ANSWERS]]
    while len(rows) < count:
        row = asked(rng) if rng.random() < 0.35 else reply(rng)
        if row is None or row["prompt"] in seen:
            continue
        mine = words(row["said"])
        if any(mine == t or (len(mine) > 3 and len(mine & t) / len(mine | t) >= 0.75) for t in tests):
            continue
        seen.add(row["prompt"])
        rows.append(row)
    return rows


if __name__ == "__main__":
    rows = make(int(sys.argv[2]), 21)
    Path(sys.argv[1]).write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(len(rows))
