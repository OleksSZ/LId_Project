"""Google Places API (New) Text Search source. Optional: used only when GOOGLE_PLACES_API_KEY is set.

Gives the most complete data, including rating and up to 5 reviews per place.
"""

import httpx

from app.models import Business
from app.niches import Niche
from app.sources.base import SourceError, normalize_url
from app.storage import Storage

SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
FIELD_MASK = ",".join(
    "places." + f
    for f in [
        "id", "displayName", "formattedAddress", "nationalPhoneNumber", "internationalPhoneNumber",
        "websiteUri", "rating", "userRatingCount", "reviews", "googleMapsUri", "location",
    ]
) + ",nextPageToken"


def parse_place(place: dict, category: str) -> Business:
    reviews = []
    for review in place.get("reviews") or []:
        text = (review.get("text") or review.get("originalText") or {}).get("text", "")
        if text:
            reviews.append(f"{review.get('rating', '?')}★ {text.strip()[:400]}")
    location = place.get("location") or {}
    return Business(
        id=f"gplace-{place.get('id')}",
        source="google",
        name=(place.get("displayName") or {}).get("text", "Без назви"),
        category=category,
        address=place.get("formattedAddress", ""),
        phone=place.get("internationalPhoneNumber") or place.get("nationalPhoneNumber") or "",
        website=normalize_url(place.get("websiteUri", "")),
        rating=place.get("rating"),
        reviews_count=place.get("userRatingCount"),
        reviews=reviews,
        maps_url=place.get("googleMapsUri", ""),
        lat=location.get("latitude"),
        lon=location.get("longitude"),
    )


class GooglePlacesSource:
    name = "google"

    def __init__(self, client: httpx.AsyncClient, storage: Storage, api_key: str, cache_ttl: float):
        if not api_key:
            raise SourceError("GOOGLE_PLACES_API_KEY не задано")
        self.client = client
        self.storage = storage
        self.api_key = api_key
        self.cache_ttl = cache_ttl

    async def search(self, niche: Niche, city: str, limit: int) -> list[Business]:
        text_query = f"{niche.google_query} {city}"
        cache_key = f"google:{text_query}:{limit}"
        cached = self.storage.cache_get(cache_key, self.cache_ttl)
        if cached is not None:
            return [Business.model_validate(b) for b in cached]

        headers = {"X-Goog-Api-Key": self.api_key, "X-Goog-FieldMask": FIELD_MASK}
        body: dict = {"textQuery": text_query, "languageCode": "uk", "regionCode": "UA", "pageSize": 20}
        businesses: list[Business] = []
        # Text Search returns at most 60 results over 3 pages.
        while len(businesses) < min(limit, 60):
            try:
                response = await self.client.post(SEARCH_URL, json=body, headers=headers, timeout=30)
            except httpx.HTTPError as exc:
                raise SourceError(f"Google Places недоступний: {exc}") from exc
            if response.status_code != 200:
                message = response.json().get("error", {}).get("message", response.text[:200])
                raise SourceError(f"Google Places: HTTP {response.status_code}: {message}")
            data = response.json()
            businesses += [parse_place(p, niche.label) for p in data.get("places", [])]
            token = data.get("nextPageToken")
            if not token:
                break
            body["pageToken"] = token
        businesses = businesses[:limit]
        self.storage.cache_set(cache_key, [b.model_dump() for b in businesses])
        return businesses
