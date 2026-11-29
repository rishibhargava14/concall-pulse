"""End-to-end test of stages 2-4 with a fake LLM and a fake exchange (no network)."""
import asyncio
import json
from dataclasses import replace
from datetime import date

from fastapi.testclient import TestClient

from app.config import Settings
from app.ingest.source import Source
from app.ingest.types import Announcement
from app.main import create_app
from app.models import Summary
from tests.conftest import build_pdf


class FakeLLM:
    model = "fake-model"

    def __init__(self):
        self.calls = 0

    async def aclose(self):
        pass

    async def json_chat(self, system, user, *, max_tokens=4096):
        self.calls += 1
        if "Verified facts" in user:
            return {"tldr": ["Revenue was Rs. 1,200 crore, up 12%.", "Margins of 18.5% reported."],
                    "tone": {"label": "positive", "score": 0.4, "rationale": "Confident on growth."}}
        return {
            "key_metrics": [
                {"metric": "Revenue", "value": "Rs. 1,200 crore", "context": "up 12% YoY",
                 "evidence": "Revenue for the quarter was Rs. 1,200 crore, up 12% year on year", "importance": 5},
                {"metric": "Net profit", "value": "Rs. 999 crore", "context": "",
                 "evidence": "Net profit was Rs. 999 crore for the quarter overall", "importance": 5},  # hallucinated
            ],
            "guidance": [{"text": "Capex of Rs. 300 crore guided for FY26",
                          "evidence": "we have guided capex of Rs. 300 crore for FY26", "importance": 4}],
        }


class FakeSource(Source):
    name = "NSE"

    def __init__(self):
        pass

    async def fetch(self, company, start, end):
        return []

    async def download(self, urls):
        return build_pdf()

    async def aclose(self):
        pass


def settings(tmp_path) -> Settings:
    from app.config import get_settings
    return replace(get_settings(), data_dir=tmp_path, llm_api_key="x", chunk_chars=100_000)


def announcement(source_id="1", source="NSE"):
    return Announcement(source, source_id, "TCS", "532540", "Tata Consultancy", "Transcript of Q1 FY26 earnings call",
                        "Transcript", "Analyst meet", ("https://example.com/t.pdf",), None)


def test_pipeline_dedupes_and_streams(tmp_path):
    app = create_app(settings(tmp_path), run_pipeline=False)
    with TestClient(app) as client:
        rt = app.state.runtime
        rt.llm = FakeLLM()
        rt.summarizer.llm = rt.llm
        rt.sources = {"NSE": FakeSource(), "BSE": FakeSource()}
        rt.processor.sources = rt.sources

        with client.websocket_connect("/ws?types=summary.created,filing.duplicate") as ws:
            assert ws.receive_json()["type"] == "hello"
            for a in (announcement("1", "NSE"), announcement("9", "BSE")):
                rt.store.add_filing(a, "transcript", "queued")
            asyncio.run(rt.processor.process("NSE:1"))
            asyncio.run(rt.processor.process("BSE:9"))

            evt = ws.receive_json()
            assert evt["type"] == "summary.created" and evt["symbol"] == "TCS"
            assert evt["data"]["quarter"] == "Q1 FY26"
            assert evt["data"]["call_date"] == "2025-07-24"
            assert ws.receive_json()["type"] == "filing.duplicate"

        s = Summary.model_validate(client.get("/api/summaries/NSE:1").json())
        assert [m.metric for m in s.key_metrics] == ["Revenue"]          # hallucinated metric dropped
        assert s.quality.facts_dropped == 1 and s.tone.label == "positive"
        assert {r.exchange for r in s.sources} == {"NSE", "BSE"}          # cross-exchange duplicate merged
        assert rt.store.get_filing("BSE:9")["status"] == "duplicate"
        assert "## Key numbers" in client.get("/api/summaries/NSE:1/markdown").text
        assert client.get("/api/summaries/missing").status_code == 404
        comp = {c["symbol"]: c for c in client.get("/api/companies").json()}
        assert comp["TCS"]["summaries"] == 1 and comp["HDFCBANK"]["summaries"] == 0

        with client.websocket_connect("/ws?symbols=TCS&replay=5") as ws:   # late subscriber gets history
            ws.receive_json()
            assert ws.receive_json()["replay"] is True


def test_failed_download_is_recorded_not_raised(tmp_path):
    from app.ingest.http import FetchError

    class Broken(FakeSource):
        async def download(self, urls):
            raise FetchError("403 blocked")

    app = create_app(settings(tmp_path), run_pipeline=False)
    with TestClient(app):
        rt = app.state.runtime
        rt.processor.sources = {"NSE": Broken()}
        rt.store.add_filing(announcement(), "transcript", "queued")
        asyncio.run(rt.processor.process("NSE:1"))
        f = rt.store.get_filing("NSE:1")
        assert f["status"] == "failed" and "403" in f["error"] and f["attempts"] == 1
