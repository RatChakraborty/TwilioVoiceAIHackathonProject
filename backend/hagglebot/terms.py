"""Ready-made terms that any listing can include."""

from .domain import Issue, Option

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
