"""The lead pipeline: search businesses -> split by website -> audit sites -> evaluate -> store.

Each lead goes through audit and evaluation on its own, bounded by two semaphores (HTTP and LLM),
so results show up in the UI as soon as each one is ready and memory stays flat.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Awaitable, Callable
from urllib.parse import urlparse

from app.ai.evaluator import Evaluator
from app.audit.analyzer import is_own_site
from app.models import Lead, Run, SiteAudit, utcnow
from app.niches import Niche, resolve_niche
from app.outreach.sms import normalize_ua_phone
from app.sources.base import BusinessSource, SourceError
from app.storage import Storage

log = logging.getLogger(__name__)

AuditFn = Callable[[str, bool], Awaitable[SiteAudit]]


@dataclass
class PipelineDeps:
    source_factory: Callable[[str], BusinessSource]
    audit: AuditFn
    evaluator: Evaluator
    storage: Storage
    http_concurrency: int = 8


def build_leads(businesses) -> list[Lead]:
    leads: list[Lead] = []
    seen_domains: set[str] = set()
    for b in businesses:
        phone_e164, phone_type = normalize_ua_phone(b.phone)
        if b.website and is_own_site(b.website):
            domain = urlparse(b.website).netloc.lower().removeprefix("www.")
            note = ""
            if domain in seen_domains:
                # Chains share one site: audit it once, the rest are marked as branches.
                note = "Філія мережі: сайт спільний з іншим записом"
            seen_domains.add(domain)
            leads.append(Lead(id=b.id, business=b, segment="with_site", segment_note=note,
                              phone_e164=phone_e164, phone_type=phone_type))
        else:
            note = ""
            if b.website:
                note = f"Замість сайту вказано сторінку: {b.website}"
                host = urlparse(b.website).netloc.lower().removeprefix("www.")
                b.socials.setdefault(host.split(".")[0], b.website)
                b.website = ""
            elif b.socials:
                note = "Є лише соцмережі: " + ", ".join(b.socials)
            leads.append(Lead(id=b.id, business=b, segment="no_site", segment_note=note,
                              phone_e164=phone_e164, phone_type=phone_type))
    return leads


class Pipeline:
    def __init__(self, deps: PipelineDeps):
        self.deps = deps
        self._last_save = 0.0
        self._audits: dict[str, asyncio.Task] = {}

    def _save(self, run: Run, force: bool = False) -> None:
        # Throttle writes: a progress save every couple of seconds is plenty for polling clients.
        now = time.monotonic()
        if force or now - self._last_save > 2:
            self.deps.storage.save_run(run)
            self._last_save = now

    async def execute(self, run: Run) -> Run:
        run.status = "running"
        try:
            niche = resolve_niche(run.params.niche, run.params.custom_query)
            run.stage = "Пошук бізнесів"
            run.add_log(f"Шукаю «{niche.label}» у місті {run.params.city} (джерело: {run.params.source})")
            self._save(run, force=True)
            source = self.deps.source_factory(run.params.source)
            businesses = await source.search(niche, run.params.city, run.params.limit)
            if not businesses:
                raise SourceError("Нічого не знайдено. Спробуйте іншу нішу, місто або джерело.")
            run.leads = build_leads(businesses)
            run.total = len(run.leads)
            with_site = sum(1 for l in run.leads if l.segment == "with_site")
            run.add_log(f"Знайдено {run.total}: з сайтом {with_site}, без сайту {run.total - with_site}")
            run.stage = "Аналіз сайтів і оцінка ШІ"
            self._save(run, force=True)

            http_sem = asyncio.Semaphore(self.deps.http_concurrency)
            await asyncio.gather(*(self._process(run, lead, niche, http_sem) for lead in run.leads))

            run.status = "done"
            run.stage = "Готово"
            llm_count = sum(1 for l in run.leads if l.evaluation and l.evaluation.generated_by == "llm")
            run.llm_used = llm_count > 0
            run.add_log(f"Готово. Оцінено ШІ: {llm_count} з {run.total}")
        except (SourceError, ValueError) as exc:
            run.status, run.error, run.stage = "error", str(exc), "Помилка"
            run.add_log(f"Помилка: {exc}")
        except Exception as exc:  # last-resort guard so a run never stays 'running' forever
            log.exception("Run %s crashed", run.id)
            run.status, run.error, run.stage = "error", f"Внутрішня помилка: {type(exc).__name__}: {exc}", "Помилка"
        run.finished_at = utcnow()
        self._save(run, force=True)
        return run

    async def _audit(self, url: str, booking_relevant: bool, http_sem: asyncio.Semaphore) -> SiteAudit:
        async with http_sem:
            return await self.deps.audit(url, booking_relevant)

    async def _process(self, run: Run, lead: Lead, niche: Niche, http_sem: asyncio.Semaphore) -> None:
        try:
            if lead.segment == "with_site":
                lead.status = "auditing"
                domain = urlparse(lead.business.website).netloc.lower().removeprefix("www.")
                if domain not in self._audits:
                    self._audits[domain] = asyncio.create_task(
                        self._audit(lead.business.website, niche.booking_relevant, http_sem))
                lead.audit = (await self._audits[domain]).model_copy(deep=True)
                if lead.audit.ok and not lead.business.email and lead.audit.emails_found:
                    lead.business.email = lead.audit.emails_found[0]
                if not lead.phone_e164 and lead.audit.phones_found:
                    lead.business.phone = lead.audit.phones_found[0]
                    lead.phone_e164, lead.phone_type = normalize_ua_phone(lead.business.phone)
            lead.status = "evaluating"
            lead.evaluation = await self.deps.evaluator.evaluate(lead)
            if lead.evaluation.generated_by == "llm":
                run.model = lead.evaluation.model
            lead.status = "done"
        except Exception as exc:
            log.exception("Lead %s failed", lead.business.name)
            lead.status, lead.error = "error", f"{type(exc).__name__}: {exc}"[:300]
        run.processed += 1
        self._save(run)
