"""Common interface for business data sources."""

from typing import Protocol

from app.models import Business
from app.niches import Niche


class SourceError(Exception):
    """A data source could not return results (network, quota, bad query)."""


class BusinessSource(Protocol):
    name: str

    async def search(self, niche: Niche, city: str, limit: int) -> list[Business]: ...


def normalize_url(raw: str) -> str:
    raw = (raw or "").strip().split(";")[0].strip()
    if not raw:
        return ""
    if raw.startswith("//"):
        raw = "https:" + raw
    if not raw.lower().startswith(("http://", "https://")):
        raw = "https://" + raw
    return raw


def first_value(raw: str) -> str:
    """OSM stores several values as 'a;b'. Keep the first."""
    return (raw or "").split(";")[0].strip()
