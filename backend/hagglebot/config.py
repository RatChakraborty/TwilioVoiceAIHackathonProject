"""Settings from the environment. Every integration is optional and off by default."""

import os
from dataclasses import dataclass, field


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _flag(name: str, default: bool = False) -> bool:
    return _env(name, str(default)).lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    public_url: str = field(
        default_factory=lambda: _env("PUBLIC_URL", "http://localhost:8000").rstrip("/")
    )
    database_path: str = field(default_factory=lambda: _env("DATABASE_PATH", "data/hagglebot.db"))
    outbox_path: str = field(default_factory=lambda: _env("OUTBOX_PATH", "data/outbox"))

    # Any provider with an OpenAI-compatible chat completions endpoint.
    llm_base_url: str = field(default_factory=lambda: _env("LLM_BASE_URL"))
    llm_api_key: str = field(default_factory=lambda: _env("LLM_API_KEY"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL"))
    # Extra JSON merged into each request, such as {"reasoning_effort": "low"}.
    llm_extra: str = field(default_factory=lambda: _env("LLM_EXTRA_JSON"))
    llm_timeout: float = field(default_factory=lambda: float(_env("LLM_TIMEOUT_SECONDS", "4")))

    # The trained whisper model. With it, private words are read on this server only.
    local_model_path: str = field(default_factory=lambda: _env("LOCAL_MODEL_PATH"))
    local_model_threads: int = field(
        default_factory=lambda: int(_env("LOCAL_MODEL_THREADS", "0") or 0)
    )

    # How many haggles may run at once. Zero works it out from this server's size.
    max_live_haggles: int = field(default_factory=lambda: int(_env("MAX_LIVE_HAGGLES", "0") or 0))

    twilio_account_sid: str = field(default_factory=lambda: _env("TWILIO_ACCOUNT_SID"))
    twilio_auth_token: str = field(default_factory=lambda: _env("TWILIO_AUTH_TOKEN"))
    twilio_number: str = field(default_factory=lambda: _env("TWILIO_PHONE_NUMBER"))
    twilio_tts_provider: str = field(default_factory=lambda: _env("TWILIO_TTS_PROVIDER"))
    voice_buyer: str = field(default_factory=lambda: _env("VOICE_BUYER_AGENT"))
    voice_seller: str = field(default_factory=lambda: _env("VOICE_SELLER_AGENT"))
    # Outbound calls cost money, so they stay off until someone turns them on.
    outbound_calls: bool = field(default_factory=lambda: _flag("ENABLE_OUTBOUND_CALLS"))
    outbound_daily_cap: int = field(default_factory=lambda: int(_env("OUTBOUND_DAILY_CAP", "40")))
    max_call_seconds: int = field(default_factory=lambda: int(_env("MAX_CALL_SECONDS", "480")))

    stripe_secret_key: str = field(default_factory=lambda: _env("STRIPE_SECRET_KEY"))
    # Real money. Both this switch and a live key are needed, so neither can happen by accident.
    live_payments: bool = field(default_factory=lambda: _flag("ENABLE_LIVE_PAYMENTS"))
    stripe_webhook_secret: str = field(default_factory=lambda: _env("STRIPE_WEBHOOK_SECRET"))
    # Looking beyond the marketplace. Each search can cost money, so each has a daily limit.
    google_maps_api_key: str = field(default_factory=lambda: _env("GOOGLE_MAPS_API_KEY"))
    places_daily_cap: int = field(default_factory=lambda: int(_env("PLACES_DAILY_CAP", "150")))
    places_phone_daily_cap: int = field(
        default_factory=lambda: int(_env("PLACES_PHONE_DAILY_CAP", "30"))
    )
    ebay_client_id: str = field(default_factory=lambda: _env("EBAY_CLIENT_ID"))
    ebay_client_secret: str = field(default_factory=lambda: _env("EBAY_CLIENT_SECRET"))
    # eBay's test site has made-up listings. The real one needs eBay's approval first.
    ebay_sandbox: bool = field(default_factory=lambda: _flag("EBAY_SANDBOX", True))
    ebay_daily_cap: int = field(default_factory=lambda: int(_env("EBAY_DAILY_CAP", "1000")))
    sendgrid_api_key: str = field(default_factory=lambda: _env("SENDGRID_API_KEY"))
    mail_from: str = field(default_factory=lambda: _env("MAIL_FROM"))
    # The browser phone and demo endpoints. Turn off if the site is used beyond the demo.
    browser_phone: bool = field(default_factory=lambda: _flag("ENABLE_BROWSER_PHONE", True))

    def __post_init__(self):
        key = self.stripe_secret_key
        if key.startswith(("sk_live_", "rk_live_")):
            if not self.live_payments:
                raise ValueError("this is a live Stripe key, and ENABLE_LIVE_PAYMENTS is off")
            if not self.stripe_webhook_secret:
                raise ValueError("live payments need STRIPE_WEBHOOK_SECRET")
        elif key and not key.startswith(("sk_test_", "rk_test_")):
            raise ValueError("STRIPE_SECRET_KEY is not a Stripe secret key")

    @property
    def tables(self) -> int:
        """Haggles this server can run at once without the agents starting to pause.

        The trained model answers one call at a time and wants about a processor core for each. The written
        rules cost almost nothing.
        """
        if self.max_live_haggles > 0:
            return self.max_live_haggles
        return max(1, (os.cpu_count() or 1) - 1) if self.local_model_path else 50

    @property
    def llm_ready(self) -> bool:
        return bool(self.llm_base_url and self.llm_api_key and self.llm_model)

    @property
    def twilio_ready(self) -> bool:
        return bool(self.twilio_account_sid and self.twilio_auth_token and self.twilio_number)

    @property
    def places_ready(self) -> bool:
        return bool(self.google_maps_api_key)

    @property
    def ebay_ready(self) -> bool:
        return bool(self.ebay_client_id and self.ebay_client_secret)

    @property
    def mail_ready(self) -> bool:
        return bool(self.sendgrid_api_key and self.mail_from)
