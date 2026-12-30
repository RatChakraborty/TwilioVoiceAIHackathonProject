"""Ready-made listings for the solo demo, with a simulated seller for each."""

from .domain import Issue, Listing, Mandate, Option
from .services import Request, Service
from .terms import HANDOFF, PICKUP


def couch() -> tuple[Listing, Mandate]:
    listing = Listing(
        title="Grey three-seat couch",
        description="Two years old, from a smoke-free home, no stains.",
        asking_minor=25_000,
        issues=[PICKUP, HANDOFF],
        facts=[
            "It is two years old.",
            "It has no stains.",
            "The seller is moving out on Sunday.",
        ],
    )
    seller = Mandate(
        role="seller",
        name="Simulated seller",
        limit_minor=18_500,
        values={
            "pickup": {"saturday": 0, "tonight": 2_500},
            "handoff": {"collect": 3_000, "deliver": 0},
        },
        style="charming",
        auto_close=True,
    )
    return listing, seller


def bike() -> tuple[Listing, Mandate]:
    listing = Listing(
        title="Steel road bike",
        description="Serviced last month. Small scratch on the frame.",
        asking_minor=48_000,
        issues=[
            PICKUP,
            Issue(
                id="extras",
                label="Extras",
                ask={
                    "buyer": "Do you want the lock and lights too, or just the bike?",
                    "seller": "Would you throw in the lock and lights, or sell just the bike?",
                },
                options=[
                    Option(
                        id="bike_only",
                        label="just the bike",
                        phrase="just the bike",
                        keywords=["just the bike"],
                    ),
                    Option(
                        id="with_kit",
                        label="the lock and lights",
                        phrase="the lock and lights included",
                        keywords=["lock", "lights", "extras", "accessories"],
                    ),
                ],
            ),
        ],
        facts=["It was serviced last month.", "There is a small scratch on the frame."],
    )
    seller = Mandate(
        role="seller",
        name="Simulated seller",
        limit_minor=37_500,
        values={
            "pickup": {"saturday": 0, "tonight": 0},
            "extras": {"bike_only": 1_500, "with_kit": 0},
        },
        style="tough",
        auto_close=True,
    )
    return listing, seller


SAMPLES = {"couch": couch, "bike": bike}


def _provider(name: str, title: str, about: str, price: int, floor: int, **more) -> tuple:
    more = {"when": {"weekday": 0, "weekend": 0}, "where": {"visit": 0}, **more}
    service = Service(title=title, about=about, price_minor=price, floor_minor=floor, **more)
    return name, service


# Simulated, and labelled as such everywhere they show up.
PROVIDERS = [
    _provider(
        "Brightside Cleaning",
        "Deep home cleaning",
        "Kitchen, bathrooms, floors and inside the oven. Supplies included.",
        16_000,
        14_800,
        when={"weekday": 0, "weekend": 1_500},
        style="tough",
        say=["Every clean comes with supplies included"],
    ),
    _provider(
        "Fresh Start Cleaners",
        "Apartment cleaning",
        "Regular and deep cleans. Supplies included. Two people, so it goes quickly.",
        14_000,
        10_500,
        when={"weekday": 0, "evening": 500, "weekend": 1_000},
        style="charming",
        say=["Two people come, so it's done quickly"],
    ),
    _provider(
        "Tidy Corner",
        "House cleaning by the hour",
        "Dusting, floors, kitchen and bathrooms. You choose the order.",
        3_800,
        3_000,
        unit="hour",
    ),
    _provider(
        "Riverside Plumbing",
        "Plumbing repairs",
        "Leaks, drains, toilets and faucets. Parts are extra.",
        18_000,
        13_500,
        when={"weekday": 0, "evening": 2_500, "weekend": 3_000},
        say=["Most repairs are done in one visit"],
    ),
    _provider(
        "Quick Drain",
        "Drain and sink plumber",
        "Clogged and leaking sinks, same week.",
        13_000,
        11_000,
        when={"weekday": 0, "evening": 1_000},
        style="tough",
    ),
    _provider(
        "Handy Hands",
        "Handyman for small jobs",
        "Furniture assembly, shelves, mounting a TV and door repairs.",
        5_500,
        4_200,
        unit="hour",
        when={"weekday": 0, "evening": 300, "weekend": 500},
    ),
    _provider(
        "Two Trucks Moving",
        "Local moving with a truck",
        "Two movers and a truck, boxes and blankets included.",
        32_000,
        25_000,
        when={"weekday": 0, "weekend": 4_000},
        style="charming",
        say=["The truck and blankets are included"],
    ),
    _provider(
        "Green Thumb Yard Care",
        "Lawn mowing and yard work",
        "Mowing, hedges, leaves and weeds. Own tools.",
        7_000,
        5_000,
        when={"weekday": 0, "weekend": 500},
    ),
    _provider(
        "Number Sense",
        "Math tutoring",
        "Algebra to calculus, for school and college. Homework and exam prep.",
        4_500,
        3_400,
        unit="hour",
        when={"weekday": 0, "evening": 200, "weekend": 0},
        where={"remote": 0, "visit": 800},
        style="friendly",
        say=["Every session comes with practice problems"],
    ),
    _provider(
        "Clear Frame Photo",
        "Event and portrait photography",
        "Edited photos within a week. Portraits, parties and small weddings.",
        35_000,
        27_000,
        when={"evening": 0, "weekend": 0, "weekday": 0},
        where={"visit": 2_000, "shop": 0},
    ),
    _provider(
        "Happy Tails",
        "Dog walking and pet sitting",
        "Thirty-minute walks, with a photo after each one.",
        2_500,
        1_900,
        when={"weekday": 0, "evening": 200, "weekend": 400},
    ),
    _provider(
        "Screen Fixers",
        "Phone and laptop repair",
        "Screens, batteries and slow computers. 90-day guarantee.",
        12_000,
        9_000,
        where={"shop": 0, "visit": 1_500},
        say=["Every repair comes with a guarantee"],
    ),
]

CUSTOMERS = [
    (
        "Simulated customer",
        Request(
            need="Deep clean of a one bedroom apartment",
            budget_minor=15_000,
            when=["weekday", "weekend"],
            open=True,
            hands_off=True,
            must=["Supplies included"],
        ),
    ),
    (
        "Simulated customer",
        Request(
            need="Algebra tutor for a high school student",
            budget_minor=9_000,
            hours=2,
            when=["evening"],
            open=True,
            hands_off=True,
        ),
    ),
    (
        "Simulated customer",
        Request(need="Fix a leaking kitchen sink", budget_minor=17_000, open=True, hands_off=True),
    ),
    (
        "Simulated customer",
        Request(
            need="Put together a bed and two shelves",
            trade="handyman",
            budget_minor=16_000,
            hours=3,
            when=["weekend", "evening"],
            open=True,
            hands_off=True,
        ),
    ),
]
