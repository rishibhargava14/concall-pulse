from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .api import router
from .config import Settings, get_settings
from .runtime import Runtime

STATIC = Path(__file__).parent / "static"


def create_app(settings: Settings | None = None, run_pipeline: bool | None = None) -> FastAPI:
    settings = settings or get_settings()
    if run_pipeline is None:
        run_pipeline = os.getenv("RUN_PIPELINE", "1") != "0"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
        runtime = Runtime(settings)
        app.state.runtime = runtime
        await runtime.start(watch=run_pipeline)
        try:
            yield
        finally:
            await runtime.stop()

    app = FastAPI(title="Concall Pulse", lifespan=lifespan)
    app.include_router(router)
    app.mount("/", StaticFiles(directory=STATIC, html=True), name="ui")
    return app


app = create_app()
