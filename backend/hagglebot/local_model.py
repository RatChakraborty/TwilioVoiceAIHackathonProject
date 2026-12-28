"""Runs the trained whisper model inside this process, so whispers are not sent to an AI company.

Needs `uv sync --extra local` and LOCAL_MODEL_PATH. Without them the written rules are used.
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
    def __init__(self, path: str, threads: int = 0, timeout: float = 2.5):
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

    def _write(self, question: str, give_up_at: float | None) -> str:
        with self.busy:
            if give_up_at and time.monotonic() > give_up_at:
                return ""  # The caller stopped waiting while someone else was served.
            reply = self.engine.create_completion(
                question, max_tokens=32, temperature=0, stop=["<|im_end|>", "\n"]
            )
        return reply["choices"][0]["text"].strip()

    async def hear(
        self, text: str, listing: Listing, role: Role, asked: bool
    ) -> tuple[Heard, bool] | None:
        """What they meant and whether to pass a message on. None if there was no usable answer."""
        question = prompt(text[:300], listing, role, "yes or no" if asked else "nothing")
        give_up_at = time.monotonic() + self.timeout
        try:
            code = await asyncio.wait_for(
                asyncio.to_thread(self._write, question, give_up_at), self.timeout
            )
        except Exception as error:  # noqa: BLE001
            # Never log the sentence. It can hold a private limit.
            log.warning("local model gave no answer: %s", type(error).__name__)
            return None
        return read(code, text, listing) if code else None
