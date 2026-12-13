"""End-to-end API test with a fake data source and fake site audits: no network needed."""

import time

from fastapi.testclient import TestClient

from app.ai.evaluator import Evaluator
from app.config import Settings
from app.main import create_app
from app.models import Business, SiteAudit
from app.pipeline import PipelineDeps
from app.storage import Storage


class FakeSource:
    name = "fake"

    async def search(self, niche, city, limit):
        return [
            Business(id="a", source="fake", name="Клініка А", website="https://a.example", phone="0671112233"),
            Business(id="b", source="fake", name="Клініка Б", phone="0441112233"),
        ][:limit]


async def fake_audit(url: str, booking_relevant: bool) -> SiteAudit:
    return SiteAudit(url=url, final_url=url, ok=True, https=True, has_viewport=False,
                     tech_score=40, issues=["Немає мобільної версії (viewport)"])


def make_client(tmp_path):
    settings = Settings(_env_file=None, db_path=str(tmp_path / "t.db"), cerebras_api_key="")
    deps = PipelineDeps(source_factory=lambda name: FakeSource(), audit=fake_audit,
                        evaluator=Evaluator(None, "Тест"), storage=Storage(str(tmp_path / "t.db")))
    return TestClient(create_app(settings, deps))


def wait_done(client, run_id):
    for _ in range(50):
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] in ("done", "error"):
            return run
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_full_flow(tmp_path):
    with make_client(tmp_path) as client:
        meta = client.get("/api/meta").json()
        assert meta["llm"]["enabled"] is False and meta["sms"]["dry_run"] is True

        run_id = client.post("/api/runs", json={"niche": "dentist", "city": "Київ", "limit": 5}).json()["id"]
        run = wait_done(client, run_id)
        assert run["status"] == "done", run["error"]
        segments = {l["business"]["name"]: l["segment"] for l in run["leads"]}
        assert segments == {"Клініка А": "with_site", "Клініка Б": "no_site"}
        assert all(l["evaluation"]["sms"] for l in run["leads"])

        xlsx = client.get(f"/api/runs/{run_id}/export.xlsx")
        assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"

        sms = client.post(f"/api/runs/{run_id}/leads/a/sms", json={}).json()
        assert sms["status"] == "dry_run" and sms["payload"]["to"] == "+380671112233"
        landline = client.post(f"/api/runs/{run_id}/leads/b/sms", json={}).json()
        assert landline["status"] == "rejected"
        assert len(client.get(f"/api/runs/{run_id}").json()["leads"][0]["sms_log"]) == 1

        assert client.get("/api/runs").json()[0]["id"] == run_id


def test_validation(tmp_path):
    with make_client(tmp_path) as client:
        assert client.post("/api/runs", json={"niche": "unknown", "city": "Київ"}).status_code == 422
        assert client.post("/api/runs", json={"niche": "custom", "city": "Київ"}).status_code == 422
        assert client.post("/api/runs", json={"niche": "dentist", "city": "Київ", "source": "google"}).status_code == 422
        assert client.get("/api/runs/missing").status_code == 404
