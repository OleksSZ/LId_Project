"""Turns fetched pages into a SiteAudit and a rule-based technical score."""

import asyncio
import datetime
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from app.audit import detectors
from app.audit.fetcher import FetchResult, PageFetcher
from app.models import SiteAudit

# Domains that are not the business's own site: a profile there means "no real website".
NOT_OWN_SITE = (
    "instagram.com", "facebook.com", "fb.com", "t.me", "telegram.me", "linktr.ee", "taplink",
    "tiktok.com", "youtube.com", "google.com", "goo.gl", "g.page", "olx.ua", "viber.com",
    "wa.me", "linkedin.com", "maps.app.goo.gl",
)


def is_own_site(url: str) -> bool:
    host = urlparse(url).netloc.lower().removeprefix("www.")
    return bool(host) and not any(host == d or host.endswith("." + d) for d in NOT_OWN_SITE)


def parse_page(page: FetchResult, extra_html: str = "") -> SiteAudit:
    """CPU-bound part (HTML parsing). Run it in a worker thread, not on the event loop."""
    audit = SiteAudit(
        url=page.url,
        final_url=page.final_url,
        status_code=page.status_code,
        load_time_ms=page.elapsed_ms,
        page_kb=round(page.size_bytes / 1024) if page.size_bytes else None,
        truncated=page.truncated,
        ssl_valid=page.ssl_valid,
        https=page.final_url.startswith("https://"),
    )
    if not page.ok:
        audit.error = page.error or f"HTTP {page.status_code}"
        return audit
    audit.ok = True
    html = page.html + extra_html
    lower = html.lower()
    soup = BeautifulSoup(page.html, "lxml")
    full_soup = BeautifulSoup(html, "lxml") if extra_html else soup

    audit.title = (soup.title.get_text(strip=True) if soup.title else "")[:200]
    desc = soup.find("meta", attrs={"name": lambda v: v and v.lower() == "description"})
    audit.meta_description = (desc.get("content", "") if desc else "").strip()[:300]
    h1 = soup.find("h1")
    audit.h1 = h1.get_text(" ", strip=True)[:200] if h1 else ""
    audit.lang = (soup.html.get("lang", "") if soup.html else "")[:10]
    audit.has_viewport = soup.find("meta", attrs={"name": lambda v: v and v.lower() == "viewport"}) is not None
    audit.has_schema = "application/ld+json" in lower or "schema.org/" in lower
    audit.has_open_graph = 'property="og:' in lower or "property='og:" in lower
    audit.copyright_year = detectors.copyright_year(html)
    audit.tools = detectors.detect_tools(lower)
    audit.has_contact_form = detectors.has_contact_form(full_soup, lower)
    audit.has_click_to_call = 'href="tel:' in lower or "href='tel:" in lower
    audit.socials_found = detectors.extract_socials(full_soup)
    audit.emails_found = sorted({e for e in detectors.EMAIL_RE.findall(html)
                                 if not e.lower().endswith((".png", ".jpg", ".webp", ".svg", ".gif"))})[:5]
    audit.phones_found = sorted({p.strip() for p in detectors.UA_PHONE_RE.findall(full_soup.get_text(" "))})[:5]
    audit.text_excerpt = detectors.visible_text(soup)
    return audit


def score_audit(audit: SiteAudit, booking_relevant: bool, today: datetime.date | None = None) -> None:
    """Rule-based 0-100 'digital maturity' score. Fills audit.tech_score and audit.issues (Ukrainian)."""
    if not audit.ok:
        audit.tech_score = 0
        audit.issues = [f"Сайт не відкривається ({audit.error})"]
        return
    year = (today or datetime.date.today()).year
    score = 100
    issues: list[str] = []

    def penalty(points: int, text: str) -> None:
        nonlocal score
        score -= points
        issues.append(text)

    tools = audit.tools
    if not audit.https:
        penalty(15, "Немає HTTPS: браузер показує «Не захищено»")
    elif audit.ssl_valid is False:
        penalty(10, "Недійсний SSL-сертифікат")
    if not audit.has_viewport:
        penalty(15, "Немає мобільної версії (viewport)")
    has_chat = bool(tools.get("chat"))
    if not audit.has_contact_form and not has_chat and not tools.get("messenger"):
        penalty(15, "Немає способу залишити заявку: ні форми, ні чату, ні месенджерів")
    elif not audit.has_contact_form and not has_chat:
        penalty(6, "Немає форми заявки чи онлайн-чату")
    if not tools.get("analytics"):
        penalty(10, "Немає аналітики: невідомо, звідки приходять клієнти")
    if not tools.get("crm"):
        penalty(5, "Не видно CRM: заявки, ймовірно, обробляються вручну")
    if booking_relevant and not tools.get("booking"):
        penalty(8, "Немає онлайн-запису")
    if not audit.title:
        penalty(5, "Немає тегу title")
    if not audit.meta_description:
        penalty(5, "Немає meta description")
    if not audit.h1:
        penalty(3, "Немає заголовка H1")
    if not audit.has_schema:
        penalty(3, "Немає мікророзмітки schema.org")
    if audit.has_sitemap is False:
        penalty(3, "Немає sitemap.xml")
    if audit.copyright_year and audit.copyright_year <= year - 2:
        penalty(10, f"Сайт давно не оновлювали (© {audit.copyright_year})")
    if audit.load_time_ms and audit.load_time_ms > 4000:
        penalty(10, f"Повільне завантаження ({audit.load_time_ms / 1000:.1f} с)")
    elif audit.load_time_ms and audit.load_time_ms > 2500:
        penalty(5, f"Завантаження вище норми ({audit.load_time_ms / 1000:.1f} с)")
    if audit.truncated:
        penalty(5, "Дуже важка сторінка (понад 1,5 МБ HTML)")
    if not audit.has_click_to_call:
        penalty(3, "Номер телефону не клікабельний на мобільних")
    audit.tech_score = max(0, min(100, score))
    audit.issues = issues


class SiteAnalyzer:
    def __init__(self, fetcher: PageFetcher):
        self.fetcher = fetcher

    async def audit(self, url: str, booking_relevant: bool) -> SiteAudit:
        page = await self.fetcher.fetch(url)
        extra_html = ""
        pages = [page.final_url or url]
        if page.ok:
            # One extra request at most: the contacts page is where forms and chats usually live.
            contact_href = await asyncio.to_thread(self._contact_link, page.html)
            if contact_href:
                contact_url = urljoin(page.final_url, contact_href)
                if urlparse(contact_url).netloc == urlparse(page.final_url).netloc and contact_url != page.final_url:
                    contact = await self.fetcher.fetch(contact_url, max_bytes=600_000)
                    if contact.ok:
                        extra_html = contact.html
                        pages.append(contact_url)
        audit = await asyncio.to_thread(parse_page, page, extra_html)
        audit.pages_checked = pages
        if audit.ok:
            audit.has_sitemap = await self._has_sitemap(page.final_url)
        score_audit(audit, booking_relevant)
        return audit

    @staticmethod
    def _contact_link(html: str) -> str | None:
        return detectors.find_contact_page(BeautifulSoup(html, "lxml"))

    async def _has_sitemap(self, base_url: str) -> bool | None:
        parsed = urlparse(base_url)
        result = await self.fetcher.fetch(f"{parsed.scheme}://{parsed.netloc}/sitemap.xml", max_bytes=4096)
        if result.error and not result.status_code:
            return None
        return result.ok and ("<urlset" in result.html or "<sitemapindex" in result.html)
