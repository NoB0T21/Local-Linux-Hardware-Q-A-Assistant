"""FastAPI routes for the Local Linux Hardware Q&A Assistant."""

from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.agent.llm_client import OllamaClient
from app.agent.orchestrator import AgentReply, Orchestrator
from app.config import Settings
from app.execution.executor import run_tool
from app.memory.session import SessionStore
from app.tools.registry import REGISTRY

STATIC_DIR = Path(__file__).resolve().parent / "static"
_ALLOWED_ORIGIN_HOSTS = {"127.0.0.1", "localhost"}


class ChatRequest(BaseModel):
    """POST /api/chat request payload with strict message length limit."""

    session_id: str = Field(default="default", min_length=1, max_length=128)
    message: str = Field(..., min_length=1, max_length=1000)


class ResetRequest(BaseModel):
    """POST /api/reset request payload."""

    session_id: str = Field(default="default", min_length=1, max_length=128)


class CapabilityItem(BaseModel):
    """Single tool capability status for /api/capabilities."""

    tool_id: str
    available: bool
    reason: str | None = None
    requires_privilege: bool = False


class CapabilitiesResponse(BaseModel):
    """GET /api/capabilities response payload."""

    tools: list[CapabilityItem]
    ollama_reachable: bool
    ollama_error: str | None = None
    ollama_model: str
    environment: str
    replay_mode: bool


def verify_origin(request: Request) -> None:
    """Reject cross-origin POST requests from non-localhost origins."""
    origin = request.headers.get("origin")
    if not origin:
        return

    parsed = urlparse(origin)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in _ALLOWED_ORIGIN_HOSTS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Origin {origin!r} is not allowed.",
        )


def create_router(
    *,
    orchestrator: Orchestrator,
    session_store: SessionStore,
    settings: Settings,
) -> APIRouter:
    """Create the web and API router bound to shared app dependencies."""
    router = APIRouter()

    @router.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @router.get("/api/capabilities", response_model=CapabilitiesResponse)
    def get_capabilities() -> CapabilitiesResponse:
        tools = [
            CapabilityItem(
                tool_id=tid,
                available=cap.available,
                reason=cap.reason,
                requires_privilege=REGISTRY[tid].requires_privilege if tid in REGISTRY else False,
            )
            for tid, cap in orchestrator.capabilities.items()
        ]

        ollama_ok = False
        ollama_err: str | None = None
        if isinstance(orchestrator.llm_client, OllamaClient):
            ollama_ok, ollama_err = orchestrator.llm_client.health_check()
        else:
            ollama_ok = True

        env_res = run_tool("get_environment_info", REGISTRY, settings=settings)
        env_name = env_res.data.environment if env_res.data is not None else "unknown"

        return CapabilitiesResponse(
            tools=tools,
            ollama_reachable=ollama_ok,
            ollama_error=ollama_err,
            ollama_model=settings.ollama_model,
            environment=env_name,
            replay_mode=settings.hw_replay_dir is not None,
        )

    @router.post("/api/chat", response_model=AgentReply, dependencies=[Depends(verify_origin)])
    def chat(payload: ChatRequest) -> AgentReply:
        cleaned = payload.message.strip()
        if not cleaned:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Message must not be blank.",
            )
        session = session_store.get_or_create(payload.session_id)
        return orchestrator.handle_message(session, cleaned)

    @router.post("/api/reset", dependencies=[Depends(verify_origin)])
    def reset(payload: ResetRequest) -> dict[str, Any]:
        session_store.reset(payload.session_id)
        return {"status": "ok", "session_id": payload.session_id}

    return router
