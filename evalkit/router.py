"""FastAPI 路由。**这是整个包里唯一依赖 FastAPI 的模块。**

接入你们的服务只需要三行：

    from evalkit import Config, Runner
    from evalkit.router import build_router
    app.include_router(build_router(Runner(Config.from_env())), prefix="/v1")
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from . import export
from .config import Config
from .errors import EvalKitError
from .runner import Runner

_XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _not_found(what: str, ident: str) -> HTTPException:
    return HTTPException(404, detail={"code": "not_found", "message": f"{what} 不存在: {ident}"})


def build_router(runner: Runner, cfg: Config | None = None) -> APIRouter:
    cfg = cfg or runner.cfg
    router = APIRouter()

    # ---------------------------------------------------------- 健康

    @router.get("/health", summary="进程存活")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @router.get("/health/ready", summary="opencode 是否可达")
    def ready() -> dict[str, str]:
        if runner.ready():
            return {"status": "ready"}
        raise HTTPException(
            503, detail={"code": "upstream_unavailable", "message": "opencode 不可达"}
        )

    # ---------------------------------------------------------- 生成

    @router.post("/datasets:generate", status_code=202, summary="提交生成任务")
    async def generate(
        prompt: Annotated[str, Form(description="用户的提示词，原样使用")],
        files: Annotated[list[UploadFile], File(description="知识文件，支持 xlsx/csv/txt/md")],
    ) -> dict[str, str]:
        payload: list[tuple[str, bytes]] = []
        for item in files:
            payload.append((item.filename or "upload", await item.read()))
        try:
            job = runner.submit(prompt, payload)
        except EvalKitError as exc:
            raise HTTPException(exc.http_status, detail=exc.to_dict()) from exc
        return {"job_id": job.job_id, "status": job.status}

    @router.get("/jobs/{job_id}", summary="查询任务进度")
    def get_job(job_id: str) -> dict:
        job = runner.get_job(job_id)
        if job is None:
            raise _not_found("任务", job_id)
        return job.to_dict()

    @router.post("/jobs/{job_id}:cancel", summary="取消任务")
    def cancel_job(job_id: str) -> dict:
        if runner.get_job(job_id) is None:
            raise _not_found("任务", job_id)
        return {"job_id": job_id, "cancelled": runner.cancel(job_id)}

    # ---------------------------------------------------------- 结果

    @router.get("/datasets/{dataset_id}", summary="获取数据集")
    def get_dataset(dataset_id: str, include_rejected: bool = False) -> dict:
        dataset = runner.get_dataset(dataset_id)
        if dataset is None:
            raise _not_found("数据集", dataset_id)
        return dataset.to_dict(include_rejected=include_rejected)

    @router.get("/datasets/{dataset_id}/export", summary="导出 xlsx / json")
    def export_dataset(
        dataset_id: str,
        fmt: Annotated[str, Query(alias="format", pattern="^(xlsx|json)$")] = "xlsx",
    ):
        dataset = runner.get_dataset(dataset_id)
        if dataset is None:
            raise _not_found("数据集", dataset_id)
        if fmt == "json":
            return JSONResponse(export.to_json(dataset))
        path = cfg.dataset_root / dataset_id / "cases.xlsx"
        if not path.exists():
            export.write_xlsx(dataset, path)
        return FileResponse(path, filename=f"{dataset_id}.xlsx", media_type=_XLSX_MEDIA)

    return router
