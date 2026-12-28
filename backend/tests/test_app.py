import asyncio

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
            socket.send_json({"type": "prompt", "voicePrompt": answers.pop(0)[1], "last": True})


def test_practice_call_from_link_to_receipt(client):
    deal = client.post("/api/practice", json={"email": "sam@example.com"}).json()
    with client.websocket_connect("/relay") as socket:
        socket.send_json({"type": "setup", "customParameters": {"ticket": deal["token"]}})
        heard = talk(
            socket,
            [
                ("the most you'd pay", "two thirty"),
                ("friendly, charming or tough", "charming"),
                ("Is that right?", "yes"),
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
        assert "six digit deal code" in socket.receive_json()["token"]
        for digit in code:
            socket.send_json({"type": "dtmf", "digit": digit})
        assert "the most you'd pay" in socket.receive_json()["token"]


def test_inbound_practice_needs_no_code(client):
    signature = RequestValidator(AUTH).compute_signature("wss://haggle.test/relay", {})
    with client.websocket_connect("/relay", headers={"X-Twilio-Signature": signature}) as socket:
        socket.send_json({"type": "setup"})
        heard = talk(
            socket,
            [
                ("six digit", "practice please"),
                ("the most you'd pay", "240"),
                ("tough?", "tough"),
                ("Is that right?", "yes"),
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
