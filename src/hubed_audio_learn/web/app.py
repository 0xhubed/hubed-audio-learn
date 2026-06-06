"""FastAPI application factory and startup wiring."""
from __future__ import annotations

import secrets as _secrets
from importlib import resources
from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from hubed_audio_learn.config import Config
from hubed_audio_learn.providers.llm import load_llm_provider
from hubed_audio_learn.web.auth import SessionAuth
from hubed_audio_learn.web.store import JobStore
from hubed_audio_learn.web.worker import Worker


def _templates() -> Jinja2Templates:
    tdir = resources.files("hubed_audio_learn.web") / "templates"
    return Jinja2Templates(directory=str(tdir))


def create_app(cfg: Config, *, secret: Optional[str] = None,
               start_worker: bool = True) -> FastAPI:
    secret = secret or _secrets.token_urlsafe(32)
    store = JobStore(Path(cfg.ui_data_dir) / "jobs.db")
    auth = SessionAuth(secret=secret, password=cfg.ui_password)
    worker = Worker(cfg=cfg, store=store)
    templates = _templates()
    llm = load_llm_provider(cfg.llm_provider, claude_bin=cfg.claude_bin)

    app = FastAPI(title="audio-learn")
    app.state.cfg = cfg
    app.state.store = store
    app.state.auth = auth
    app.state.worker = worker
    app.state.templates = templates
    app.state.llm = llm

    static_dir = resources.files("hubed_audio_learn.web") / "static"
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    from hubed_audio_learn.web.routes import pages as pages_routes
    app.include_router(pages_routes.router)
    from hubed_audio_learn.web.routes import jobs as jobs_routes
    app.include_router(jobs_routes.router)
    from hubed_audio_learn.web.routes import media as media_routes
    app.include_router(media_routes.router)
    from hubed_audio_learn.web.routes import drafts as drafts_routes
    app.include_router(drafts_routes.router)

    @app.on_event("startup")
    def _startup() -> None:
        store.mark_running_as_interrupted()
        store.backfill_from_output_dir(cfg.output_dir)
        if start_worker:
            worker.start()

    return app
