"""OpenStreetMap source: Nominatim finds the city, Overpass lists the businesses. Free, no key."""

import asyncio
import logging

import httpx

from app.models import Business
from app.niches import Niche
from app.sources.base import SourceError, first_value, normalize_url
from app.storage import Storage

log = logging.getLogger(__name__)

# Overpass area ids are the OSM id plus a fixed offset per element type.
AREA_OFFSET = {"relation": 3_600_000_000, "way": 2_400_000_000}

SOCIAL_TAGS = {
    "facebook": ("contact:facebook", "facebook"),
    "instagram": ("contact:instagram", "instagram"),
    "telegram": ("contact:telegram", "telegram"),
    "viber": ("contact:viber", "viber"),
    "tiktok": ("contact:tiktok", "tiktok"),
}


def build_query(tags: tuple[tuple[str, str], ...], area_id: int | None, bbox: list[float] | None, max_results: int) -> str:
    if area_id is not None:
        header = f"area(id:{area_id})->.a;"
        scope = "(area.a)"
    elif bbox:
        south, north, west, east = bbox
        header = ""
        scope = f"({south},{west},{north},{east})"
    else:
        raise SourceError("Не вдалося визначити межі міста")
    selectors = "".join(f'nwr["{k}"="{v}"]["name"]{scope};' for k, v in tags)
    return f"[out:json][timeout:60];{header}({selectors});out center tags {max_results};"


def parse_element(element: dict, category: str) -> Business | None:
    tags = element.get("tags") or {}
    name = tags.get("name:uk") or tags.get("name")
    if not name:
        return None
    lat = element.get("lat") or (element.get("center") or {}).get("lat")
    lon = element.get("lon") or (element.get("center") or {}).get("lon")
    street = tags.get("addr:street", "")
    house = tags.get("addr:housenumber", "")
    city = tags.get("addr:city", "")
    address = ", ".join(p for p in [f"{street} {house}".strip(), city] if p)
    socials = {}
    for network, keys in SOCIAL_TAGS.items():
        for key in keys:
            if tags.get(key):
                socials[network] = first_value(tags[key])
                break
    return Business(
        id=f"osm-{element.get('type', 'node')}-{element.get('id')}",
        source="osm",
        name=name.strip(),
        category=category,
        address=address,
        phone=first_value(tags.get("contact:phone") or tags.get("phone") or tags.get("contact:mobile") or ""),
        email=first_value(tags.get("contact:email") or tags.get("email") or ""),
        website=normalize_url(tags.get("contact:website") or tags.get("website") or tags.get("url") or ""),
        maps_url=f"https://www.openstreetmap.org/{element.get('type', 'node')}/{element.get('id')}",
        socials=socials,
        lat=lat,
        lon=lon,
    )


class OverpassSource:
    name = "osm"

    def __init__(self, client: httpx.AsyncClient, storage: Storage, overpass_urls: list[str],
                 nominatim_url: str, cache_ttl: float, user_agent: str):
        self.client = client
        self.storage = storage
        self.overpass_urls = overpass_urls
        self.nominatim_url = nominatim_url
        self.cache_ttl = cache_ttl
        # Nominatim and Overpass ask automated clients for an identifying User-Agent.
        self.headers = {"User-Agent": user_agent, "Accept-Language": "uk"}

    async def search(self, niche: Niche, city: str, limit: int) -> list[Business]:
        if not niche.osm_tags:
            raise SourceError("Для OpenStreetMap власний запит має бути у форматі ключ=значення, напр. shop=bakery")
        area_id, bbox = await self._locate_city(city)
        # Ask for more than needed: some objects have no contacts and are dropped below.
        query = build_query(niche.osm_tags, area_id, bbox, max(limit * 4, 80))
        data = await self._overpass(query)
        businesses: list[Business] = []
        seen: set[str] = set()
        for element in data.get("elements", []):
            business = parse_element(element, niche.label)
            if not business:
                continue
            key = business.name.lower()
            if key in seen:
                continue
            seen.add(key)
            businesses.append(business)
        # A business with no phone, email or site can't be contacted: put those last, keep the rest
        # in their natural order so both segments (with and without a site) are represented.
        businesses.sort(key=lambda b: not (b.phone or b.email or b.website))
        return businesses[:limit]

    async def _locate_city(self, city: str) -> tuple[int | None, list[float] | None]:
        cache_key = f"nominatim:{city.strip().lower()}"
        cached = self.storage.cache_get(cache_key, self.cache_ttl * 30)
        if cached is None:
            params = {"q": city, "format": "jsonv2", "limit": 5, "countrycodes": "ua"}
            try:
                response = await self.client.get(self.nominatim_url, params=params, headers=self.headers, timeout=20)
                response.raise_for_status()
                cached = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                raise SourceError(f"Nominatim недоступний: {exc}") from exc
            self.storage.cache_set(cache_key, cached)
        if not cached:
            raise SourceError(f"Місто «{city}» не знайдено в Україні")
        for place in cached:
            if place.get("osm_type") in AREA_OFFSET and place.get("addresstype") in (
                "city", "town", "village", "municipality", "state", "district", "borough", "suburb"
            ):
                return AREA_OFFSET[place["osm_type"]] + int(place["osm_id"]), None
        bbox = [float(x) for x in cached[0]["boundingbox"]]
        return None, bbox

    async def _overpass(self, query: str) -> dict:
        cache_key = f"overpass:{query}"
        cached = self.storage.cache_get(cache_key, self.cache_ttl)
        if cached is not None:
            return cached
        errors: list[str] = []
        delay = 2.0
        # Public Overpass servers are often busy: walk the mirrors with exponential backoff.
        for attempt in range(3):
            for url in self.overpass_urls:
                try:
                    response = await self.client.post(url, data={"data": query}, headers=self.headers,
                                                      timeout=httpx.Timeout(90, connect=8))
                    if response.status_code == 200 and "json" in response.headers.get("content-type", ""):
                        data = response.json()
                        self.storage.cache_set(cache_key, data)
                        return data
                    errors.append(f"{url}: HTTP {response.status_code}"
                                  + ("" if response.status_code != 200 else " (не JSON: сервер повернув помилку)"))
                except (httpx.HTTPError, ValueError) as exc:
                    errors.append(f"{url}: {type(exc).__name__}")
            log.warning("Overpass attempt %s failed: %s", attempt + 1, errors[-len(self.overpass_urls):])
            await asyncio.sleep(delay)
            delay *= 2
        raise SourceError("Сервери Overpass перевантажені, спробуйте за хвилину. " + "; ".join(errors[-3:]))
