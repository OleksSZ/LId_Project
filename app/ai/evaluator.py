"""Lead evaluation: Cerebras LLM when configured, deterministic rules otherwise (or when the LLM fails)."""

import logging

from pydantic import ValidationError

from app.ai.llm import CerebrasClient, LLMError
from app.ai.prompts import SYSTEM_PROMPT, build_user_prompt
from app.models import Evaluation, Lead, Priority

log = logging.getLogger(__name__)

# Maps a rule-based issue (by keyword) to a short phrase for the SMS and a service to offer.
ISSUE_OFFERS = [
    ("Сайт не відкривається", "ваш сайт зараз не відкривається", "Лендінг або сайт під ключ"),
    ("Немає способу залишити заявку", "немає форми заявки", "Форма заявок з автоматичною передачею в CRM"),
    ("Немає форми заявки чи онлайн-чату", "немає онлайн-чату", "AI-чат-бот / онлайн-консультант на сайті"),
    ("Немає онлайн-запису", "немає онлайн-запису", "Онлайн-запис з SMS/Telegram-нагадуваннями"),
    ("Немає мобільної версії", "немає мобільної версії", "Адаптивний редизайн сайту"),
    ("Немає HTTPS", "немає захищеного з'єднання HTTPS", "Адаптивний редизайн сайту"),
    ("Не видно CRM", "заявки обробляються вручну", "Впровадження CRM і автоматизація обробки заявок"),
    ("Немає аналітики", "немає аналітики відвідувачів", "Налаштування аналітики (GA4, Meta Pixel) і звітів"),
    ("Повільне завантаження", "повільне завантаження", "Прискорення сайту"),
    ("давно не оновлювали", "застарілий дизайн і контент", "Адаптивний редизайн сайту"),
    ("meta description", "слабке SEO для Google", "SEO-оптимізація"),
]


def priority_for(score: int, lead: Lead) -> Priority:
    if lead.segment == "no_site":
        if lead.phone_type == "mobile" or lead.business.email:
            return "hot"  # reachable by SMS or email right away
        return "warm" if lead.phone_type in ("landline", "unknown") else "cold"
    if score < 45:
        return "hot"
    if score < 70:
        return "warm"
    return "cold"


def short_name(name: str, limit: int = 28) -> str:
    """'SILVERDENT – стоматологічний центр' -> 'SILVERDENT': keeps template SMS within 2 parts."""
    for sep in (" – ", " — ", " - ", " | ", ", ", " ("):
        name = name.split(sep)[0]
    name = name.strip()
    if len(name) > limit:
        name = name[:limit].rsplit(" ", 1)[0]
    return name


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:] if text and not text[:2].isupper() else text


def rule_based_evaluation(lead: Lead, agency: str, note: str = "") -> Evaluation:
    name = short_name(lead.business.name)
    if lead.segment == "no_site":
        social = " (є лише соцмережі)" if lead.business.socials else ""
        rating = f", рейтинг {lead.business.rating}" if lead.business.rating else ""
        return Evaluation(
            score=10,
            priority=priority_for(10, lead),
            summary=f"Бізнес є на картах{rating}, але без власного сайту{social}. Втрачає клієнтів, які шукають онлайн.",
            weaknesses=["Немає власного сайту", "Немає онлайн-запису чи форми заявки"],
            offers=["Лендінг або сайт під ключ", "Оформлення та ведення профілю Google Business", "Telegram-бот для запису та замовлень"],
            sms=f"{name}, вас знаходять на картах, але сайту немає. Зробимо сайт з онлайн-записом за 7 днів. Цікаво? {agency}",
            email_subject=f"Сайт для {name} за 7 днів",
            email_body=(
                f"Вітаю! Знайшли {name} на картах і помітили, що у вас немає власного сайту. "
                "Частина клієнтів шукає послуги в Google і обирає тих, у кого можна одразу подивитися ціни й записатися. "
                "Пропонуємо зробити простий сайт з онлайн-записом і оформити профіль Google Business. "
                f"Якщо цікаво, підкажу вартість і терміни. З повагою, {agency}"
            ),
            generated_by="rules",
            note=note,
        )

    audit = lead.audit
    assert audit is not None
    score = audit.tech_score or 0
    phrases, offers = [], []
    for keyword, phrase, offer in ISSUE_OFFERS:
        if any(keyword in issue for issue in audit.issues):
            phrases.append(phrase)
            if offer not in offers:
                offers.append(offer)
    top = phrases[0] if phrases else "є що покращити"
    return Evaluation(
        score=score,
        priority=priority_for(score, lead),
        summary=f"Технічна оцінка сайту {score}/100. Основні прогалини: {', '.join(phrases[:3]) or 'суттєвих немає'}.",
        weaknesses=audit.issues[:6],
        offers=offers[:3] or ["SEO-оптимізація"],
        sms=f"{name}, на вашому сайті {top}. Виправимо за тиждень. Обговоримо? {agency}"
        if not top.startswith("ваш сайт") else f"{name}, {top}. Відновимо або зробимо новий за тиждень. Обговоримо? {agency}",
        email_subject=f"{name}: 3 ідеї для сайту",
        email_body=(
            f"Вітаю! Ми переглянули сайт {name} і помітили: {'; '.join(phrases[:3]) or 'кілька дрібних недоліків'}. "
            f"Через це частина відвідувачів іде, не залишивши заявки. Можемо допомогти: {', '.join(_lower_first(o) for o in offers[:2]) or 'оптимізація сайту'}. "
            f"Готові показати, як це працює, за 15 хвилин. З повагою, {agency}"
        ),
        generated_by="rules",
        note=note,
    )


class Evaluator:
    def __init__(self, llm: CerebrasClient | None, agency: str):
        self.llm = llm
        self.agency = agency

    async def evaluate(self, lead: Lead) -> Evaluation:
        if not self.llm:
            return rule_based_evaluation(lead, self.agency)
        try:
            data = await self.llm.chat_json(SYSTEM_PROMPT, build_user_prompt(lead, self.agency))
            score = int(max(0, min(100, int(data.get("score", 0)))))
            return Evaluation(
                score=score,
                priority=priority_for(score, lead),
                summary=str(data.get("summary", "")).strip(),
                weaknesses=[str(x) for x in data.get("weaknesses", [])][:6],
                offers=[str(x) for x in data.get("offers", [])][:3],
                sms=str(data.get("sms", "")).strip(),
                email_subject=str(data.get("email_subject", "")).strip(),
                email_body=str(data.get("email_body", "")).strip(),
                generated_by="llm",
                model=self.llm.model,
            )
        except (LLMError, ValidationError, ValueError, TypeError, KeyError) as exc:
            log.warning("LLM evaluation failed for %s: %s", lead.business.name, exc)
            return rule_based_evaluation(lead, self.agency, note=f"ШІ недоступний, оцінка за правилами: {exc}"[:200])
