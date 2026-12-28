"""Small client for any OpenAI-compatible chat completions endpoint.

Every caller has a rule-based fallback, so a slow or broken model never stalls a live call.
"""

import json
import logging
import re

import httpx

from .config import Settings

log = logging.getLogger(__name__)


class ModelUnavailable(Exception):
    pass


class Model:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.extra = json.loads(settings.llm_extra) if settings.llm_extra else {}
        self.client = httpx.AsyncClient(timeout=settings.llm_timeout, transport=transport)

    @property
    def ready(self) -> bool:
        return self.settings.llm_ready

    async def text(self, system: str, payload: dict, max_tokens: int = 160, **options) -> str:
        if not self.ready:
            raise ModelUnavailable("no model is configured")
        body = {
            "model": self.settings.llm_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            "max_tokens": max_tokens,
            **options,
            **self.extra,
        }
        try:
            response = await self.client.post(
                f"{self.settings.llm_base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {self.settings.llm_api_key}"},
                json=body,
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as error:
            # Log the kind of failure only. Prompts can hold private limits.
            status = getattr(getattr(error, "response", None), "status_code", None)
            log.warning("model call failed: %s %s", type(error).__name__, status or "")
            raise ModelUnavailable(type(error).__name__) from None
        if not content:
            log.warning("model call failed: empty reply")
            raise ModelUnavailable("empty reply")
        return content.strip()

    async def json(self, system: str, payload: dict, max_tokens: int = 400) -> dict:
        raw = await self.text(
            system, payload, max_tokens, response_format={"type": "json_object"}, temperature=0
        )
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        try:
            value = json.loads(match.group()) if match else None
        except ValueError:
            value = None
        if not isinstance(value, dict):
            raise ModelUnavailable("reply was not a JSON object")
        return value

    async def close(self) -> None:
        await self.client.aclose()
