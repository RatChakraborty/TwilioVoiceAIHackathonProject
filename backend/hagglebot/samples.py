"""Ready-made listings for the solo demo, with a simulated seller for each."""

from .domain import Issue, Listing, Mandate, Option

PICKUP = Issue(
    id="pickup",
    label="Pickup",
    ask={
        "buyer": "Could you get it tonight, or is Saturday better for you?",
        "seller": "Can they come tonight, or is Saturday better for you?",
    },
    options=[
        Option(id="saturday", label="Saturday", phrase="pickup on Saturday", keywords=["weekend"]),
        Option(
            id="tonight",
            label="tonight",
            phrase="pickup tonight",
            keywords=["today", "this evening", "right away", "right now"],
        ),
    ],
)
HANDOFF = Issue(
    id="handoff",
    label="Delivery",
    ask={
        "buyer": "Can you haul it yourself, or would you want it delivered?",
        "seller": "Could you deliver it, or do they need to haul it themselves?",
    },
    options=[
        Option(
            id="collect",
            label="buyer hauls it",
            phrase="no delivery",
            keywords=[
                "pick it up",
                "pick up",
                "come get",
                "collect",
                "haul",
                "myself",
                "my truck",
                "my van",
            ],
        ),
        Option(
            id="deliver",
            label="delivery",
            phrase="delivery included",
            keywords=["deliver", "delivery", "drop it off", "bring it"],
        ),
    ],
)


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
