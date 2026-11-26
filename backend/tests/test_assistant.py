"""Data assistant: docs retrieval, tool execution on the synthetic gold DB, and the tool-call loop
driven by a scripted fake of the OpenAI Responses API (no network, no API key)."""

from __future__ import annotations

import importlib
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from conftest import TOTAL_TRIPS, UBER_TRIPS
from rag import DocIndex, _chunk_markdown


# --------------------------------------------------------------------------- retrieval


def test_markdown_chunks_follow_headings():
    md = "# Title\n\nintro\n\n## Alpha\n\nalpha text\n\n```\n# not a heading\n```\n\n## Beta\n\nbeta text\n"
    chunks = _chunk_markdown("doc.md", md)
    assert [c.heading for c in chunks] == ["Title", "Title > Alpha", "Title > Beta"]
    assert "# not a heading" in chunks[1].text


def test_bm25_ranks_the_matching_section_first():
    ix = DocIndex.from_repo()
    assert {c.source for c in ix.chunks} >= {"README.md", "docs/data-dictionary.md", "fabric/README.md"}
    top = ix.search("FactTaxiDaily grain columns", k=1)[0][1]
    assert "FactTaxiDaily" in top.heading
    assert ix.search("row level security", k=1)[0][1].source == "fabric/README.md"
    assert ix.search("zzzz qqqq") == []


# --------------------------------------------------------------------------- fake OpenAI


def _call(name: str, args: dict, call_id: str) -> SimpleNamespace:
    return SimpleNamespace(type="function_call", name=name, arguments=json.dumps(args), call_id=call_id)


def _resp(output: list, text: str = "") -> SimpleNamespace:
    return SimpleNamespace(output=output, output_text=text, usage=SimpleNamespace(input_tokens=100, output_tokens=20))


class FakeResponses:
    """Plays back a script of responses and records every request."""

    def __init__(self, script: list[SimpleNamespace]):
        self.script = list(script)
        self.requests: list[dict] = []

    def create(self, **kwargs):
        self.requests.append({**kwargs, "input": list(kwargs["input"])})
        return self.script.pop(0)


# --------------------------------------------------------------------------- API


@pytest.fixture(scope="module")
def app_module(data_dir):
    mp = pytest.MonkeyPatch()
    mp.setenv("DATA_BACKEND", "local")
    mp.setenv("LOCAL_DATA_DIR", str(data_dir))
    mp.setenv("TAXI_START_MONTH", "2025-01")
    mp.setenv("TAXI_END_MONTH", "2025-01")
    mp.setenv("OPENAQ_API_KEY", "")
    mp.setenv("OPENAI_API_KEY", "")
    import db
    import settings

    settings.get_settings.cache_clear()
    db._db = None
    import app

    yield importlib.reload(app)
    mp.undo()
    settings.get_settings.cache_clear()
    db._db = None


@pytest.fixture
def client(app_module):
    with TestClient(app_module.app) as c:
        yield c


def _use_fake(app_module, monkeypatch, script):
    fake = FakeResponses(script)
    monkeypatch.setattr(app_module.assistant, "_factory", lambda: SimpleNamespace(responses=fake))
    monkeypatch.setattr(app_module.assistant, "_client", None)
    return fake


def test_not_configured_without_key(client):
    assert client.get("/api/assistant/status").json()["configured"] is False
    r = client.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 503
    assert r.json()["code"] == "assistant_not_configured"


def test_tool_loop_answers_from_gold(client, app_module, monkeypatch):
    fake = _use_fake(
        app_module,
        monkeypatch,
        [
            _resp(
                [
                    _call("trip_summary", {"start": None, "end": None, "service": "yellow"}, "c1"),
                    _call("search_docs", {"query": "FactTaxiDaily grain"}, "c2"),
                ]
            ),
            _resp([SimpleNamespace(type="message")], "Yellow cabs made 7,533 trips."),
        ],
    )
    r = client.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "How many yellow trips?"}]})
    assert r.status_code == 200
    body = r.json()
    assert body["text"] == "Yellow cabs made 7,533 trips."
    assert [t["name"] for t in body["tools"]] == ["trip_summary", "search_docs"]
    assert any("FactTaxiDaily" in s["section"] for s in body["sources"])
    assert body["input_tokens"] == 200 and body["output_tokens"] == 40

    first, second = fake.requests
    assert first["model"] == "gpt-6-luna"
    assert {t["name"] for t in first["tools"]} >= {"search_docs", "trip_summary", "traffic_air_correlation"}
    assert all(t["strict"] and t["parameters"]["additionalProperties"] is False for t in first["tools"])
    outputs = {i["call_id"]: json.loads(i["output"]) for i in second["input"] if isinstance(i, dict) and i.get("type") == "function_call_output"}
    assert outputs["c1"]["trips"] == TOTAL_TRIPS
    assert outputs["c1"]["period"] == {"start": "2025-01-01", "end": "2025-01-31"}
    assert outputs["c2"]["results"][0]["source"] == "docs/data-dictionary.md"


def test_bad_tool_arguments_go_back_to_the_model(client, app_module, monkeypatch):
    fake = _use_fake(
        app_module,
        monkeypatch,
        [
            _resp([_call("trip_summary", {"start": "January", "end": None, "service": None}, "c1")]),
            _resp([_call("trip_summary", {"start": None, "end": None, "service": None}, "c2")]),
            _resp([], "Done."),
        ],
    )
    body = client.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "trips?"}]}).json()
    assert body["tools"][0]["error"].startswith("Dates must be YYYY-MM-DD")
    outputs = [json.loads(i["output"]) for i in fake.requests[2]["input"] if isinstance(i, dict) and i.get("type") == "function_call_output"]
    assert "error" in outputs[0]
    assert outputs[1]["trips"] == TOTAL_TRIPS + UBER_TRIPS


def test_every_tool_runs_on_synthetic_gold(app_module):
    tools = app_module.assistant.tools
    args = {
        "search_docs": {"query": "PM2.5 units"},
        "get_coverage": {},
        "trip_summary": {"start": None, "end": None, "service": None},
        "trips_monthly": {"start": None, "end": None, "service": "rideshare"},
        "trips_by_hour": {"start": None, "end": None, "service": None},
        "top_pickup_zones": {"start": None, "end": None, "service": None, "limit": 3},
        "trips_by_borough": {"start": None, "end": None, "service": None},
        "service_breakdown": {"start": None, "end": None},
        "air_monthly": {"start": None, "end": None, "parameter": "pm25"},
        "air_stations": {"start": None, "end": None, "parameter": "pm25", "limit": 5},
        "traffic_air_correlation": {"start": None, "end": None, "parameter": "pm25", "service": None},
        "revenue_usd_eur": {"start": None, "end": None, "service": None},
        "yearly_overview": {"service": None},
        "forecast": {"target": "trips", "service": None},
    }
    from assistant import TOOLS, ToolError

    assert {t["name"] for t in TOOLS} == set(args) == set(tools.handlers)
    for name, a in args.items():
        if name == "forecast":
            # One synthetic month is far too short; the model must get a clear reason back.
            with pytest.raises(ToolError, match="at least"):
                tools.call(name, a)
            continue
        out = tools.call(name, a)
        json.dumps(out)  # everything the model sees must serialise
    assert tools.call("top_pickup_zones", args["top_pickup_zones"])["zones"].__len__() <= 3
    assert tools.call("trips_monthly", args["trips_monthly"])["months"][0]["trips"] == UBER_TRIPS
    fx = tools.call("revenue_usd_eur", args["revenue_usd_eur"])
    total = sum(m["fx_effect_eur"] for m in fx["months"])
    assert fx["summary"]["fx_effect_eur_total"] == pytest.approx(total, abs=1)
    assert fx["summary"]["months_fx_helped"] + fx["summary"]["months_fx_hurt"] <= len(fx["months"])


def test_chat_validation(client):
    r = client.post("/api/assistant/chat", json={"messages": [{"role": "assistant", "content": "hi"}]})
    assert r.status_code == 422
    assert client.post("/api/assistant/chat", json={"messages": []}).status_code == 422
