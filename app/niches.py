"""Supported business niches and how each maps to OpenStreetMap tags and Google search text."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Niche:
    key: str
    label: str
    osm_tags: tuple[tuple[str, str], ...]
    google_query: str
    # Niches where customers usually book a time slot, so a missing online booking is a real gap.
    booking_relevant: bool = False


NICHES: dict[str, Niche] = {
    n.key: n
    for n in [
        Niche("dentist", "Стоматології", (("amenity", "dentist"),), "стоматологія", True),
        Niche("beauty", "Салони краси", (("shop", "beauty"),), "салон краси", True),
        Niche("hairdresser", "Перукарні та барбершопи", (("shop", "hairdresser"),), "перукарня барбершоп", True),
        Niche("car_repair", "СТО", (("shop", "car_repair"),), "СТО автосервіс", True),
        Niche("car_wash", "Автомийки", (("amenity", "car_wash"),), "автомийка", True),
        Niche("fitness", "Фітнес-клуби", (("leisure", "fitness_centre"),), "фітнес клуб", True),
        Niche("veterinary", "Ветклініки", (("amenity", "veterinary"),), "ветеринарна клініка", True),
        Niche("clinic", "Медичні клініки", (("amenity", "clinic"),), "медична клініка", True),
        Niche("restaurant", "Ресторани", (("amenity", "restaurant"),), "ресторан", True),
        Niche("cafe", "Кафе", (("amenity", "cafe"),), "кафе"),
        Niche("hotel", "Готелі", (("tourism", "hotel"),), "готель", True),
        Niche("florist", "Квіткові магазини", (("shop", "florist"),), "квіти доставка"),
        Niche("furniture", "Меблеві салони", (("shop", "furniture"),), "меблі на замовлення"),
        Niche("optician", "Оптики", (("shop", "optician"),), "оптика", True),
        Niche("lawyer", "Юристи", (("office", "lawyer"),), "юрист адвокат", True),
        Niche("estate_agent", "Агентства нерухомості", (("office", "estate_agent"),), "агентство нерухомості"),
    ]
}

CUSTOM_KEY = "custom"


def resolve_niche(key: str, custom_query: str = "") -> Niche:
    """Return a known niche, or build one from a custom query.

    For OpenStreetMap a custom query must look like ``key=value`` (for example ``shop=bakery``);
    for Google any free text works.
    """
    if key in NICHES:
        return NICHES[key]
    if key != CUSTOM_KEY or not custom_query.strip():
        raise ValueError(f"Невідома ніша: {key}")
    query = custom_query.strip()
    tags: tuple[tuple[str, str], ...] = ()
    if "=" in query:
        k, _, v = query.partition("=")
        if k.strip() and v.strip():
            tags = ((k.strip(), v.strip()),)
    return Niche(CUSTOM_KEY, query, tags, query.replace("=", " "))
