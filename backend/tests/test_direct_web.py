"""The page and the phone menu for points, secrets and people without an agent."""

import asyncio

import pytest
from test_app import QUICK, SELLER, auth, client, new_pair, settings, talk
from test_calls import Line, deals

from hagglebot.call import WHO_TALKS
from hagglebot.deals import Deals
from hagglebot.domain import Mandate

assert client and deals  # Fixtures shared with the other call tests.


def brief(client, token, **changes):
    return client.post("/api/me/mandate", json={**SELLER, **changes}, headers=auth(token))


def test_points_and_secrets_are_stored_for_one_side_only(client):
    pair = new_pair(client)
    sent = brief(client, pair["token"], say=["I paid $900 for it"], keep=["I'm moving on Sunday"])
    assert sent.json()["mandate"]["say"] == ["My client paid $900 for it"]
    assert "moving" in sent.json()["mandate"]["keep"][0]
    other = client.get("/api/me", headers=auth(pair["buyer_token"])).text
    assert "900" not in other and "moving" not in other


@pytest.mark.parametrize(
    "point, why",
    [
        ("I'd take 180 for it", "give away your limit"),
        ("someone else offered me 300", "other buyers"),
    ],
)
def test_a_point_the_agent_must_not_say_is_refused_with_a_reason(client, point, why):
    answer = brief(client, new_pair(client)["token"], say=[point])
    assert answer.status_code in (400, 409, 422) and why in answer.json()["detail"]


def test_too_many_points_are_refused(client):
    answer = brief(client, new_pair(client)["token"], say=[f"Point number {n}" for n in range(9)])
    assert answer.status_code == 422


def test_a_buyer_can_choose_to_do_the_talking(client):
    pair = new_pair(client)
    view = client.post("/api/me/talk", headers=auth(pair["buyer_token"])).json()
    assert view["direct"] == "buyer" and view["mandate"] is None and view["payment"] is None
    refused = client.post("/api/me/talk", headers=auth(pair["token"]))
    assert refused.status_code >= 400, "two people without agents don't need us"
    assert brief(client, pair["token"]).status_code == 200


def test_the_practice_challenge_ends_with_the_sellers_real_limit(client):
    deal = client.post("/api/practice", json={"direct": True, "email": "sam@example.com"}).json()
    with client.websocket_connect("/relay") as socket:
        socket.send_json({"type": "setup", "customParameters": {"ticket": deal["token"]}})
        said = [("My client", "I'll pay two fifty for Saturday"), ("Do you accept", "yes")]
        heard = talk(socket, said)
    assert "AI agent" in heard[0]
    view = client.get("/api/me", headers=auth(deal["token"])).json()
    assert view["status"] == "PAID" and view["payment"]["captured_minor"] == 25_000
    assert view["reveal"]["seller"] == 18_500 and "buyer" not in view["reveal"]


async def test_the_phone_asks_who_will_do_the_talking(deals):
    pair = new_deal(deals)
    line = Line(deals)
    await line.send(type="setup", customParameters={"ticket": pair.people["buyer"].token})
    await line.until(WHO_TALKS)
    await line.send(type="prompt", voicePrompt="I'll talk to them myself")
    await line.until("You're all set")
    assert pair.table.direct == "buyer" and "their agent" in line.said[-1]


async def test_the_phone_briefs_anyone_who_wants_an_agent(deals):
    pair = new_deal(deals)
    line = Line(deals)
    await line.send(type="setup", customParameters={"ticket": pair.people["buyer"].token})
    await line.until(WHO_TALKS)
    await line.send(type="prompt", voicePrompt="you do it")
    await line.until("the most you'd pay")
    assert pair.table.direct is None


async def test_saying_challenge_starts_a_haggle_with_the_agent(deals):
    line = Line(deals)
    await line.send(type="setup")
    await line.send(type="prompt", voicePrompt="challenge")
    await line.until("Just talk to me")
    assert line.call.deal.table.direct == "buyer"


async def test_a_restart_keeps_who_does_the_talking(tmp_path):
    config = settings(tmp_path, database_path=str(tmp_path / "d.db"))
    first = Deals(config, timing=QUICK)
    deal = new_deal(first)
    await first.seat_direct(deal, "buyer")
    await first.close()
    second = Deals(config, timing=QUICK)
    await second.restore()
    assert second.deals[deal.id].table.direct == "buyer"
    await second.close()


async def test_a_direct_buyer_can_pay_after_the_deal(deals):
    deal = new_deal(deals)
    await deals.seat_direct(deal, "buyer")
    await deals.seat(deal, Mandate(role="seller", **{**SELLER, "auto_close": True}))
    line = Line(deals)
    await line.send(type="setup", customParameters={"ticket": deal.people["buyer"].token})
    await line.until("My client")
    await line.send(type="prompt", voicePrompt="I'll pay two fifty for Saturday")
    await line.until("Do you accept")
    await asyncio.sleep(10 * QUICK.reaction_seconds)
    await line.send(type="prompt", voicePrompt="yes")
    await line.until()
    assert deal.table.status == "ACCEPTED" and deal.hold is None
    await deals.pay_now(deal, "test_card", "")
    assert deal.table.status == "PAID"


def new_deal(deals):
    from hagglebot.people import Person
    from hagglebot.samples import couch

    return deals.create(couch()[0], {"buyer": Person(), "seller": Person()})
