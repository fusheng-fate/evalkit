"""任务与数据集存储。

默认给内存实现（一次性任务、单实例部署足够）。
要接你们的库时，实现同样的四个方法即可，Runner 不关心具体存储。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Protocol

from .models import JOB_QUEUED, Dataset, Job


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


class Store(Protocol):
    def create_job(self, prompt: str, files: list[str]) -> Job: ...
    def update_job(self, job_id: str, **fields: object) -> Job | None: ...
    def get_job(self, job_id: str) -> Job | None: ...
    def save_dataset(self, dataset: Dataset) -> None: ...
    def get_dataset(self, dataset_id: str) -> Dataset | None: ...


class MemoryStore:
    """线程安全的内存实现。进程重启即丢失，符合一次性任务语义。"""

    def __init__(self) -> None:
        import threading

        self._lock = threading.RLock()
        self._jobs: dict[str, Job] = {}
        self._datasets: dict[str, Dataset] = {}

    def create_job(self, prompt: str, files: list[str]) -> Job:
        job = Job(job_id=_new_id("job"), status=JOB_QUEUED, files=list(files))
        with self._lock:
            self._jobs[job.job_id] = job
        return job

    def update_job(self, job_id: str, **fields: object) -> Job | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            for key, value in fields.items():
                if hasattr(job, key):
                    setattr(job, key, value)
            job.updated_at = datetime.now(timezone.utc)
            return job

    def get_job(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def save_dataset(self, dataset: Dataset) -> None:
        with self._lock:
            self._datasets[dataset.dataset_id] = dataset

    def get_dataset(self, dataset_id: str) -> Dataset | None:
        with self._lock:
            return self._datasets.get(dataset_id)
