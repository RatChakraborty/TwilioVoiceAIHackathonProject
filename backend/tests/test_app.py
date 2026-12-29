import asyncio
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from twilio.request_validator import RequestValidator

from hagglebot.config import Settings
from hagglebot.deals import Deals
from hagglebot.domain import Mandate
from hagglebot.leg import Timing
from hagglebot.main import create_app
from hagglebot.phone import CallError, Phone
from hagglebot.store import Store

QUICK = Timing(
    chars_per_second=50_000,
    lead_seconds=0.001,
    grace_seconds=0.02,
    gap_seconds=0.001,
    reaction_seconds=0.0005,
    noise_seconds=0.2,
    answer_seconds=1,
    approval_seconds=3,
    rejoin_seconds=0.2,
)
SID, AUTH = "AC" + "0" * 32, "token"


def settings(tmp_path, **changes):
    values = {
        "public_url": "https://haggle.test",
        "database_path": ":memory:",
        "outbox_path": str(tmp_path),
        "llm_base_url": "",
        "stripe_secret_key": "",
        "sendgrid_api_key": "",
        "twilio_account_sid": SID,
        "twilio_auth_token": AUTH,
        "twilio_number": "+14155550100",
    }
    return Settings(**{**values, **changes})


@pytest.fixture
def client(tmp_path):
    config = settings(tmp_path)
    with TestClient(create_app(config, Deals(config, timing=QUICK))) as test_client:
        yield test_client


def auth(token):
    return {"Authorization": f"Bearer {token}"}


BUYER = {
    "limit_minor": 23_000,
    "values": {"pickup": {"saturday": 0, "tonight": 0}, "handoff": {"collect": 0}},
}
SELLER = {
    "limit_minor": 18_000,
    "values": {"pickup": {"saturday": 0, "tonight": 2_000}, "handoff": {"collect": 0}},
}


def new_pair(client):
    body = {"title": "Oak desk", "asking_minor": 25_000, "email": "seller@example.com"}
    return client.post("/api/deals", json=body).json()


def wait_for(client, token, *statuses):
    for _ in range(300):
        view = client.get("/api/me", headers=auth(token)).json()
        if view["status"] in statuses:
            return view
        client.portal.call(asyncio.sleep, 0.02)
    raise AssertionError(view["status"])


def talk(socket, answers):
    """Play a caller. `answers` maps a phrase in a line to what the caller says next."""
    heard = []
    answers = list(answers)
    while True:
        message = socket.receive_json()
        if message["type"] == "end":
            return heard
        heard.append(message["token"])
        if answers and answers[0][0] in message["token"]:
            # The room ignores a yes that comes sooner than a person could react.
            time.sleep(10 * QUICK.reaction_seconds)
            socket.send_json({"type": "prompt", "voicePrompt": answers.pop(0)[1], "last": True})


def test_practice_call_from_link_to_receipt(client):
    deal = client.post("/api/practice", json={"email": "sam@example.com"}).json()
    with client.websocket_connect("/relay") as socket:
        socket.send_json({"type": "setup", "customParameters": {"ticket": deal["token"]}})
        heard = talk(
            socket,
            [
                ("the most you'd pay", "two thirty, and I can pay cash tonight"),
                ("I'll bring up that you can pay cash tonight", "yes"),
                ("Do you accept", "yes"),
            ],
        )
    assert any("test mode" in line for line in heard)
    view = client.get("/api/me", headers=auth(deal["token"])).json()
    assert view["status"] == "PAID" and view["mail"] == "saved"
    assert view["payment"]["captured_minor"] == view["terms"]["price_minor"] <= 23_000
    assert view["reveal"]["seller"] == 18_500
    record = client.get("/api/me/record", headers=auth(deal["token"])).json()
    assert record["amount_minor"] == view["terms"]["price_minor"]


def test_hands_off_pair_closes_without_a_call(client, tmp_path):
    pair = new_pair(client)
    seller = client.post(
        "/api/me/mandate", json={**SELLER, "auto_close": True}, headers=auth(pair["token"])
    )
    assert seller.json()["status"] == "DRAFT"
    client.post(
        "/api/me/contact", json={"email": "b@example.com"}, headers=auth(pair["buyer_token"])
    )
    client.post(
        "/api/me/mandate",
        json={**BUYER, "auto_close": True, "payment": "test_card"},
        headers=auth(pair["buyer_token"]),
    )
    view = wait_for(client, pair["buyer_token"], "PAID", "NO_DEAL", "CANCELLED")
    assert view["status"] == "PAID"
    assert len(list(tmp_path.iterdir())) == 2, "one email each"


def test_nobody_sees_the_other_sides_secrets(client):
    pair = new_pair(client)
    limits = {"token": 18_123, "buyer_token": 23_456}
    for key, body in (("token", SELLER), ("buyer_token", BUYER)):
        client.post(
            "/api/me/mandate",
            json={
                **body,
                "limit_minor": limits[key],
                "auto_close": True,
                "payment": "test_card" if key == "buyer_token" else "none",
            },
            headers=auth(pair[key]),
        )
    wait_for(client, pair["token"], "PAID", "NO_DEAL")
    seller = client.get("/api/me", headers=auth(pair["token"])).text
    buyer = client.get("/api/me", headers=auth(pair["buyer_token"])).text
    public = client.get(f"/api/deals/{pair['deal_id']}").text
    assert "23456" not in seller and "18123" not in buyer
    for secret in ("23456", "18123", pair["token"], pair["buyer_token"], "seller@example.com"):
        assert secret not in public
    assert pair["token"] not in buyer and pair["buyer_token"] not in seller


def test_bad_requests_are_refused(client):
    assert client.get("/api/me", headers=auth("nope")).status_code == 401
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/deals/nope").status_code == 404
    assert client.post("/api/practice", json={"email": "nope"}).status_code == 422
    assert client.post("/api/practice", content=b"x" * 30_000).status_code == 413
    pair = new_pair(client)
    too_high = {**SELLER, "limit_minor": 26_000}
    response = client.post("/api/me/mandate", json=too_high, headers=auth(pair["token"]))
    assert response.status_code == 409
    unknown = {**SELLER, "values": {"pickup": {"never": 0}, "handoff": {"collect": 0}}}
    response = client.post("/api/me/mandate", json=unknown, headers=auth(pair["token"]))
    assert response.status_code == 409


def sign(path, form):
    return RequestValidator(AUTH).compute_signature(f"https://haggle.test{path}", form)


def test_twilio_webhook_needs_a_signature(client):
    form = {"CallSid": "CA1", "From": "+14155550123"}
    assert client.post("/voice/incoming", data=form).status_code == 403
    signed = {"X-Twilio-Signature": sign("/voice/incoming", form)}
    response = client.post("/voice/incoming", data=form, headers=signed)
    assert response.status_code == 200
    assert 'url="wss://haggle.test/relay"' in response.text
    assert 'voice="Joanna-Neural"' in response.text and 'voice="Brian-Neural"' in response.text
    # Without this, digits pressed during the greeting are dropped.
    assert 'reportInputDuringAgentSpeech="any"' in response.text


def test_inbound_call_finds_a_deal_by_keypad_code(client):
    pair = new_pair(client)
    code = client.get("/api/me", headers=auth(pair["buyer_token"])).json()["me"]["code"]
    url = RequestValidator(AUTH).compute_signature("wss://haggle.test/relay", {})
    signed = {"X-Twilio-Signature": url}
    with client.websocket_connect("/relay", headers=signed) as socket:
        socket.send_json({"type": "setup", "callSid": "CA1"})
        assert "Key in your code" in socket.receive_json()["token"]
        for digit in code:
            socket.send_json({"type": "dtmf", "digit": digit})
        assert "talk to the other side's agent" in socket.receive_json()["token"]
        socket.send_json({"type": "prompt", "voicePrompt": "you haggle for me", "last": True})
        assert "the most you'd pay" in socket.receive_json()["token"]


def test_inbound_practice_needs_no_code(client):
    signature = RequestValidator(AUTH).compute_signature("wss://haggle.test/relay", {})
    with client.websocket_connect("/relay", headers={"X-Twilio-Signature": signature}) as socket:
        socket.send_json({"type": "setup"})
        heard = talk(
            socket,
            [
                ("Key in your code", "practice please"),
                ("the most you'd pay", "240"),
                ("Right?", "yes"),
                ("Do you accept", "no"),
            ],
        )
    assert "nobody was charged" in heard[-1]


def test_unsigned_socket_without_a_link_gets_nowhere(client):
    with client.websocket_connect("/relay") as socket:
        socket.send_json({"type": "setup"})
        assert "couldn't find" in socket.receive_json()["token"]


def test_browser_phone_can_be_turned_off(tmp_path):
    config = settings(tmp_path, browser_phone=False)
    with (
        TestClient(create_app(config, Deals(config, timing=QUICK))) as locked,
        pytest.raises(WebSocketDisconnect),
        locked.websocket_connect("/relay") as socket,
    ):
        socket.receive_json()


def test_watchers_get_live_updates(client):
    pair = new_pair(client)
    with client.websocket_connect("/watch") as socket:
        socket.send_json({"deal_id": pair["deal_id"]})
        assert socket.receive_json()["seated"]["seller"] is False
        client.post("/api/me/mandate", json=SELLER, headers=auth(pair["token"]))
        view = socket.receive_json()
        assert view["seated"]["seller"] is True and view["mandate"] is None


async def test_restart_cancels_a_cut_off_haggle_and_releases_the_hold(tmp_path):
    config = settings(tmp_path)
    path = str(tmp_path / "deals.db")
    first = Deals(config, store=Store(path), timing=QUICK)
    deal = first.create_practice()
    mandate = Mandate(role="buyer", **BUYER)
    await first.seat(deal, mandate)
    deal.table.start()
    deal.table.commit(deal.table.plan())
    first.save(deal)
    second = Deals(config, store=Store(path), timing=QUICK)
    await second.restore()
    again = second.deals[deal.id]
    assert again.table.status == "CANCELLED" and again.hold.status == "RELEASED"


async def test_outbound_calls_are_opt_in_and_limited(tmp_path):
    placed = []

    def handler(request):
        placed.append(request.content.decode())
        return httpx.Response(201, json={})

    for enabled in (False, True):
        config = settings(tmp_path, outbound_calls=enabled)
        deals = Deals(config, timing=QUICK)
        phone = Phone(config, deals, httpx.MockTransport(handler))
        deal = deals.create_practice()
        deal.people["buyer"].phone = "+14155550123"
        if not enabled:
            with pytest.raises(CallError):
                await phone.ring(deal, "buyer")
            continue
        for _ in range(3):
            await phone.ring(deal, "buyer")
        with pytest.raises(CallError):
            await phone.ring(deal, "buyer")
        other = deals.create_practice()
        other.people["buyer"].phone = "+4479460000000"
        with pytest.raises(CallError):
            await phone.ring(other, "buyer")
    assert len(placed) == 3


async def test_a_double_click_places_one_hold(tmp_path):
    config = settings(tmp_path)
    deals = Deals(config, timing=QUICK)
    placed = []
    place = deals.payments.demo_hold

    async def slow(deal_id, amount):
        placed.append(amount)
        await asyncio.sleep(0.01)
        return await place(deal_id, amount)

    deals.payments.demo_hold = slow
    deal = deals.create_practice()
    mandate = Mandate(role="buyer", **BUYER)
    await asyncio.gather(deals.seat(deal, mandate), deals.seat(deal, mandate))
    assert placed == [23_000]


def paid_pair(client, payment="test_card"):
    pair = new_pair(client)
    for key, body in (("token", SELLER), ("buyer_token", {**BUYER, "payment": payment})):
        body = {**body, "auto_close": True}
        client.post("/api/me/mandate", json=body, headers=auth(pair[key]))
    # The status changes a moment before the handoff opens.
    wait_for(client, pair["buyer_token"], "ACCEPTED" if payment == "none" else "PAID")
    for _ in range(100):
        view = client.get("/api/me", headers=auth(pair["buyer_token"])).json()
        if view["handoff"]:
            return pair, view
        client.portal.call(asyncio.sleep, 0.02)
    raise AssertionError("the deal never settled")


def post(client, token, path, body=None):
    return client.post(f"/api/me/{path}", json=body or {}, headers=auth(token))


def test_handoff_code_releases_the_money_to_the_seller(client):
    pair, buyer = paid_pair(client)
    seller, code = pair["token"], buyer["handoff"]["code"]
    assert post(client, seller, "payout-account").json() == {"url": None}
    wrong = "0000" if code != "0000" else "1111"
    assert post(client, seller, "handoff-code", {"code": wrong}).status_code == 409
    done = post(client, seller, "handoff-code", {"code": code}).json()["handoff"]
    assert done["state"] == "COMPLETE" and done["payout_minor"] == buyer["terms"]["price_minor"]
    assert post(client, seller, "refund").status_code == 409, "no refund after the payout"


def test_seller_who_connects_late_is_still_paid_once(client):
    pair, buyer = paid_pair(client)
    post(client, pair["buyer_token"], "received")
    before = client.get("/api/me", headers=auth(pair["token"])).json()["handoff"]
    assert before["state"] == "COMPLETE" and not before["payout_id"]
    for _ in range(2):
        post(client, pair["token"], "payout-account")
    after = client.get("/api/me", headers=auth(pair["token"])).json()
    assert after["handoff"]["payout_minor"] == buyer["terms"]["price_minor"]
    assert sum(e["action"] == "paid_out" for e in after["events"]) == 1


def test_a_reported_problem_freezes_the_money_until_a_refund(client):
    pair, buyer = paid_pair(client)
    seller, code = pair["token"], buyer["handoff"]["code"]
    assert post(client, pair["buyer_token"], "problem", {"note": "Wobbly legs"}).status_code == 200
    assert post(client, seller, "handoff-code", {"code": code}).status_code == 409
    view = post(client, seller, "refund").json()
    assert view["handoff"]["state"] == "REFUNDED"
    assert post(client, pair["buyer_token"], "received").status_code == 409


def test_only_the_right_person_can_close(client):
    pair, buyer = paid_pair(client)
    assert post(client, pair["token"], "received").status_code == 403
    assert post(client, pair["buyer_token"], "refund").status_code == 403
    assert "code" not in client.get("/api/me", headers=auth(pair["token"])).json()["handoff"]
    public = client.get(f"/api/deals/{pair['deal_id']}").json()["handoff"]
    assert public == {"state": "WAITING"}
    for _ in range(5):
        post(client, pair["token"], "handoff-code", {"code": "x"})
    late = post(client, pair["token"], "handoff-code", {"code": buyer["handoff"]["code"]})
    assert late.status_code == 409, "codes can't be guessed forever"


def test_an_unpaid_deal_can_be_paid_later(client):
    pair, buyer = paid_pair(client, "none")
    assert buyer["status"] == "ACCEPTED"
    view = post(client, pair["buyer_token"], "pay", {"payment": "test_card"}).json()
    assert view["status"] == "PAID"
    assert view["payment"]["captured_minor"] == view["terms"]["price_minor"]
    again = post(client, pair["buyer_token"], "pay", {"payment": "test_card"})
    assert again.status_code == 409, "nobody pays twice"


def test_the_seller_cannot_use_the_buyers_link_once_it_is_claimed(client):
    pair = new_pair(client)
    sent = auth(pair["buyer_token"])
    before = client.get("/api/me", headers=sent).json()["me"]
    assert before["invited"] is True
    with client.websocket_connect("/watch") as peeking:
        peeking.send_json({"token": pair["buyer_token"]})
        assert peeking.receive_json()["viewer"] == "buyer"
        own = client.post("/api/me/claim", headers=sent).json()["token"]
        with pytest.raises(WebSocketDisconnect) as closed:
            peeking.receive_json()
        assert closed.value.code == 4404
    assert client.get("/api/me", headers=sent).status_code == 401
    after = client.get("/api/me", headers=auth(own)).json()["me"]
    assert after["invited"] is False and after["code"] != before["code"]
    assert client.post("/api/me/claim", headers=auth(own)).status_code == 409
    seller = client.get("/api/me", headers=auth(pair["token"]))
    assert seller.json()["me"]["invited"] is False and own not in seller.text


def test_unsigned_stripe_messages_are_refused(client):
    assert client.post("/stripe/webhook", content=b"{}").status_code == 400


def test_custom_listing(client):
    body = {"title": "Oak desk", "asking_minor": 25_000, "standard": ["pickup"]}
    chair = {"label": "Chair", "options": ["Chair included", "No chair"]}
    pair = client.post("/api/deals", json={**body, "terms": [chair]}).json()
    listing = client.get("/api/me", headers=auth(pair["token"])).json()["listing"]
    assert [i["label"] for i in listing["issues"]] == ["Pickup", "Chair"]
    bad = client.post("/api/deals", json={**body, "facts": ["Another buyer is interested"]})
    assert bad.status_code == 409


def test_a_listing_cannot_claim_rival_buyers(client):
    body = {"title": "iPhone 15 Pro Max", "asking_minor": 25_000}
    assert client.post("/api/deals", json=body).status_code == 201
    for claim in ({"description": "Another buyer wants it"}, {"title": "Desk, going fast"}):
        refused = client.post("/api/deals", json={**body, **claim})
        assert refused.status_code == 409 and "reword" in refused.json()["detail"]


def test_market_finds_the_best_of_several_sellers_and_closes_one(client):
    body = {**BUYER, "values": {**BUYER["values"], "handoff": {"collect": 0, "deliver": 1_000}}}
    body["email"] = "sam@example.com"
    market = client.post("/api/market", json=body).json()
    offers = {s["id"]: s for s in market["sellers"]}
    assert len(offers) == 3 and market["best"] in offers
    assert all(s["simulated"] for s in offers.values())
    assert "limit_minor" not in str(offers) and "mandate" not in str(offers)
    best = offers[market["best"]]
    assert best["terms"]["price_minor"] <= 23_000
    path = f"/api/market/{market['id']}/take"
    deal = client.post(path, json={"seller": market["best"]}).json()
    view = client.get("/api/me", headers=auth(deal["token"])).json()
    assert view["status"] == "PAID" and view["terms"] == best["terms"]
    assert client.post(path, json={"seller": market["best"]}).status_code == 409
    after = post(client, deal["token"], "problem", {"note": "It never came"}).json()
    assert after["handoff"]["state"] == "REFUNDED", "a simulated seller refunds at once"


def test_market_with_a_hopeless_limit_makes_no_deal(client):
    market = client.post("/api/market", json={**BUYER, "limit_minor": 2_000}).json()
    assert market["best"] is None
    seller = market["sellers"][0]["id"]
    path = f"/api/market/{market['id']}/take"
    assert client.post(path, json={"seller": seller}).status_code == 409
