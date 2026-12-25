# -*- coding: utf-8 -*-
"""FastAPI 入口。"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import config
from app.api import domain_error_handler, router
from app.api_admin import router as admin_router
from app.api_open import router as open_router
from app.api_public import router as public_router
from app.core.confidence import DomainError
from app.core.node import NodeStore
from app.core.seed import ensure_demo


def create_app(db_path: Path | None = None) -> FastAPI:
    app = FastAPI(title="置信铃盾 CCIS 原型", version="1.0.0",
                  description=config.TECH_NAME_EN)
    app.state.db_path = Path(db_path or config.DB_PATH)
    app.state.node = NodeStore()
    ensure_demo(app.state.db_path)

    app.include_router(router)
    app.include_router(public_router)
    app.include_router(admin_router)
    app.include_router(open_router)
    app.add_exception_handler(DomainError, domain_error_handler)

    static_dir = Path(__file__).resolve().parent.parent / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/")
    def index():
        return FileResponse(static_dir / "index.html")

    @app.get("/favicon.svg")
    def favicon():
        return FileResponse(static_dir / "favicon.svg")

    @app.get("/admin.html")
    def admin_page():
        return FileResponse(static_dir / "admin.html")

    @app.get("/complaint.html")
    def complaint_page():
        return FileResponse(static_dir / "complaint.html")

    @app.get("/cs.html")
    def cs_page():
        return FileResponse(static_dir / "cs.html")

    return app


app = create_app()
