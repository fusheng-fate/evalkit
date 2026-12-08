"""独立部署入口：`uvicorn evalkit.api:create_app --factory`。

如果只是要把模块嵌进你们已有的 FastAPI 服务，**不要用这个文件**，
直接用 `build_router()` 挂载即可（见 README）。
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from . import __version__
from .config import Config
from .router import build_router
from .runner import Runner


def create_app(cfg: Config | None = None, runner: Runner | None = None) -> FastAPI:
    cfg = cfg or Config.from_env()
    runner = runner or Runner(cfg)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        runner.shutdown()

    app = FastAPI(
        title="evalkit",
        version=__version__,
        docs_url="/v1/docs",
        openapi_url="/v1/openapi.json",
        lifespan=lifespan,
    )
    app.include_router(build_router(runner, cfg), prefix="/v1")
    app.state.runner = runner
    return app
