"""Several calls at once: a limited number of tables, a queue, and a polite goodbye."""

import asyncio
from dataclasses import replace

import pytest
from test_app import BUYER, QUICK, settings
from test_calls import Line

from hagglebot.call import BUSY
from hagglebot.config import Settings
from hagglebot.deals import Deals
from hagglebot.domain import Mandate

BRIEF = Mandate(role="buyer", **{**BUYER, "limit_minor": 21_000})


@pytest.fixture
async def one_table(tmp_path):
    made = Deals(settings(tmp_path, max_live_haggles=1), timing=replace(QUICK, queue_seconds=0.3))
    yield made
    await made.close()


async def ready(deals: Deals) -> tuple[object, Line]:
    """A buyer who has briefed their agent and holds the phone."""
    deal, line = deals.create_practice(), Line(deals)
    await deals.seat(deal, BRIEF)
    await line.send(type="setup", customParameters={"ticket": deal.people["buyer"].token})
    return deal, line


def test_the_number_of_tables_follows_the_server(monkeypatch):
    monkeypatch.setattr("os.cpu_count", lambda: 4)
    assert Settings(local_model_path="model.gguf", max_live_haggles=0).tables == 3
    assert Settings(local_model_path="", max_live_haggles=0).tables > 20
    assert Settings(local_model_path="model.gguf", max_live_haggles=7).tables == 7


async def test_a_full_house_queues_and_the_next_one_starts_by_itself(one_table):
    deals = one_table
    first, a = await ready(deals)
    await a.until("Here we go")
    second, b = await ready(deals)
    await b.until("you're next")
    third, c = await ready(deals)
    await c.until("1 haggle is ahead of yours")
    assert (deals.place(first), deals.place(second), deals.place(third)) == (None, 1, 2)
    assert deals.view(third, "buyer")["queue"] == 2 and second.table.status == "DRAFT"
    first.room.leave(a.call.leg)
    first.room.task.cancel()
    await b.until("Here we go")
    assert deals.live == {second.id} and deals.place(third) == 1


async def test_nobody_waits_forever_and_the_brief_is_kept(one_table):
    deals = one_table
    _, a = await ready(deals)
    await a.until("Here we go")
    deals.live.add("a call that never ends")
    deal, line = await ready(deals)
    await line.until()
    assert "call back in a few minutes" in line.said[-1]
    assert deals.place(deal) is None and deal.table.status == "DRAFT"
    assert deal.table.mandates["buyer"].limit_minor == 21_000
    deals.live.clear()
    again = Line(deals)
    await again.send(type="setup", customParameters={"ticket": deal.people["buyer"].token})
    await again.until("Here we go")


async def test_someone_who_hung_up_loses_their_place(one_table):
    deals = one_table
    deals.live.add("busy")
    gone, line = await ready(deals)
    await line.until("you're next")
    await line.call.closed()
    waiting, other = await ready(deals)
    await other.until("ahead of yours")
    deals.live.clear()
    deals._next()
    await other.until("Here we go")
    assert gone.table.status == "DRAFT" and deals.live == {waiting.id}


async def test_new_callers_are_sent_away_when_the_queue_is_long(one_table):
    deals = one_table
    deals.live.add("busy")
    for _ in range(2):
        await ready(deals)
    await asyncio.sleep(0.02)
    assert deals.full
    line = Line(deals)
    await line.send(type="setup")
    await line.until()
    assert line.said == [BUSY]
