"""把 evalkit 嵌进已有 FastAPI 服务的完整示例。

运行：
    pip install -e ".[server]"
    EVALKIT_BASE_URL=http://127.0.0.1:4096 uvicorn examples.embed_in_existing_service:app --port 8000
"""

from __future__ import annotations

from fastapi import FastAPI

from evalkit import Config, Runner
from evalkit.router import build_router

# 你们已有的服务
app = FastAPI(title="agent-eval-platform")


# ---- 接入 evalkit（就这三行）----
cfg = Config.from_env()
runner = Runner(cfg)
app.include_router(build_router(runner, cfg), prefix="/v1")


# ---- 已有的业务路由照旧 ----
@app.get("/api/datasets")
def list_datasets() -> dict:
    return {"items": [], "note": "你们原来的接口"}


@app.on_event("shutdown")
def _shutdown() -> None:
    runner.shutdown()
