"""FastAPI application factory and uvicorn entry point."""

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.agent.orchestrator import Orchestrator
from app.config import Settings, get_settings
from app.memory.session import SessionStore
from app.web.routes import STATIC_DIR, create_router


def create_app(
    *,
    settings: Settings | None = None,
    orchestrator: Orchestrator | None = None,
    session_store: SessionStore | None = None,
) -> FastAPI:
    """Build and configure the FastAPI application."""
    cfg = settings or get_settings()
    store = session_store or SessionStore()
    orch = orchestrator or Orchestrator(settings=cfg)

    application = FastAPI(
        title="Local Linux Hardware Q&A Assistant",
        version="0.1.0",
    )
    application.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    application.include_router(
        create_router(orchestrator=orch, session_store=store, settings=cfg)
    )
    return application


app = create_app()


def main() -> None:
    """Run the local web server bound strictly to 127.0.0.1."""
    cfg = get_settings()
    uvicorn.run("app.main:app", host=cfg.host, port=cfg.port, reload=False)


if __name__ == "__main__":
    main()
