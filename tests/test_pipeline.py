"""端到端测试：整条链路跑在假 opencode 上。

二进制到位后，把 FakeOpencode.url 换成真地址就能验证真环境。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from evalkit import Config, Runner
from tests.fake_opencode import FakeOpencode
from tests.fixtures import txt_bytes, xlsx_bytes


def _builder(kb_dir: Path | None) -> str:
    assert kb_dir is not None, "会话必须带工作目录"
    md = (kb_dir / "退款规则.md").read_text(encoding="utf-8").split("\n")
    line = next(i for i, text in enumerate(md, 1) if text.startswith("| 3 |"))
    return json.dumps(
        [
            {
                "input": "用户签收第5天申请无理由退货",
                "expected": "全额退款",
                "evidence": f"[退款规则.md:L{line}]",
                "type": "正向",
            },
            {
                "input": "用户第20天申请无理由退货",
                "expected": "不予支持，超过7天",
                "evidence": f"[退款规则.md:L{line}]",
                "type": "边界",
            },
            {
                "input": "编造了一条没有出处的用例",
                "expected": "无依据",
                "evidence": "[退款规则.md:L99999]",
                "type": "反例",
            },
        ],
        ensure_ascii=False,
    )


def _cfg(workdir: Path, url: str, **overrides: object) -> Config:
    base = dict(
        base_url=url,
        workspace_root=workdir / "ws",
        dataset_root=workdir / "ds",
        generate_timeout=10.0,
        default_max_cases=3,
    )
    base.update(overrides)
    return Config(**base)  # type: ignore[arg-type]


def _wait(runner: Runner, job_id: str, timeout: float = 20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = runner.get_job(job_id)
        assert job is not None
        if job.terminal:
            return job
        time.sleep(0.05)
    raise AssertionError(f"任务 {job_id} 未在 {timeout}s 内结束")


def test_end_to_end(workdir: Path) -> None:
    server = FakeOpencode(_builder).start()
    runner = Runner(_cfg(workdir, server.url))
    try:
        job = runner.submit(
            "按退款规则生成边界用例，重点考察时效",
            [("退款规则.xlsx", xlsx_bytes()), ("售后政策.txt", txt_bytes())],
        )
        done = _wait(runner, job.job_id)

        assert done.status == "succeeded", done.to_dict()
        dataset = runner.get_dataset(done.dataset_id)  # type: ignore[arg-type]
        assert dataset is not None

        accepted = [c for c in dataset.cases if c.accepted]
        assert len(accepted) == 2, "两条合法用例应保留，编造行号的应被拒"
        assert dataset.rejected == 1
        assert all(c.reject_reason for c in dataset.cases if not c.accepted)

        assert dataset.coverage.total_rows == 4
        assert dataset.coverage.covered_rows == 1
        assert dataset.coverage.ratio == 0.25
        assert len(dataset.coverage.missing) == 3

        assert any("两行表头" in note for note in dataset.notes), "解析提示要透传进数据集"

        out_dir = workdir / "ds" / dataset.dataset_id
        assert (out_dir / "cases.json").exists()
        assert (out_dir / "cases.xlsx").exists()

        # 工作目录默认清理
        assert not (workdir / "ws" / job.job_id).exists()
    finally:
        runner.shutdown()
        server.stop()


def test_timeout_yields_partial_result(workdir: Path) -> None:
    server = FakeOpencode(_builder, never_idle=True).start()
    runner = Runner(_cfg(workdir, server.url, generate_timeout=1.0))
    try:
        job = runner.submit("出题", [("退款规则.xlsx", xlsx_bytes())])
        done = _wait(runner, job.job_id)

        assert done.status == "partial", done.to_dict()
        dataset = runner.get_dataset(done.dataset_id)  # type: ignore[arg-type]
        assert dataset is not None
        assert sum(1 for c in dataset.cases if c.accepted) == 2, "超时也要保住已拿到的结果"
        assert any("超时" in note for note in dataset.notes)
    finally:
        runner.shutdown()
        server.stop()


def test_prompt_body_fallback(workdir: Path) -> None:
    server = FakeOpencode(_builder, reject_parts=True).start()
    runner = Runner(_cfg(workdir, server.url))
    try:
        job = runner.submit("出题", [("退款规则.xlsx", xlsx_bytes())])
        done = _wait(runner, job.job_id)
        assert done.status == "succeeded", done.to_dict()
    finally:
        runner.shutdown()
        server.stop()


def test_upstream_down_fails_fast(workdir: Path) -> None:
    runner = Runner(_cfg(workdir, "http://127.0.0.1:1", request_timeout=2.0))
    try:
        job = runner.submit("出题", [("退款规则.xlsx", xlsx_bytes())])
        done = _wait(runner, job.job_id, timeout=15.0)
        assert done.status == "failed"
        assert done.error is not None
        assert done.error["code"] in {"upstream_unavailable", "internal_error"}
    finally:
        runner.shutdown()


def test_create_app_builds(workdir: Path) -> None:
    pytest.importorskip("httpx")
    pytest.importorskip("multipart")
    from fastapi.testclient import TestClient

    from evalkit.api import create_app

    server = FakeOpencode(_builder).start()
    runner = Runner(_cfg(workdir, server.url))
    try:
        with TestClient(create_app(runner.cfg, runner)) as client:
            assert client.get("/v1/health").json() == {"status": "ok"}
            assert client.get("/v1/health/ready").status_code == 200
            assert client.get("/v1/docs").status_code == 200
    finally:
        server.stop()


def test_router_smoke(workdir: Path) -> None:
    pytest.importorskip("httpx")
    pytest.importorskip("multipart")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from evalkit.router import build_router

    server = FakeOpencode(_builder).start()
    runner = Runner(_cfg(workdir, server.url))
    app = FastAPI()
    app.include_router(build_router(runner), prefix="/v1")
    client = TestClient(app)
    try:
        assert client.get("/v1/health").json() == {"status": "ok"}
        assert client.get("/v1/health/ready").status_code == 200

        response = client.post(
            "/v1/datasets:generate",
            data={"prompt": "按规则出边界用例"},
            files={
                "files": (
                    "退款规则.xlsx",
                    xlsx_bytes(),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]

        done = _wait(runner, job_id)
        assert done.status == "succeeded", done.to_dict()

        detail = client.get(f"/v1/datasets/{done.dataset_id}")
        assert detail.status_code == 200
        assert detail.json()["total_cases"] == 2

        exported = client.get(f"/v1/datasets/{done.dataset_id}/export", params={"format": "json"})
        assert exported.status_code == 200
        assert exported.json()["coverage"]["total_rows"] == 4

        assert client.get("/v1/datasets/ds_missing").status_code == 404
    finally:
        runner.shutdown()
        server.stop()
