"""导出：JSON 与 Excel。

业务方要的是能直接看的表，评测系统要的是 JSON，两个都给。
未覆盖行单独一个 sheet —— 一次性任务下，"哪些规则没出题"比覆盖率数字更有用。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import Dataset


def to_json(dataset: Dataset) -> dict[str, Any]:
    return dataset.to_dict(include_rejected=True)


def write_json(dataset: Dataset, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        json.dump(to_json(dataset), fh, ensure_ascii=False, indent=2)
    return path


def write_xlsx(dataset: Dataset, path: Path) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    path.parent.mkdir(parents=True, exist_ok=True)
    accepted = [c for c in dataset.cases if c.accepted]

    wb = Workbook()
    ws = wb.active
    ws.title = "用例"

    headers = ["序号", "输入", "期望结果", "类型", "来源文件", "引用", "校验标记"]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="DDEBF7")

    for idx, item in enumerate(accepted, start=1):
        cited = sorted({(doc, row) for doc, _sheet, row in item.resolved_rows})
        sources = "；".join(f"{doc}:L{row}" for doc, row in cited) or ""
        ws.append(
            [
                idx,
                item.case.input,
                item.case.expected,
                item.case.type,
                sources,
                " ".join(c.raw for c in item.citations),
                "；".join(item.issues),
            ]
        )

    for column, width in zip("ABCDEFG", (6, 46, 36, 8, 26, 26, 30), strict=False):
        ws.column_dimensions[column].width = width

    if dataset.coverage.missing:
        ms = wb.create_sheet("未覆盖行")
        ms.append(["文件", "Sheet", "行号", "该行内容摘要"])
        for cell in ms[1]:
            cell.font = Font(bold=True)
        for miss in dataset.coverage.missing:
            ms.append([miss.doc_name, miss.sheet, miss.row_no, miss.preview])
        for column, width in zip("ABCD", (24, 16, 8, 70), strict=False):
            ms.column_dimensions[column].width = width

    meta = wb.create_sheet("说明")
    meta.append(["项", "值"])
    for cell in meta[1]:
        cell.font = Font(bold=True)
    meta.append(["数据集 ID", dataset.dataset_id])
    meta.append(["任务 ID", dataset.job_id])
    meta.append(["生成时间", dataset.created_at.isoformat()])
    meta.append(["模型", dataset.model or "(服务端默认)"])
    meta.append(["用例数", len(accepted)])
    meta.append(["被拒", dataset.rejected])
    meta.append(["重复", dataset.duplicates])
    meta.append(["知识行数", dataset.coverage.total_rows])
    meta.append(["覆盖行数", dataset.coverage.covered_rows])
    meta.append(["覆盖率", f"{dataset.coverage.ratio:.1%}"])
    meta.append(["原始提示词", dataset.prompt])
    for note in dataset.notes:
        meta.append(["提示", note])
    meta.column_dimensions["A"].width = 14
    meta.column_dimensions["B"].width = 90

    wb.save(path)
    return path
