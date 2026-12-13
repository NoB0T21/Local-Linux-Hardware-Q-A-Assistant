"""Tests for FastAPI routes, Origin checks, message limits, and XSS safety."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.agent.llm_client import KeywordRouterClient
from app.agent.orchestrator import Orchestrator
from app.config import Settings
from app.execution.capabilities import ToolCapability
from app.main import create_app
from app.memory.session import SessionStore
from app.tools.registry import REGISTRY

LAPTOP_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "laptop_ubuntu"
STATIC_DIR = Path(__file__).resolve().parent.parent / "app" / "web" / "static"


def _make_client() -> TestClient:
    settings = Settings(hw_replay_dir=LAPTOP_FIXTURES)
    caps = {
        tid: ToolCapability(tool_id=tid, available=True, resolved_binary="/usr/bin/mock")
        for tid in REGISTRY
    }
    orch = Orchestrator(
        llm_client=KeywordRouterClient(),
        capabilities=caps,
        settings=settings,
    )
    app = create_app(settings=settings, orchestrator=orch, session_store=SessionStore())
    return TestClient(app)


def test_index_serves_offline_html() -> None:
    client = _make_client()
    resp = client.get("/")
    assert resp.status_code == 200
    assert "Local Linux Hardware" in resp.text
    assert "https://" not in resp.text
    assert "http://" not in resp.text


def test_capabilities_endpoint_reports_tools_and_replay_mode() -> None:
    client = _make_client()
    resp = client.get("/api/capabilities")
    assert resp.status_code == 200
    body = resp.json()
    assert body["replay_mode"] is True
    assert body["ollama_reachable"] is True
    tool_ids = {t["tool_id"] for t in body["tools"]}
    assert "get_cpu_info" in tool_ids
    assert "get_dmi_memory" in tool_ids


def test_origin_check_blocks_external_origin() -> None:
    client = _make_client()
    resp = client.post(
        "/api/chat",
        json={"session_id": "s1", "message": "What CPU do I have?"},
        headers={"Origin": "https://evil.example"},
    )
    assert resp.status_code == 403

    reset_resp = client.post(
        "/api/reset",
        json={"session_id": "s1"},
        headers={"Origin": "https://evil.example"},
    )
    assert reset_resp.status_code == 403


def test_origin_check_allows_localhost() -> None:
    client = _make_client()
    resp = client.post(
        "/api/chat",
        json={"session_id": "s1", "message": "What CPU do I have?"},
        headers={"Origin": "http://127.0.0.1:8000"},
    )
    assert resp.status_code == 200
    assert "12th Gen Intel(R) Core(TM) i7-12700H" in resp.json()["answer"]


def test_oversized_and_blank_messages_rejected() -> None:
    client = _make_client()
    too_long = "a" * 1001
    resp = client.post(
        "/api/chat",
        json={"session_id": "s1", "message": too_long},
    )
    assert resp.status_code == 422

    blank = client.post(
        "/api/chat",
        json={"session_id": "s1", "message": "   "},
    )
    assert blank.status_code == 422


def test_chat_and_reset_session_flow() -> None:
    client = _make_client()
    r1 = client.post("/api/chat", json={"session_id": "demo", "message": "What CPU do I have?"})
    assert r1.status_code == 200
    assert "get_cpu_info" in r1.json()["tools_used"]

    r2 = client.post("/api/chat", json={"session_id": "demo", "message": "How many CPU cores?"})
    assert r2.status_code == 200
    assert "get_cpu_info" in r2.json()["cache_hits"]

    reset = client.post("/api/reset", json={"session_id": "demo"})
    assert reset.status_code == 200

    r3 = client.post("/api/chat", json={"session_id": "demo", "message": "What CPU do I have?"})
    assert r3.status_code == 200
    assert r3.json()["cache_hits"] == []


def test_frontend_js_avoids_innerhtml_for_xss_safety() -> None:
    js_text = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "innerHTML" not in js_text
    assert "textContent" in js_text
