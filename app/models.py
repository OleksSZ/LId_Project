"""Data models shared by the pipeline, the API and the exporter."""

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

Priority = Literal["hot", "warm", "cold"]
Segment = Literal["with_site", "no_site"]


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Business(BaseModel):
    id: str
    source: str
    name: str
    category: str = ""
    address: str = ""
    phone: str = ""
    email: str = ""
    website: str = ""
    rating: float | None = None
    reviews_count: int | None = None
    reviews: list[str] = []
    maps_url: str = ""
    socials: dict[str, str] = {}
    lat: float | None = None
    lon: float | None = None


class SiteAudit(BaseModel):
    url: str
    final_url: str = ""
    ok: bool = False
    error: str = ""
    status_code: int | None = None
    https: bool = False
    ssl_valid: bool | None = None
    load_time_ms: int | None = None
    page_kb: int | None = None
    truncated: bool = False
    title: str = ""
    meta_description: str = ""
    h1: str = ""
    lang: str = ""
    has_viewport: bool = False
    has_schema: bool = False
    has_open_graph: bool = False
    has_sitemap: bool | None = None
    copyright_year: int | None = None
    has_contact_form: bool = False
    has_click_to_call: bool = False
    pages_checked: list[str] = []
    # category -> detected tool names, e.g. {"crm": ["Bitrix24"], "chat": ["JivoChat"]}
    tools: dict[str, list[str]] = {}
    emails_found: list[str] = []
    phones_found: list[str] = []
    socials_found: dict[str, str] = {}
    text_excerpt: str = ""
    tech_score: int | None = None
    issues: list[str] = []


class Evaluation(BaseModel):
    score: int = Field(ge=0, le=100)
    priority: Priority
    summary: str
    weaknesses: list[str] = []
    offers: list[str] = []
    sms: str = ""
    email_subject: str = ""
    email_body: str = ""
    generated_by: Literal["llm", "rules"] = "rules"
    model: str = ""
    note: str = ""


class SmsLogEntry(BaseModel):
    at: str = Field(default_factory=utcnow)
    to: str
    text: str
    status: str
    provider: str
    payload: dict = {}


class Lead(BaseModel):
    id: str
    business: Business
    segment: Segment
    segment_note: str = ""
    status: Literal["pending", "auditing", "evaluating", "done", "error"] = "pending"
    phone_e164: str = ""
    phone_type: Literal["mobile", "landline", "unknown", "none"] = "none"
    audit: SiteAudit | None = None
    evaluation: Evaluation | None = None
    error: str = ""
    sms_log: list[SmsLogEntry] = []


class RunParams(BaseModel):
    niche: str
    city: str = Field(min_length=2, max_length=80)
    limit: int = Field(default=25, ge=1, le=150)
    source: Literal["osm", "google"] = "osm"
    custom_query: str = Field(default="", max_length=120)


class Run(BaseModel):
    id: str
    params: RunParams
    status: Literal["queued", "running", "done", "error"] = "queued"
    stage: str = "У черзі"
    total: int = 0
    processed: int = 0
    created_at: str = Field(default_factory=utcnow)
    finished_at: str | None = None
    error: str = ""
    llm_used: bool = False
    model: str = ""
    log: list[str] = []
    leads: list[Lead] = []

    def add_log(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log.append(f"{stamp} {message}")
        del self.log[:-200]
