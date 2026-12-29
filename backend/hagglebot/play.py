"""Haggle from the terminal: `python -m hagglebot.play [couch|bike]`.

Press Enter to keep listening, or type a private word to your agent at any time.
"""

import asyncio
import sys

from .advisor import Briefing, Coach
from .config import Settings
from .domain import describe_package, dollars
from .listen import Listener
from .llm import Model
from .local_model import LocalModel
from .samples import SAMPLES
from .speech import Speaker
from .strategy import Strategist
from .table import Table


async def ask(prompt: str) -> str:
    return (await asyncio.to_thread(input, prompt)).strip()


async def play(sample: str) -> None:
    settings = Settings()
    model = Model(settings)
    local = LocalModel(settings.local_model_path, settings.local_model_threads)
    local.load()
    listener, speaker, strategist = Listener(model, local), Speaker(model, local), Strategist(local)
    listing, seller = SAMPLES[sample]()
    table = Table("practice", listing)

    print(f"\n{listing.title}. {listing.description}\n")
    briefing = Briefing(listing, "buyer", listener)
    line = briefing.question()
    while not briefing.confirmed:
        print(f"  [your agent, privately] {line}")
        line = await briefing.hear(await ask("  you > "))
    table.seat(briefing.mandate())
    table.seat(seller)
    table.start()
    coach = Coach(table, "buyer", listener)

    print("\nThe haggle begins. Enter keeps listening. Type to whisper to your agent.\n")
    lines = [""]
    while table.status == "NEGOTIATING":
        move = await strategist.next_move(table)
        style = table.mandates[move.role].style
        said = await speaker.say(listing, move, style, table.history, lines[-1], table.seed, lines)
        lines.append(said)
        table.commit(move)
        print(f"{move.role.upper():>7}: {said}")
        while table.status == "NEGOTIATING":
            whisper = await ask("  > ")
            if not whisper:
                break
            reply = await coach.hear(whisper)
            print(f"  [your agent, privately] {reply.text}")

    if table.status == "PROPOSED":
        package = describe_package(listing, table.terms.options)
        lead = "The agents got stuck, so here's a neutral proposal. " if table.mediated else ""
        answer = await ask(f"\n{lead}{dollars(table.terms.price_minor)} with {package}. Deal? > ")
        if answer.lower().startswith("y"):
            table.approve("buyer", table.terms_digest, "web")
        else:
            table.decline("buyer")
    print(f"\nResult: {table.status}")
    await model.close()


if __name__ == "__main__":
    choice = sys.argv[1] if len(sys.argv) > 1 else "couch"
    if choice not in SAMPLES:
        sys.exit(f"Choose one of: {', '.join(SAMPLES)}")
    try:
        asyncio.run(play(choice))
    except (EOFError, KeyboardInterrupt):
        print("\nHung up.")
