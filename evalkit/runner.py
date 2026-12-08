"""编排：上传 → 解析 → 生成 → 校验 → 产出。

一次任务的完整生命周期都在 `_run` 里，每一步都更新 job 状态，
所以接口轮询能实时看到进度；失败也带分类，不做"生成失败"这种无信息量的话。
"""

from __future__ import annotations

import shutil
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from . import export, extract, markdown
from .client import OpencodeClient
from .config import Config
from .errors import (
    EvalKitError,
    ExtractionError,
    IntakeError,
    JobCancelled,
    OutputParseError,
    UpstreamError,
    UpstreamTimeout,
)
from .intake import save_bytes
from .models import (
    JOB_CANCELLED,
    JOB_FAILED,
    JOB_PARTIAL,
    JOB_RUNNING,
    JOB_SUCCEEDED,
    Dataset,
    Job,
    RenderedDoc,
)
from .parse import parse_cases
from .prompt import REPAIR_PROMPT, build_prompt
from .store import MemoryStore, Store
from .verify import verify_cases


class Runner:
    """任务执行器。

    用法：
        runner = Runner(Config.from_env())
        job = runner.submit(prompt="...", files=[("a.xlsx", b"...")])
        runner.get_job(job.job_id)      # 轮询进度
        runner.get_dataset(dataset_id)  # 取结果
    """

    def __init__(
        self,
        cfg: Config | None = None,
        client: object | None = None,
        store: Store | None = None,
    ) -> None:
        self.cfg = cfg or Config.from_env()
        self.cfg.ensure_dirs()
        self.client = client or OpencodeClient(
            self.cfg.base_url, self.cfg.request_timeout, self.cfg.poll_interval
        )
        self.store: Store = store or MemoryStore()
        self._pool = ThreadPoolExecutor(
            max_workers=max(1, self.cfg.max_workers), thread_name_prefix="evalkit"
        )
        self._cancel: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------ 对外

    def submit(self, prompt: str, files: list[tuple[str, bytes]]) -> Job:
        """提交一次生成任务。files 是 (文件名, 内容字节) 列表。"""
        if not prompt or not prompt.strip():
            raise IntakeError("提示词不能为空")
        if not files:
            raise IntakeError("至少上传一个知识文件")
        if len(files) > self.cfg.max_files:
            raise IntakeError(f"文件数超过上限（{len(files)} > {self.cfg.max_files}）")

        job = self.store.create_job(prompt.strip(), [name for name, _ in files])
        with self._lock:
            self._cancel[job.job_id] = threading.Event()
        self._pool.submit(self._run_safely, job.job_id, prompt.strip(), list(files))
        return job

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            event = self._cancel.get(job_id)
        if event is None:
            return False
        event.set()
        return True

    def get_job(self, job_id: str) -> Job | None:
        return self.store.get_job(job_id)

    def get_dataset(self, dataset_id: str) -> Dataset | None:
        return self.store.get_dataset(dataset_id)

    def ready(self) -> bool:
        """就绪探针：真去探一次 opencode。"""
        try:
            return bool(self.client.healthy())  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            return False

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    # ------------------------------------------------------------ 内部

    def _mark(self, job_id: str, **fields: object) -> None:
        self.store.update_job(job_id, **fields)

    def _run_safely(self, job_id: str, prompt: str, files: list[tuple[str, bytes]]) -> None:
        try:
            self._run(job_id, prompt, files)
        except EvalKitError as exc:
            self._fail_or_cancel(job_id, exc)
        except Exception as exc:  # noqa: BLE001 - 兜底，避免线程静默死亡
            self._mark(
                job_id,
                status=JOB_FAILED,
                stage="failed",
                message=str(exc),
                error={"code": "internal_error", "message": str(exc), "detail": None},
            )
        finally:
            with self._lock:
                self._cancel.pop(job_id, None)

    def _fail_or_cancel(self, job_id: str, exc: EvalKitError) -> None:
        with self._lock:
            event = self._cancel.get(job_id)
        cancelled = (event is not None and event.is_set()) or isinstance(exc, JobCancelled)
        if cancelled:
            self._mark(job_id, status=JOB_CANCELLED, stage="cancelled", message="任务已取消")
            return
        self._mark(job_id, status=JOB_FAILED, stage="failed", message=exc.message, error=exc.to_dict())

    def _run(self, job_id: str, prompt: str, files: list[tuple[str, bytes]]) -> None:
        cfg = self.cfg
        with self._lock:
            cancel = self._cancel[job_id]
        workdir = cfg.workspace_root / job_id
        notes: list[str] = []
        try:
            self._mark(job_id, status=JOB_RUNNING, stage="parse", progress=5, message="校验文件")

            # --- 1. 落盘 + 去重
            originals = workdir / "originals"
            saved = [save_bytes(data, name, originals, cfg) for name, data in files]
            unique = []
            seen_ids: set[str] = set()
            for item in saved:
                if item.doc_id in seen_ids:
                    notes.append(f"{item.name}: 与已上传文件内容相同，已跳过")
                    continue
                seen_ids.add(item.doc_id)
                unique.append(item)

            self._raise_if_cancelled(cancel)

            # --- 2. 解析成 md
            self._mark(job_id, stage="parse", progress=12, message="解析知识文件")
            kb_dir = workdir / "kb"
            docs: dict[str, RenderedDoc] = {}
            taken: set[str] = set()
            for i, item in enumerate(unique):
                doc = extract.load(
                    item.path, doc_id=item.doc_id, doc_name=item.name, suffix=item.suffix, cfg=cfg
                )
                notes.extend(f"{item.name}: {n}" for n in doc.notes)
                rendered = markdown.render(doc)
                filename = markdown.md_filename(doc.doc_name, taken)
                taken.add(filename)
                markdown.write_markdown(rendered, kb_dir, filename)
                # 统一名字：引用里写的、md 里显示的、覆盖率里算的，必须是同一个
                rendered.doc_name = filename
                docs[filename] = rendered
                self._mark(
                    job_id,
                    progress=12 + int(10 * (i + 1) / max(1, len(unique))),
                    message=f"已解析 {filename}",
                )

            if not docs:
                raise ExtractionError("没有任何文件解析成功")

            self._raise_if_cancelled(cancel)

            # --- 3. 生成
            self._mark(job_id, stage="generate", progress=25, message="创建会话")
            session_id = self.client.create_session(str(kb_dir))  # type: ignore[attr-defined]
            cases = []
            timed_out = False
            try:
                if cfg.agent:
                    self.client.set_agent(session_id, cfg.agent)  # type: ignore[attr-defined]
                if cfg.model:
                    self.client.set_model(session_id, cfg.model)  # type: ignore[attr-defined]

                text = build_prompt(prompt, list(docs), cfg.default_max_cases)
                self.client.prompt(session_id, text)  # type: ignore[attr-defined]
                self._mark(job_id, progress=35, message="模型生成中")

                timed_out = self._wait_or_partial(session_id, cancel, notes)
                self._mark(job_id, stage="verify", progress=80, message="读取模型输出")
                raw = self.client.text(session_id)  # type: ignore[attr-defined]

                cases = self._parse_with_retry(session_id, raw, cancel, notes)
            finally:
                self.client.delete(session_id)  # type: ignore[attr-defined]

            if not cases:
                raise OutputParseError("本轮没有解析出任何用例")

            # --- 4. 校验
            self._mark(job_id, stage="verify", progress=88, message="校验引用与覆盖率")
            verified, coverage, stats = verify_cases(cases, docs)

            truncated = any("截断" in note for note in notes)
            dataset = Dataset(
                dataset_id=f"ds_{uuid.uuid4().hex[:16]}",
                job_id=job_id,
                prompt=prompt,
                model=cfg.model,
                created_at=datetime.now(timezone.utc),
                cases=verified,
                coverage=coverage,
                rejected=stats["rejected"],
                duplicates=stats["duplicates"],
                truncated=truncated,
                notes=notes,
            )
            self.store.save_dataset(dataset)

            # --- 5. 落产物
            self._mark(job_id, stage="export", progress=96, message="导出结果")
            out_dir = cfg.dataset_root / dataset.dataset_id
            export.write_json(dataset, out_dir / "cases.json")
            export.write_xlsx(dataset, out_dir / "cases.xlsx")

            accepted = sum(1 for c in verified if c.accepted)
            status = JOB_PARTIAL if (timed_out or truncated) else JOB_SUCCEEDED
            self._mark(
                job_id,
                status=status,
                stage="done",
                progress=100,
                message=(
                    f"生成 {accepted} 条用例，覆盖 {coverage.covered_rows}/{coverage.total_rows} 行"
                    f"（{coverage.ratio:.0%}）"
                ),
                dataset_id=dataset.dataset_id,
            )
        finally:
            if not cfg.keep_workspace:
                shutil.rmtree(workdir, ignore_errors=True)

    def _raise_if_cancelled(self, cancel: threading.Event) -> None:
        if cancel.is_set():
            raise JobCancelled("任务已取消")

    def _wait_or_partial(
        self, session_id: str, cancel: threading.Event, notes: list[str]
    ) -> bool:
        """等待生成结束。超时不抛，改为取回部分结果并标记。"""
        try:
            self.client.wait(  # type: ignore[attr-defined]
                session_id, self.cfg.generate_timeout, cancel.is_set
            )
            return False
        except UpstreamTimeout:
            notes.append(f"生成超时（{self.cfg.generate_timeout:.0f}s），已取回部分结果")
            return True
        except UpstreamError as exc:
            if cancel.is_set() or "取消" in str(exc):
                raise JobCancelled("任务已取消") from exc
            raise

    def _parse_with_retry(
        self,
        session_id: str,
        raw: str,
        cancel: threading.Event,
        notes: list[str],
    ) -> list:
        """解析失败时让模型重出一遍。黑盒场景下这是最便宜的补救。"""
        for attempt in range(self.cfg.retry_on_parse_error + 1):
            try:
                return parse_cases(raw)
            except OutputParseError:
                if attempt >= self.cfg.retry_on_parse_error:
                    raise
                self._raise_if_cancelled(cancel)
                notes.append("首次输出无法解析，已要求模型重新输出纯 JSON")
                self.client.prompt(session_id, REPAIR_PROMPT)  # type: ignore[attr-defined]
                try:
                    self.client.wait(  # type: ignore[attr-defined]
                        session_id, self.cfg.generate_timeout, cancel.is_set
                    )
                except UpstreamTimeout:
                    notes.append("重试也超时，放弃")
                    raise
                raw = self.client.text(session_id)  # type: ignore[attr-defined]
        return []
