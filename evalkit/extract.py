"""把 Excel / CSV / 文本解析成结构化 Doc。

三条刻意保住的性质，后面的校验和覆盖率都依赖它们：

1. **行号保真** —— 每行记录原始 Excel 行号，不重新编号；
2. **结构保真** —— 合并单元格铺平、两行表头拼接，但不合并/拆分数据行；
3. **失败可见** —— 所有跳过、截断、异常都记进 notes，绝不静默。
"""

from __future__ import annotations

import codecs
import csv
import re
from datetime import date, datetime
from pathlib import Path

from .config import Config
from .errors import ExtractionError
from .models import Doc, Row, Section, Table
from .tokenizer import estimate_tokens

_WS = re.compile(r"[ \t\u3000]+")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

MAX_COLS_FOR_TABLE = 8  # 与 markdown.py 保持一致


# ---------------------------------------------------------------- 文本


def _read_text(path: Path) -> tuple[str, str | None]:
    """返回 (文本, 使用的编码)。编码不寻常时返回提示信息。"""
    raw = path.read_bytes()
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw.decode("utf-16"), "utf-16"
    if raw.startswith(codecs.BOM_UTF8):
        return raw.decode("utf-8-sig"), None
    try:
        return raw.decode("utf-8"), None
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("gb18030"), "gb18030"
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
        return text, "utf-8(存在无法解码字符，已替换)"


def _normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CTRL.sub("", text)
    return _WS.sub(" ", text)


def _split_units(text: str, max_tokens: int = 420) -> list[str]:
    units: list[str] = []
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        if estimate_tokens(para) <= max_tokens:
            units.append(para)
            continue
        buf: list[str] = []
        for line in para.split("\n"):
            line = line.rstrip()
            if not line:
                continue
            if buf and estimate_tokens("\n".join(buf)) + estimate_tokens(line) > max_tokens:
                units.append("\n".join(buf))
                buf = []
            buf.append(line)
            if estimate_tokens("\n".join(buf)) >= max_tokens:
                units.append("\n".join(buf))
                buf = []
        if buf:
            units.append("\n".join(buf))
    return units


def _load_text(path: Path, doc: Doc, cfg: Config) -> None:
    text, encoding = _read_text(path)
    if encoding:
        doc.notes.append(f"编码为 {encoding}，已按此解码")
    units = _split_units(_normalize(text))
    if not units:
        doc.notes.append("解析后内容为空")
        return
    for i, unit in enumerate(units):
        doc.sections.append(Section(locator=f"第{i + 1}段", text=unit))


# ---------------------------------------------------------------- 表格


def _fmt_cell(value: object, max_chars: int) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        if (value.hour, value.minute, value.second) == (0, 0, 0):
            return value.date().isoformat()
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    text = _WS.sub(" ", str(value)).replace("\n", " ").replace("|", "/").strip()
    return text[:max_chars]


def _fill_merged(ws, grid: list[list[object]]) -> int:
    """合并单元格把左上角的值铺满整个区域，返回被铺的单元格数。"""
    filled = 0
    for rng in list(ws.merged_cells.ranges):
        r0, c0 = rng.min_row - 1, rng.min_col - 1
        if r0 >= len(grid) or c0 >= len(grid[r0]):
            continue
        value = grid[r0][c0]
        for r in range(rng.min_row - 1, min(rng.max_row, len(grid))):
            for c in range(rng.min_col - 1, min(rng.max_col, len(grid[r]))):
                if not grid[r][c]:
                    grid[r][c] = value
                    filled += 1
    return filled


def _detect_header(grid: list[list[object]], cfg: Config) -> tuple[int, int]:
    """返回 (表头起始行下标, 表头行数)；找不到返回 (-1, 0)。

    两行合并表头的判据：铺平之后**组表头那行会出现重复值**
    （「基础信息」横跨两列 → 铺成两个「基础信息」），下一行是各列真名。
    这比"有没有空格子"可靠，因为铺平后空格子已经没了。
    """
    for idx in range(min(5, len(grid))):
        if sum(1 for v in grid[idx] if _fmt_cell(v, cfg.max_cell_chars)) >= 2:
            start = idx
            break
    else:
        return -1, 0

    width = max(len(r) for r in grid)
    row = [
        _fmt_cell(grid[start][j] if j < len(grid[start]) else "", cfg.max_cell_chars)
        for j in range(width)
    ]
    filled = [v for v in row if v]
    has_dup = len(filled) != len(set(filled))
    has_gap = len(filled) != width

    header_rows = 1
    if (has_dup or has_gap) and start + 1 < len(grid):
        nxt = grid[start + 1]
        below = [
            _fmt_cell(nxt[j] if j < len(nxt) else "", cfg.max_cell_chars) for j in range(width)
        ]
        below_filled = [v for v in below if v]
        below_dup = len(below_filled) != len(set(below_filled))
        if len(below_filled) >= 2 and not (below_dup and not has_dup):
            header_rows = 2
    return start, header_rows


def _build_table(
    grid: list[list[object]], *, sheet: str, doc: Doc, cfg: Config
) -> Table | None:
    if not grid:
        return None
    width = max(len(r) for r in grid)
    start, header_rows = _detect_header(grid, cfg)
    if start < 0:
        doc.notes.append(f"[{sheet}] 未识别到表头（前 5 行没有含 ≥2 个非空单元格的行）")
        return None

    names: list[str] = []
    for j in range(width):
        parts: list[str] = []
        for k in range(header_rows):
            r = start + k
            cell = grid[r][j] if r < len(grid) and j < len(grid[r]) else ""
            text = _fmt_cell(cell, cfg.max_cell_chars)
            if text and text not in parts:
                parts.append(text)
        names.append("/".join(parts) if parts else f"列{j + 1}")
    if header_rows == 2:
        doc.notes.append(f"[{sheet}] 检测到两行表头，列名已合并为「一级/二级」形式")

    rows: list[Row] = []
    data_start = start + header_rows
    for r in range(data_start, len(grid)):
        if len(rows) >= cfg.max_rows_per_sheet:
            doc.notes.append(f"[{sheet}] 超过 {cfg.max_rows_per_sheet} 行，已截断")
            break
        values = [
            _fmt_cell(grid[r][j] if j < len(grid[r]) else "", cfg.max_cell_chars)
            for j in range(width)
        ]
        if not any(values):
            continue
        rows.append(
            Row(
                row_no=r + 1,
                values=values,
                pairs=[(names[j], v) for j, v in enumerate(values) if v],
            )
        )

    if not rows:
        doc.notes.append(f"[{sheet}] 表头下没有数据行")
    return Table(sheet=sheet, names=names, rows=rows)


def _load_xlsx(path: Path, doc: Doc, cfg: Config) -> None:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(filename=str(path), data_only=True, read_only=False)
    except Exception as exc:  # noqa: BLE001 - 统一转成我们的异常类型
        raise ExtractionError(f"{doc.doc_name}: 无法打开 Excel（{exc}）") from exc

    try:
        for ws in wb.worksheets:
            if ws.sheet_state != "visible" and not cfg.include_hidden_sheets:
                doc.notes.append(f"[{ws.title}] 隐藏工作表，已跳过")
                continue
            grid = [list(row) for row in ws.iter_rows(values_only=True)]
            if not grid:
                doc.notes.append(f"[{ws.title}] 空工作表")
                continue
            filled = _fill_merged(ws, grid)
            if filled:
                doc.notes.append(f"[{ws.title}] 合并单元格已铺平（{filled} 个单元格）")
            table = _build_table(grid, sheet=ws.title, doc=doc, cfg=cfg)
            if table:
                doc.tables.append(table)
    finally:
        wb.close()


def _load_csv(path: Path, doc: Doc, cfg: Config) -> None:
    text, encoding = _read_text(path)
    if encoding:
        doc.notes.append(f"编码为 {encoding}，已按此解码")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    grid = [list(row) for row in csv.reader(text.splitlines(), dialect)]
    table = _build_table(grid, sheet=path.stem, doc=doc, cfg=cfg)
    if table:
        doc.tables.append(table)


def load(path: Path, *, doc_id: str, doc_name: str, suffix: str, cfg: Config) -> Doc:
    """解析一个文件。解析不出任何内容时抛 ExtractionError（带 notes）。"""
    doc = Doc(doc_id=doc_id, doc_name=doc_name, suffix=suffix)
    if suffix in {".xlsx", ".xlsm"}:
        _load_xlsx(path, doc, cfg)
    elif suffix == ".csv":
        _load_csv(path, doc, cfg)
    else:
        _load_text(path, doc, cfg)

    if not doc.tables and not doc.sections:
        detail = "；".join(doc.notes) or "未知原因"
        raise ExtractionError(f"{doc_name}: 没有解析出任何可用内容（{detail}）")
    return doc
