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
from .shorthand import prompt, read

log = logging.getLogger(__name__)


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
        self, question: str, give_up_at: float | None, longest: int = 32, heat: float = 0
    ) -> str:
        with self.busy:
            if give_up_at and time.monotonic() > give_up_at:
                return ""  # The caller stopped waiting while someone else was served.
            reply = self.engine.create_completion(
                question, max_tokens=longest, temperature=heat, top_p=0.9, stop=["<|im_end|>", "\n"]
            )
        return reply["choices"][0]["text"].strip()

    async def _ask(self, question: str, longest: int = 32, heat: float = 0) -> str:
        """The reply, or an empty string if it failed or took too long."""
        give_up_at = time.monotonic() + self.timeout
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._write, question, give_up_at, longest, heat), self.timeout
            )
        except Exception as error:  # noqa: BLE001
            # Never log the question. It can hold a private limit.
            log.warning("local model gave no answer: %s", type(error).__name__)
            return ""

    async def say(self, question: str, heat: float) -> str:
        return await self._ask(question, longest=70, heat=heat)

    async def pick(self, question: str, names: list[str]) -> str:
        """One of `names`. Anything else falls back to the first."""
        reply = await self._ask(question, longest=4)
        return reply if reply in names else names[0]

    async def hear(
        self, text: str, listing: Listing, role: Role, asked: str
    ) -> tuple[Heard, bool] | None:
        """What they meant and whether to pass a message on. None if there was no usable answer."""
        code = await self._ask(prompt(text[:300], listing, role, asked), longest=40)
        return read(code, text, listing) if code else None
