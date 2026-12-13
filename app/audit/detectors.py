"""Deterministic detection of tools and site features from raw HTML.

Done without the LLM on purpose: substring checks are instant, free and never hallucinate.
The LLM later gets these facts and only interprets them.
"""

import re
from dataclasses import dataclass

from bs4 import BeautifulSoup


@dataclass(frozen=True)
class Signature:
    name: str
    category: str
    patterns: tuple[str, ...]


CATEGORY_LABELS = {
    "crm": "CRM",
    "chat": "Онлайн-чат",
    "messenger": "Месенджери",
    "callback": "Зворотний дзвінок / телефонія",
    "booking": "Онлайн-запис",
    "analytics": "Аналітика",
    "payments": "Онлайн-оплата",
    "email_marketing": "Email-розсилки",
    "reviews": "Віджет відгуків",
    "platform": "Платформа сайту",
}

# Patterns are matched against lower-cased HTML. Keep them specific: "intercom" alone
# would also match a page about door intercoms.
SIGNATURES: tuple[Signature, ...] = (
    # CRM
    Signature("HubSpot", "crm", ("js.hs-scripts.com", "js.hsforms.net", "hs-analytics.net")),
    Signature("Salesforce", "crm", ("salesforce.com", "pardot.com")),
    Signature("Zoho CRM", "crm", ("zohopublic", "crm.zoho")),
    Signature("Bitrix24", "crm", ("bitrix24",)),
    Signature("Kommo (amoCRM)", "crm", ("amocrm", "kommo.com")),
    Signature("KeyCRM", "crm", ("keycrm",)),
    Signature("SalesDrive", "crm", ("salesdrive",)),
    Signature("Pipedrive", "crm", ("pipedrive", "leadbooster")),
    Signature("Uspacy", "crm", ("uspacy",)),
    Signature("NetHunt", "crm", ("nethunt",)),
    # Live chat
    Signature("JivoChat", "chat", ("jivosite", "code.jivo", "jivo.chat")),
    Signature("Tawk.to", "chat", ("embed.tawk.to",)),
    Signature("Tidio", "chat", ("code.tidio.co",)),
    Signature("Intercom", "chat", ("widget.intercom.io", "js.intercomcdn.com")),
    Signature("Crisp", "chat", ("client.crisp.chat",)),
    Signature("LiveChat", "chat", ("cdn.livechatinc.com",)),
    Signature("HelpCrunch", "chat", ("helpcrunch",)),
    Signature("Chatra", "chat", ("call.chatra.io",)),
    Signature("Smartsupp", "chat", ("smartsuppchat", "smartsupp.com")),
    Signature("Zoho SalesIQ", "chat", ("salesiq.zoho",)),
    Signature("Facebook Messenger chat", "chat", ("customerchat",)),
    # Messenger links
    Signature("Telegram", "messenger", ("t.me/", "telegram.me/")),
    Signature("Viber", "messenger", ("viber://",)),
    Signature("WhatsApp", "messenger", ("wa.me/", "api.whatsapp.com")),
    # Callback widgets and call tracking
    Signature("Binotel", "callback", ("binotel",)),
    Signature("Ringostat", "callback", ("ringostat",)),
    Signature("Callback-віджет", "callback", ("зворотний дзвінок", "передзвоніть мені", "замовити дзвінок", "обратный звонок")),
    # Online booking
    Signature("Altegio", "booking", ("altegio", "yclients")),
    Signature("EasyWeek", "booking", ("easyweek",)),
    Signature("Dikidi", "booking", ("dikidi",)),
    Signature("Booksy", "booking", ("booksy.com",)),
    Signature("Fresha", "booking", ("fresha.com",)),
    Signature("Calendly", "booking", ("calendly.com",)),
    Signature("Helsi", "booking", ("helsi.me",)),
    Signature("Cleverbox", "booking", ("cleverbox",)),
    Signature("Кнопка онлайн-запису", "booking", ("онлайн-запис", "записатися онлайн", "онлайн запис", "book online", "записаться онлайн")),
    # Analytics
    Signature("Google Analytics 4", "analytics", ("gtag/js?id=g-",)),
    Signature("Google Analytics (Universal)", "analytics", ("google-analytics.com/analytics.js", "gtag/js?id=ua-")),
    Signature("Google Tag Manager", "analytics", ("googletagmanager.com/gtm.js", "googletagmanager.com/ns.html")),
    Signature("Meta Pixel", "analytics", ("fbevents.js",)),
    Signature("Hotjar", "analytics", ("static.hotjar.com",)),
    Signature("Microsoft Clarity", "analytics", ("clarity.ms/tag",)),
    Signature("TikTok Pixel", "analytics", ("analytics.tiktok.com",)),
    # Payments
    Signature("LiqPay", "payments", ("liqpay",)),
    Signature("WayForPay", "payments", ("wayforpay",)),
    Signature("Fondy", "payments", ("fondy.eu", "pay.fondy")),
    Signature("monobank (plata)", "payments", ("pay.mbnk.biz", "monobank.ua/api", "plata by mono")),
    Signature("Portmone", "payments", ("portmone",)),
    Signature("Stripe", "payments", ("js.stripe.com",)),
    # Email marketing
    Signature("SendPulse", "email_marketing", ("sendpulse",)),
    Signature("eSputnik", "email_marketing", ("esputnik",)),
    Signature("Mailchimp", "email_marketing", ("list-manage.com", "chimpstatic.com")),
    Signature("Klaviyo", "email_marketing", ("klaviyo",)),
    Signature("UniSender", "email_marketing", ("unisender",)),
    # Review widgets
    Signature("Elfsight", "reviews", ("elfsight",)),
    Signature("Trustindex", "reviews", ("trustindex",)),
    # Platform
    Signature("WordPress", "platform", ("wp-content/", "wp-includes/")),
    Signature("Wix", "platform", ("wixstatic.com", "static.parastorage.com")),
    Signature("Tilda", "platform", ("tildacdn", "tilda.ws")),
    Signature("Shopify", "platform", ("cdn.shopify.com",)),
    Signature("Horoshop", "platform", ("horoshop",)),
    Signature("Prom.ua", "platform", ("prom.ua/", "images.prom.ua")),
    Signature("Weblium", "platform", ("weblium",)),
    Signature("Webflow", "platform", ("webflow.com", "website-files.com")),
    Signature("Squarespace", "platform", ("squarespace.com",)),
    Signature("OpenCart", "platform", ("catalog/view/theme", "index.php?route=")),
    Signature("Joomla", "platform", ("/media/jui/", "/components/com_")),
    Signature("Drupal", "platform", ("drupal.settings", "/sites/default/files")),
    Signature("1C-Bitrix", "platform", ("/bitrix/js/", "/bitrix/templates/")),
    Signature("Next.js", "platform", ("/_next/static",)),
)

FORM_BUILDER_MARKERS = ("wpcf7", "wpforms", "gform_", "elementor-form", "t-form", "hs-form", "ninja-forms", "fluentform")
CONTACT_FIELD_RE = re.compile(r"phone|tel|email|e-mail|mail|телефон|ім.я|name|message|повідомлення", re.I)
COPYRIGHT_RE = re.compile(r"(?:©|&copy;|copyright)\s*(?:[^0-9<]{0,40})?((?:19|20)\d{2})(?:\s*[-–—]\s*((?:19|20)\d{2}))?", re.I)
EMAIL_RE = re.compile(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,10}", re.I)
UA_PHONE_RE = re.compile(r"(?:\+?38)?\s?\(?0\d{2}\)?[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}")
SOCIAL_HOSTS = {
    "facebook": "facebook.com/",
    "instagram": "instagram.com/",
    "tiktok": "tiktok.com/@",
    "youtube": "youtube.com/",
    "linkedin": "linkedin.com/",
    "telegram": "t.me/",
}
CONTACT_LINK_RE = re.compile(r"contact|kontakt|контакт|зв.язок|svyaz", re.I)


def detect_tools(html_lower: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for sig in SIGNATURES:
        if any(p in html_lower for p in sig.patterns):
            found.setdefault(sig.category, []).append(sig.name)
    return found


def has_contact_form(soup: BeautifulSoup, html_lower: str) -> bool:
    if any(marker in html_lower for marker in FORM_BUILDER_MARKERS):
        return True
    for form in soup.find_all("form"):
        if form.get("role") == "search":
            continue
        fields = form.find_all(["input", "textarea", "select"])
        visible = [f for f in fields if (f.get("type") or "text").lower() not in ("hidden", "submit", "button", "search")]
        if form.find("textarea"):
            return True
        if any(f.get("type", "").lower() in ("tel", "email") for f in visible):
            return True
        names = " ".join(f"{f.get('name', '')} {f.get('placeholder', '')} {f.get('id', '')}" for f in visible)
        if len(visible) >= 2 and CONTACT_FIELD_RE.search(names):
            return True
    return False


def copyright_year(html: str) -> int | None:
    years = []
    for match in COPYRIGHT_RE.finditer(html):
        years += [int(y) for y in match.groups() if y]
    return max(years) if years else None


def extract_socials(soup: BeautifulSoup) -> dict[str, str]:
    socials: dict[str, str] = {}
    for a in soup.find_all("a", href=True):
        href = a["href"]
        lower = href.lower()
        for network, host in SOCIAL_HOSTS.items():
            if network not in socials and host in lower and "sharer" not in lower and "share?" not in lower:
                socials[network] = href
    return socials


def find_contact_page(soup: BeautifulSoup) -> str | None:
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href.startswith(("mailto:", "tel:", "#", "javascript:")):
            continue
        if CONTACT_LINK_RE.search(href) or CONTACT_LINK_RE.search(a.get_text(" ", strip=True)[:40]):
            return href
    return None


def visible_text(soup: BeautifulSoup, limit: int = 1500) -> str:
    body = soup.body or soup
    for tag in body.find_all(["script", "style", "noscript", "svg", "iframe"]):
        tag.decompose()
    text = re.sub(r"\s+", " ", body.get_text(" ", strip=True))
    return text[:limit]
