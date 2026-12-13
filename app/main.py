"""FastAPI application: REST API + static single-page frontend."""

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.ai.evaluator import Evaluator
from app.ai.llm import CerebrasClient
from app.audit.analyzer import SiteAnalyzer
from app.audit.fetcher import PageFetcher
from app.config import Settings, get_settings
from app.export.xlsx import export_run
from app.models import Run, RunParams, SmsLogEntry
from app.niches import CUSTOM_KEY, NICHES
from app.outreach.sms import TelnyxSmsSender, sms_segments
from app.pipeline import Pipeline, PipelineDeps
from app.sources.google_places import GooglePlacesSource
from app.sources.osm import OverpassSource
from app.storage import Storage

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("leadgen")
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


class AppState:
    """Everything long-lived: one HTTP client pool, one DB connection, the running runs."""

    def __init__(self, settings: Settings, deps: PipelineDeps | None = None):
        self.settings = settings
        self.storage = deps.storage if deps else Storage(settings.db_path)
        self.api_client = httpx.AsyncClient(timeout=30)
        self.fetcher = PageFetcher(settings.http_timeout, settings.max_page_bytes, settings.user_agent,
                                   max_connections=settings.http_concurrency * 2)
        self.llm = (CerebrasClient(settings.cerebras_api_key, settings.cerebras_model, settings.cerebras_base_url,
                                   settings.llm_timeout, settings.llm_concurrency)
                    if settings.cerebras_api_key else None)
        self.sms = TelnyxSmsSender(settings.sms_from_number, settings.telnyx_api_key, settings.sms_dry_run)
        self.active: dict[str, Run] = {}
        self.tasks: set[asyncio.Task] = set()
        analyzer = SiteAnalyzer(self.fetcher)
        self.deps = deps or PipelineDeps(
            source_factory=self.make_source,
            audit=analyzer.audit,
            evaluator=Evaluator(self.llm, settings.agency_name),
            storage=self.storage,
            http_concurrency=settings.http_concurrency,
        )

    def make_source(self, name: str):
        ttl = self.settings.cache_ttl_hours * 3600
        if name == "google":
            return GooglePlacesSource(self.api_client, self.storage, self.settings.google_places_api_key, ttl)
        return OverpassSource(self.api_client, self.storage, self.settings.overpass_urls,
                              self.settings.nominatim_url, ttl, self.settings.api_user_agent)

    async def close(self) -> None:
        for task in self.tasks:
            task.cancel()
        await self.api_client.aclose()
        await self.fetcher.close()
        if self.llm:
            await self.llm.close()
        self.storage.close()


def create_app(settings: Settings | None = None, deps: PipelineDeps | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        state = AppState(settings, deps)
        interrupted = state.storage.mark_interrupted()
        if interrupted:
            log.info("Marked %s interrupted runs as failed", interrupted)
        log.info("LLM: %s | Google Places: %s", "Cerebras" if state.llm else "off (rules)",
                 "on" if settings.google_places_api_key else "off")
        app.state.s = state
        yield
        await state.close()

    app = FastAPI(title="LeadScope", version="1.0.0", lifespan=lifespan)

    def state_of(request: Request) -> AppState:
        return request.app.state.s

    def find_run(state: AppState, run_id: str) -> Run:
        run = state.active.get(run_id) or state.storage.get_run(run_id)
        if not run:
            raise HTTPException(404, "Запуск не знайдено")
        return run

    @app.get("/api/meta")
    async def meta(request: Request):
        state = state_of(request)
        return {
            "niches": [{"key": n.key, "label": n.label} for n in NICHES.values()] + [{"key": CUSTOM_KEY, "label": "Інше (свій запит)"}],
            "sources": [
                {"key": "osm", "label": "OpenStreetMap", "available": True},
                {"key": "google", "label": "Google Places", "available": bool(settings.google_places_api_key)},
            ],
            "llm": {"enabled": state.llm is not None, "provider": "Cerebras",
                    "model": state.llm.model if state.llm else None},
            "sms": {"provider": "Telnyx", "dry_run": state.sms.dry_run},
            "agency": settings.agency_name,
        }

    @app.post("/api/runs", status_code=202)
    async def create_run(params: RunParams, request: Request):
        state = state_of(request)
        if params.niche not in NICHES and params.niche != CUSTOM_KEY:
            raise HTTPException(422, "Невідома ніша")
        if params.niche == CUSTOM_KEY and not params.custom_query.strip():
            raise HTTPException(422, "Вкажіть власний запит")
        if params.source == "google" and not settings.google_places_api_key:
            raise HTTPException(422, "Google Places недоступний: не задано GOOGLE_PLACES_API_KEY")
        if sum(1 for r in state.active.values() if r.status in ("queued", "running")) >= 2:
            raise HTTPException(429, "Уже виконуються 2 запуски, зачекайте")
        run = Run(id=uuid.uuid4().hex[:12], params=params)
        state.active[run.id] = run
        state.storage.save_run(run)

        async def worker():
            try:
                await Pipeline(state.deps).execute(run)
            finally:
                state.active.pop(run.id, None)

        task = asyncio.create_task(worker())
        state.tasks.add(task)
        task.add_done_callback(state.tasks.discard)
        return {"id": run.id}

    @app.get("/api/runs")
    async def list_runs(request: Request):
        state = state_of(request)
        runs = {r.id: r for r in state.storage.list_runs()}
        runs.update(state.active)
        items = sorted(runs.values(), key=lambda r: r.created_at, reverse=True)[:30]
        return [
            {"id": r.id, "niche": r.params.niche, "custom_query": r.params.custom_query, "city": r.params.city,
             "status": r.status, "total": r.total, "created_at": r.created_at,
             "hot": sum(1 for l in r.leads if l.evaluation and l.evaluation.priority == "hot")}
            for r in items
        ]

    @app.get("/api/runs/{run_id}")
    async def get_run(run_id: str, request: Request):
        return find_run(state_of(request), run_id)

    @app.get("/api/runs/{run_id}/export.xlsx")
    async def export(run_id: str, request: Request):
        run = find_run(state_of(request), run_id)
        content = await asyncio.to_thread(export_run, run)
        filename = f"leads_{run.params.niche}_{run.id}.xlsx"
        return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    class SmsRequest(BaseModel):
        text: str | None = None

    @app.post("/api/runs/{run_id}/leads/{lead_id}/sms")
    async def send_sms(run_id: str, lead_id: str, body: SmsRequest, request: Request):
        state = state_of(request)
        run = find_run(state, run_id)
        lead = next((l for l in run.leads if l.id == lead_id), None)
        if not lead:
            raise HTTPException(404, "Лід не знайдено")
        text = (body.text or (lead.evaluation.sms if lead.evaluation else "")).strip()
        if not text:
            raise HTTPException(422, "Порожній текст SMS")
        if not (lead.phone_e164 or lead.business.phone):
            raise HTTPException(422, "У ліда немає номера телефону")
        result = await state.sms.send(lead.phone_e164 or lead.business.phone, text)
        lead.sms_log.append(SmsLogEntry(to=result.to, text=text, status=result.status,
                                        provider=result.provider, payload=result.payload))
        if run.id not in state.active:
            state.storage.save_run(run)
        return result

    @app.get("/api/sms/segments")
    async def segments(text: str = ""):
        count, encoding = sms_segments(text)
        return {"length": len(text), "segments": count, "encoding": encoding}

    @app.get("/healthz")
    async def health():
        return {"ok": True}

    @app.get("/")
    async def index():
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


app = create_app()
