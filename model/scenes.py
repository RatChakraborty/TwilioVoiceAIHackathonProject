"""Made-up things for sale and simulated haggles over them. None is one of the app's own samples."""

import random
from dataclasses import dataclass

from hagglebot.domain import Issue, Listing, Mandate, Move, Option, shared_options
from hagglebot.engine import MAX_TURNS, Agent
from hagglebot.samples import HANDOFF, PICKUP

ITEMS = """Oak dining table|700|Seats six. One faint water ring on top.|It comes apart for moving.
Electric guitar|420|Plays well. New strings.|The case has a broken latch.;It was bought new.
Window air conditioner|180|Cools one large room. Used two summers.|The filter was cleaned this week.
Kids' bunk bed|320|Solid pine, with a ladder.|Both mattresses are included.;The paint is chipped on one post.
Espresso machine|260|Descaled last month.|It has the original manual.;The drip tray is scratched.
Gaming monitor|210|Curved screen, no dead pixels.|It has the original box.
Standing desk|340|Electric, with two saved heights.|The top has a small dent.;The seller is moving offices.
Baby stroller|150|Folds flat. Clean fabric.|One wheel squeaks.
Lawn mower|230|Petrol. Starts first time.|The blade was sharpened in spring.
Leather armchair|290|Brown, soft and well worn in.|There is a scuff on the left arm.
Camping tent|120|Sleeps four. Used twice.|All the poles are there.
Record player|140|Belt drive with a new needle.|The lid has a hairline crack.
Upright piano|600|Tuned this year.|It is on the ground floor.;Two keys are slightly stiff.
Treadmill|380|Folds up. Quiet motor.|It was used about once a week.
Bookshelf|90|White, five shelves.|One shelf is slightly bowed.
Digital camera|450|Comes with one lens.|The battery is new.;The grip is worn.
Snowboard|200|Waxed and ready to go.|There are light scratches on the base.
Patio set|310|Table and four chairs. Weatherproof.|One cushion is faded.
Sewing machine|130|Serviced and working.|The foot pedal was replaced.
Tablet|240|Large screen, with a case.|The battery holds a full day.;There is a tiny chip in one corner.
Washing machine|280|Front loader. Very quiet.|It was installed three years ago.
Mountain bike|520|Front suspension. New tyres.|The gears were tuned last month.
Fish tank|110|With pump, light and stand.|It has never leaked.
Antique mirror|360|Carved wooden frame.|The glass has light age spots.
Drum kit|430|Five drums and two cymbals.|The seller lives in a flat now.
Office chair|160|Adjustable arms and headrest.|The seat was cleaned this week.
Kayak|480|One seat, paddle included.|It has scuffs along the bottom.
Vintage lamp|70|Brass, rewired last year.|The shade is original.
Power drill set|95|Two batteries and a charger.|One bit is missing.
Freezer|190|Chest style, runs cold.|It is in the garage.
Rug|170|Wool, two metres long.|It was professionally cleaned.
Wedding dress|390|Worn once and dry cleaned.|It was taken in at the waist.
Garden shed|550|Wooden, with a lock.|It has to be taken apart.;The roof felt is new.
Used laptop|350|Fast and light. Fresh install.|The hinge is a little loose.
Chest of drawers|135|Four deep drawers.|The bottom drawer sticks.
Skateboard|60|Maple deck, soft wheels.|The grip tape is new.
Barbecue|145|Gas, two burners.|The grill was replaced in May.
Electric scooter|330|Goes about fifteen miles on a charge.|The tyres are solid.;The bell is missing.
Painting|250|Local artist, framed.|It is signed on the back.
Winter coat|85|Long, dark blue, barely worn.|One button was replaced.""".splitlines()
EXTRAS = [
    ("Payment", "cash", "paid in cash", "bank transfer", "paid by bank transfer", ["transfer"]),
    ("Extras", "the spare parts", "the spare parts included", "just the item", "just the item", ["spares"]),
    ("Timing", "this week", "handover this week", "next month", "handover next month", []),
    ("Cleaning", "cleaned first", "a proper clean first", "as it is", "no cleaning", []),
]
REMARKS = """My client lives nearby|It's for my client's daughter|My client is a student|My client is furnishing a first apartment
My client can be flexible about the time|My client has wanted one for months|My client will take good care of it
My client can bring a friend to help carry it|My client would like it to go to a good home|My client really likes it
My client had to replace an old one|My client is happy to answer questions|My client can send photos""".replace("\n", "|").split("|")

# What people tell their agent to argue with. A figure is hidden from the model, so none has one.
POINTS = {
    "buyer": """My client can pay cash today|My client can pay in full right now|My client can pick it up tonight|My client has a truck
There is a mark on one side|One corner is worn|It will need a good clean|It is an older model|The shop sells new ones for a little more
My client would have to rent a van|It is missing the manual|My client has to replace a part|My client lives around the corner
There is a scratch near the handle|My client can take it as it is|Similar ones are listed for less""",
    "seller": """It has hardly been used|My client kept it in great shape|It was serviced this year|It still has the original box
My client took good care of it|New ones cost a lot more|It was checked last week|It comes from a clean, quiet home
My client can help load it|They don't make this one anymore|It was expensive when it was new|Everything on it works
My client bought it new|It is ready to go today|My client has all the paperwork|It has only had one owner""",
}
POINTS = {role: text.replace("\n", "|").split("|") for role, text in POINTS.items()}


@dataclass
class Haggle:
    listing: Listing
    styles: dict
    history: list[Move]


def listing(rng: random.Random) -> Listing:
    title, price, about, facts = rng.choice(ITEMS).split("|")
    issues = [i for i in (PICKUP, HANDOFF) if rng.random() < 0.6]
    if rng.random() < 0.35:
        label, a, first, b, second, words = rng.choice(EXTRAS)
        options = [Option(id="own1", label=a, phrase=first, keywords=[]), Option(id="own2", label=b, phrase=second, keywords=words)]
        issues.append(Issue(id="own", label=label, options=options))
    asking = max(2_000, int(int(price) * rng.uniform(0.6, 1.5)) // 5 * 500)
    return Listing(title=title, description=about, asking_minor=asking, issues=issues, facts=facts.split(";"))


def haggles(rng: random.Random, item: Listing | None = None, talkative: float = 0.15) -> Haggle:
    """One simulated haggle with enough variety in its moves to practise on."""
    item = item or listing(rng)
    asking = item.asking_minor

    def values() -> dict:
        return {i.id: {o.id: rng.randrange(0, asking // 9 + 1) for o in i.options} for i in item.issues}

    styles = {r: rng.choice(["friendly", "tough", "charming"]) for r in ("buyer", "seller")}
    mandates = {
        "buyer": Mandate(role="buyer", limit_minor=int(asking * rng.uniform(0.72, 1.05)), values=values(), style=styles["buyer"]),
        "seller": Mandate(role="seller", limit_minor=int(asking * rng.uniform(0.55, 0.88)), values=values(), style=styles["seller"]),
    }
    shared = shared_options(item, *mandates.values())
    seed = rng.randrange(10**6)
    agents = {r: Agent(item, m, seed + n) for n, (r, m) in enumerate(mandates.items())}
    history: list[Move] = []
    while len(history) < MAX_TURNS:
        role = "seller" if len(history) % 2 == 0 else "buyer"
        menu = agents[role].menu(history, shared)
        name = rng.choice(list(menu)) if rng.random() < 0.4 else "steady"
        move = menu[name]
        if history and move.action == "offer" and rng.random() < 0.05:
            move = Move(role=role, action="walk")
        if rng.random() < talkative:
            said = {m.remark for m in history}
            points = [p for p in [*REMARKS, *(POINTS[role] * 2 if talkative > 0.2 else [])] if p not in said]
            move = move.model_copy(update={"remark": rng.choice(points)})
        history.append(move)
        if move.action != "offer":
            break
    return Haggle(item, styles, history)
