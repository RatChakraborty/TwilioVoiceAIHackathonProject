import pytest

from hagglebot.domain import Issue, Listing, Mandate, Option


@pytest.fixture
def listing():
    return Listing(
        title="Grey three-seat couch",
        description="Two years old, no stains.",
        asking_minor=25_000,
        issues=[
            Issue(
                id="pickup",
                label="Pickup day",
                options=[
                    Option(id="saturday", label="Saturday", phrase="pickup on Saturday"),
                    Option(id="tonight", label="Tonight", phrase="pickup tonight"),
                ],
            ),
            Issue(
                id="handoff",
                label="Handoff",
                options=[
                    Option(id="collect", label="Buyer collects", phrase="you collecting it"),
                    Option(id="deliver", label="Seller delivers", phrase="delivery included"),
                ],
            ),
        ],
        facts=["It is two years old.", "It has no stains."],
    )


@pytest.fixture
def seller():
    return Mandate(
        role="seller",
        limit_minor=20_000,
        values={
            "pickup": {"saturday": 0, "tonight": 2_500},
            "handoff": {"collect": 3_000, "deliver": 0},
        },
    )


@pytest.fixture
def buyer():
    return Mandate(
        role="buyer",
        limit_minor=24_500,
        values={
            "pickup": {"saturday": 500, "tonight": 0},
            "handoff": {"collect": 0, "deliver": 1_000},
        },
    )
