"""Prompts for the evaluator. Facts go in as JSON; the model may only interpret them, not invent new ones."""

import json

from app.audit.detectors import CATEGORY_LABELS
from app.models import Lead

SERVICES = [
    "AI-чат-бот / онлайн-консультант на сайті",
    "Форма заявок з автоматичною передачею в CRM",
    "Впровадження CRM і автоматизація обробки заявок",
    "Онлайн-запис з SMS/Telegram-нагадуваннями",
    "Налаштування аналітики (GA4, Meta Pixel) і звітів",
    "Адаптивний редизайн сайту",
    "SEO-оптимізація",
    "Прискорення сайту",
    "Лендінг або сайт під ключ",
    "Оформлення та ведення профілю Google Business",
    "Telegram-бот для запису та замовлень",
]

SYSTEM_PROMPT = """Ти — аналітик українського digital-агентства, яке продає автоматизацію та сайти малому бізнесу.
Твоє завдання: оцінити онлайн-присутність бізнесу і написати коротке персональне повідомлення власнику.

Правила:
- Пиши українською, без канцеляриту, на «ви».
- Спирайся ЛИШЕ на факти з вхідних даних. Не вигадуй інструменти, цифри чи відгуки, яких там немає.
- Пропонуй послуги лише з наданого переліку, 1–3 найрелевантніші.
- SMS: до 130 символів, без посилань і емодзі, з назвою бізнесу, одним конкретним спостереженням і питанням-закликом. Підпис: назва агентства.
- Лист: тема до 60 символів, текст 400–700 символів, 2–3 конкретні спостереження, одна пропозиція, м'який заклик.
- score — ціле 0–100: наскільки добре в бізнесу вже налаштовані сайт і продажі онлайн (100 — все ідеально, пропонувати нічого).
Відповідай ТІЛЬКИ JSON-об'єктом:
{"score": int, "summary": "1–2 речення для менеджера", "weaknesses": ["..."], "offers": ["..."], "sms": "...", "email_subject": "...", "email_body": "..."}"""


def _tools_readable(tools: dict[str, list[str]]) -> dict[str, list[str]]:
    return {CATEGORY_LABELS.get(k, k): v for k, v in tools.items()}


def build_user_prompt(lead: Lead, agency: str) -> str:
    b = lead.business
    facts: dict = {
        "agency_name": agency,
        "business": {
            "name": b.name,
            "category": b.category,
            "address": b.address,
            "rating": b.rating,
            "reviews_count": b.reviews_count,
            "reviews_sample": b.reviews[:3],
            "socials": list(b.socials) or None,
        },
        "services_catalog": SERVICES,
    }
    if lead.segment == "no_site":
        facts["situation"] = "У бізнесу НЕМАЄ власного сайту. " + (lead.segment_note or "")
        facts["task"] = ("Запропонуй створення сайту/лендінгу та суміжні послуги. "
                         "Оцінка score має бути низькою (0–25), бо онлайн-продажів фактично немає.")
    else:
        a = lead.audit
        assert a is not None
        facts["site"] = {
            "url": a.final_url or a.url,
            "opens": a.ok,
            "error": a.error or None,
            "https": a.https,
            "ssl_valid": a.ssl_valid,
            "mobile_viewport": a.has_viewport,
            "load_time_sec": round(a.load_time_ms / 1000, 1) if a.load_time_ms else None,
            "title": a.title,
            "meta_description": a.meta_description,
            "h1": a.h1,
            "contact_form": a.has_contact_form,
            "click_to_call": a.has_click_to_call,
            "copyright_year": a.copyright_year,
            "detected_tools": _tools_readable(a.tools),
            "rule_based_score": a.tech_score,
            "rule_based_issues": a.issues,
            "text_excerpt": a.text_excerpt[:900],
        }
        facts["task"] = "Оціни сайт і бізнес-процеси, знайди найцінніші для продажу прогалини."
    return json.dumps(facts, ensure_ascii=False, indent=1)
