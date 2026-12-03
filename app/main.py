import logging
from contextlib import asynccontextmanager

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.agent.graph import OdinAgent
from app.agent.llm import make_chat_model
from app.api.chat import router as chat_router
from app.api.health import router as health_router
from app.clients.hrms import HrmsClient
from app.config import get_settings
from app.log import setup_logging

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    setup_logging(s.log_level)
    try:
        app.state.agent = OdinAgent(make_chat_model(s), s)
    except RuntimeError as e:  # API key missing: serve /health, /chat returns 503
        log.warning("agent disabled: %s", e)
        app.state.agent = None

    async with httpx.AsyncClient(
        base_url=s.django_base_url,
        timeout=s.django_timeout_s,
        headers={"Accept": "application/json"},
    ) as http:
        app.state.hrms = HrmsClient(http, max_pages=s.django_max_pages)
        yield


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title="Odin AI",
        version=__version__,
        docs_url="/docs" if settings.env != "prod" else None,
        redoc_url=None,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
    )

    app.include_router(health_router)
    app.include_router(chat_router)
    return app


app = create_app()


def run() -> None:
    s = get_settings()
    uvicorn.run("app.main:app", host=s.host, port=s.port, reload=s.env == "dev")