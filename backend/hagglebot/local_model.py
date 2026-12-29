"""Runs our trained model inside this process, so nothing private is sent to an AI company.

It has four small jobs: understand the brief, understand whispers, pick a tactic and word a line. Each
is a separate question, so the one that words a line never holds what a person said in private.
Needs `uv sync --extra local` and LOCAL_MODEL_PATH. Without them the written rules and lines are used.
"""

import asyncio
import logging
import threading
import time

from .domain import Listing, Role
from .listen import Heard
from .shorthand import LETTERS, answer_grammar, answer_prompt, grammar, prompt, read

log = logging.getLogger(__name__)
# Below this the agent asks what was meant. On our practice exam most wrong actions fell below it and
# few right answers did.
SURE = 0.85
# A wrong fact sounds foolish, and asking the client is always possible.
FOUND = 0.7


def watch(chances: list[float]):
    """Notes how likely the model's first choice was at each step, and changes nothing."""

    def look(_, scores):
        import numpy

        shares = numpy.exp(scores - scores.max())
        chances.append(float(1 / shares.sum()))
        return scores

    return look


class LocalModel:
    def __init__(self, path: str, threads: int = 0, timeout: float = 4.0):
        self.path, self.threads, self.timeout = path, threads, timeout
        self.engine = None
        # One sentence at a time. The engine holds state and can't be shared between threads.
        self.busy = threading.Lock()

    @property
    def ready(self) -> bool:
        return self.engine is not None

    def load(self) -> None:
        """Load the file and run once, so the first caller doesn't wait for a cold start."""
        if not self.path or self.engine:
            return
        try:
            from llama_cpp import Llama

            self.engine = Llama(
                self.path,
                n_ctx=512,
                n_threads=self.threads or None,
                n_threads_batch=self.threads or None,
                verbose=False,
            )
            self._write("<|im_start|>user\nsaid: hello<|im_end|>\n<|im_start|>assistant\n", None)
            log.info("local whisper model is ready")
        except Exception as error:  # noqa: BLE001
            # A missing file or package must not stop calls, because the rules still work.
            self.engine = None
            log.error("local whisper model did not load: %s", type(error).__name__)

    def _write(
        self,
        question: str,
        give_up_at: float | None,
        longest: int = 32,
        heat: float = 0,
        rules: str = "",
    ) -> tuple[str, float]:
        """The reply, and how sure the model was of its least certain word."""
        chances = [1.0]
        with self.busy:
            if give_up_at and time.monotonic() > give_up_at:
                return "", 0.0  # The caller stopped waiting while someone else was served.
            limits = {}
            if rules:
                limits = {"grammar": self._grammar(rules), "logits_processor": [watch(chances)]}
            reply = self.engine.create_completion(
                question,
                max_tokens=longest,
                temperature=heat,
                top_p=0.9,
                stop=["<|im_end|>", "\n"],
                **limits,
            )
        return reply["choices"][0]["text"].strip(), min(chances)

    @staticmethod
    def _grammar(rules: str):
        from llama_cpp import LlamaGrammar

        return LlamaGrammar.from_string(rules, verbose=False)

    async def _ask(
        self, question: str, longest: int = 32, heat: float = 0, rules: str = ""
    ) -> tuple[str, float]:
        """The reply and how sure it is, or an empty string if it failed or took too long."""
        give_up_at = time.monotonic() + self.timeout
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._write, question, give_up_at, longest, heat, rules),
                self.timeout,
            )
        except Exception as error:  # noqa: BLE001
            # Never log the question. It can hold a private limit.
            log.warning("local model gave no answer: %s", type(error).__name__)
            return "", 0.0

    async def say(self, question: str, heat: float) -> str:
        return (await self._ask(question, longest=70, heat=heat))[0]

    async def answer(self, title: str, facts: list[str], question: str) -> int | None:
        """The number of the fact that answers a question, or None when it isn't sure of one."""
        facts = facts[: len(LETTERS)]
        code, sureness = await self._ask(
            answer_prompt(title, facts, question), longest=3, rules=answer_grammar(facts)
        )
        known = len(code) == 1 and code in LETTERS[: len(facts)]
        return LETTERS.index(code) if known and sureness >= FOUND else None

    async def pick(self, question: str, names: list[str]) -> str:
        """One of `names`. Anything else falls back to the first."""
        reply, _ = await self._ask(question, longest=4)
        return reply if reply in names else names[0]

    async def hear(
        self, text: str, listing: Listing, role: Role, asked: str
    ) -> tuple[Heard, bool] | None:
        """What they meant and whether to pass a message on. None if there was no usable answer."""
        text = text[:300]
        code, sureness = await self._ask(
            prompt(text, listing, role, asked), longest=40, rules=grammar(text, listing)
        )
        if not code:
            return None
        heard, tell = read(code, text, listing)
        heard.sure = sureness >= SURE
        return heard, tell
