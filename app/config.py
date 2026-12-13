"""Application settings, read from environment variables or a .env file."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # LLM (Cerebras, OpenAI-compatible API). Without a key the app falls back to rule-based scoring.
    cerebras_api_key: str = ""
    cerebras_model: str = "gpt-oss-120b"
    cerebras_base_url: str = "https://api.cerebras.ai/v1"
    llm_concurrency: int = 2
    llm_timeout: float = 60.0

    # Optional data source. OpenStreetMap is used when no key is set.
    google_places_api_key: str = ""

    overpass_urls: list[str] = [
        "https://overpass-api.de/api/interpreter",
        "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
        "https://overpass.kumi.systems/api/interpreter",
    ]
    nominatim_url: str = "https://nominatim.openstreetmap.org/search"

    # Site auditing. Kept small on purpose: the target is a cheap VPS.
    http_concurrency: int = 8
    http_timeout: float = 12.0
    max_page_bytes: int = 1_500_000
    user_agent: str = "Mozilla/5.0 (compatible; LeadAuditBot/1.0)"
    # Overpass rejects browser-like bot strings with 406; open-data APIs get a plain app identifier.
    api_user_agent: str = "LeadScope/1.0"

    db_path: str = "data/leads.db"
    cache_ttl_hours: int = 24

    # Who the outreach messages are signed by.
    agency_name: str = "Студія автоматизації"

    # SMS is demo-only: messages are built and logged, never sent.
    sms_provider: str = "telnyx"
    sms_from_number: str = "+380000000000"
    sms_dry_run: bool = True
    telnyx_api_key: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
