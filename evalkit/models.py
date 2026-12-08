"""领域模型。

全部用 dataclass，不依赖 pydantic —— 这样 models.py 可以在任何环境里用，
接口层要不要用 pydantic 由调用方决定。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

# ---------------------------------------------------------------- 知识侧


@dataclass
class Row:
    """一行数据。保留原始行号是全部可追溯性的起点。"""

    row_no: int
    values: list[str]
    pairs: list[tuple[str, str]]


@dataclass
class Table:
    sheet: str
    names: list[str]
    rows: list[Row]


@dataclass
class Section:
    locator: str
    text: str


@dataclass
class Doc:
    doc_id: str
    doc_name: str
    suffix: str
    tables: list[Table] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def total_rows(self) -> int:
        return sum(len(t.rows) for t in self.tables)


@dataclass
class RenderedDoc:
    """渲染成 md 的产物。line_map 是行号 → 出处 的映射。"""

    doc_name: str
    md: str
    line_map: dict[int, dict[str, Any]] = field(default_factory=dict)
    # (sheet, row_no) -> 该行在 md 里的首行行号，用于反查未覆盖行
    row_lines: dict[tuple[str, int], int] = field(default_factory=dict)

    @property
    def lines(self) -> list[str]:
        return self.md.split("\n")

    def block(self, start: int, end: int | None = None) -> str:
        """取 md 的第 start..end 行（1-based，闭区间）。越界返回空串。"""
        end = end if end is not None else start
        lines = self.lines
        if start < 1 or end < start or end > len(lines):
            return ""
        return "\n".join(lines[start - 1 : end])

    def rows_in(self, start: int, end: int) -> set[tuple[str, int]]:
        """一段行号覆盖了哪些数据行。"""
        out: set[tuple[str, int]] = set()
        for ln in range(start, end + 1):
            loc = self.line_map.get(ln)
            if loc and "row" in loc:
                out.add((str(loc["sheet"]), int(loc["row"])))
        return out


# ---------------------------------------------------------------- 用例侧


@dataclass
class Citation:
    raw: str
    doc: str
    start: int
    end: int


@dataclass
class Case:
    """模型产出的原始用例（未校验）。"""

    input: str
    expected: str
    evidence: list[str] = field(default_factory=list)
    type: str = ""
    rationale: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class VerifiedCase:
    """校验后的用例。accepted=False 的不会进入数据集。"""

    case: Case
    index: int
    accepted: bool = True
    reject_reason: str = ""
    issues: list[str] = field(default_factory=list)
    citations: list[Citation] = field(default_factory=list)
    resolved_rows: set[tuple[str, str, int]] = field(default_factory=set)

    @property
    def key_input(self) -> str:
        return self.case.input


@dataclass
class MissingRow:
    doc_name: str
    sheet: str
    row_no: int
    preview: str


@dataclass
class Coverage:
    total_rows: int = 0
    covered_rows: int = 0
    missing: list[MissingRow] = field(default_factory=list)

    @property
    def ratio(self) -> float:
        if not self.total_rows:
            return 0.0
        return self.covered_rows / self.total_rows

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_rows": self.total_rows,
            "covered_rows": self.covered_rows,
            "ratio": round(self.ratio, 4),
            "missing": [
                {"doc": m.doc_name, "sheet": m.sheet, "row": m.row_no, "preview": m.preview}
                for m in self.missing
            ],
        }


@dataclass
class Dataset:
    dataset_id: str
    job_id: str
    prompt: str
    model: str | None
    created_at: datetime
    cases: list[VerifiedCase]
    coverage: Coverage
    rejected: int = 0
    duplicates: int = 0
    truncated: bool = False
    notes: list[str] = field(default_factory=list)

    def to_dict(self, include_rejected: bool = False) -> dict[str, Any]:
        accepted = [c for c in self.cases if c.accepted]
        payload = {
            "dataset_id": self.dataset_id,
            "job_id": self.job_id,
            "created_at": self.created_at.isoformat(),
            "model": self.model,
            "prompt": self.prompt,
            "total_cases": len(accepted),
            "rejected": self.rejected,
            "duplicates": self.duplicates,
            "truncated": self.truncated,
            "coverage": self.coverage.to_dict(),
            "notes": self.notes,
            "cases": [
                {
                    "index": c.index,
                    "input": c.case.input,
                    "expected": c.case.expected,
                    "type": c.case.type,
                    "evidence": c.case.evidence,
                    "issues": c.issues,
                }
                for c in accepted
            ],
        }
        if include_rejected:
            payload["rejected_cases"] = [
                {"index": c.index, "input": c.case.input, "reason": c.reject_reason}
                for c in self.cases
                if not c.accepted
            ]
        return payload


# ---------------------------------------------------------------- 任务侧


JOB_QUEUED = "queued"
JOB_RUNNING = "running"
JOB_SUCCEEDED = "succeeded"
JOB_PARTIAL = "partial"
JOB_FAILED = "failed"
JOB_CANCELLED = "cancelled"

TERMINAL_STATUSES = {JOB_SUCCEEDED, JOB_PARTIAL, JOB_FAILED, JOB_CANCELLED}


@dataclass
class Job:
    job_id: str
    status: str = JOB_QUEUED
    stage: str = "pending"
    progress: int = 0
    message: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    error: dict[str, Any] | None = None
    dataset_id: str | None = None
    files: list[str] = field(default_factory=list)

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "status": self.status,
            "stage": self.stage,
            "progress": self.progress,
            "message": self.message,
            "files": self.files,
            "dataset_id": self.dataset_id,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "error": self.error,
        }
