"""把 Doc 渲染成 agent 可读的 Markdown，并产出「行号 → 出处」映射。

三个刻意决定：

1. **引用用 md 行号**（`[文件名:L12]`）—— agent 用 read/grep 看到的就是这些行号，
   让它引用自己真正看得见的东西，比让它引用 Excel 行号可靠得多。
2. **表格保留原始 Excel 行号列** —— 人要能对上原始表。
3. **引用规范写在文件头** —— agent 一打开文件就看到，不靠提示词反复强调。
"""

from __future__ import annotations

from pathlib import Path

from .models import Doc, RenderedDoc, Table

MAX_COLS_FOR_TABLE = 8


class _Builder:
    """行号必须与 md 物理行严格一一对应，所以 add() 只接受单行文本。"""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.map: dict[int, dict[str, object]] = {}

    def add(self, text: str = "", loc: dict[str, object] | None = None) -> int:
        if "\n" in text:
            raise ValueError("add() 只接受单行文本，多行请拆开")
        self.lines.append(text)
        n = len(self.lines)
        if loc:
            self.map[n] = loc
        return n


def _cell(text: str) -> str:
    return text.replace("|", "\\|").strip()


def render(doc: Doc) -> RenderedDoc:
    b = _Builder()
    row_lines: dict[tuple[str, int], int] = {}

    b.add(f"# {doc.doc_name}")
    b.add()
    b.add("> 引用规范：引用本文件内容时必须使用行号标记 `[文件名:L行号]`，")
    b.add("> 跨多行写 `[文件名:L12-L15]`。行号必须是本文件中真实存在的行，禁止编造。")
    b.add()

    for table in doc.tables:
        _render_table(b, table, row_lines)

    if doc.sections:
        b.add("## 正文")
        b.add()
        for sec in doc.sections:
            for line in sec.text.split("\n"):
                b.add(line, {"loc": sec.locator})
            b.add()

    return RenderedDoc(
        doc_name=doc.doc_name,
        md="\n".join(b.lines),
        line_map=b.map,
        row_lines=row_lines,
    )


def _render_table(
    b: _Builder, table: Table, row_lines: dict[tuple[str, int], int]
) -> None:
    b.add(f"## Sheet: {table.sheet}（{len(table.rows)} 行数据）")
    b.add()

    if len(table.names) <= MAX_COLS_FOR_TABLE:
        b.add("| # | " + " | ".join(_cell(n) for n in table.names) + " |")
        b.add("| --- | " + " | ".join("---" for _ in table.names) + " |")
        for row in table.rows:
            cells = " | ".join(_cell(v) for v in row.values)
            n = b.add(f"| {row.row_no} | {cells} |", {"sheet": table.sheet, "row": row.row_no})
            row_lines[(table.sheet, row.row_no)] = n
        b.add()
        return

    # 宽表用 KV 形式：8 列以上的 md 表格，模型会把列对错
    for row in table.rows:
        # 引用区间从标题行开始，这样校验能同时看到行号和内容
        first = b.add(f"### 第 {row.row_no} 行", {"sheet": table.sheet, "row": row.row_no})
        for name, value in row.pairs:
            b.add(f"- {_cell(name)}: {_cell(value)}")
        for ln in range(first, len(b.lines) + 1):
            b.map[ln] = {"sheet": table.sheet, "row": row.row_no}
        row_lines[(table.sheet, row.row_no)] = first
        b.add()


def md_filename(doc_name: str, taken: set[str] | None = None) -> str:
    """从原文件名派生 md 文件名，冲突时加后缀。"""
    stem = Path(doc_name).stem or "knowledge"
    name = f"{stem}.md"
    if taken is None or name not in taken:
        return name
    i = 2
    while f"{stem}-{i}.md" in taken:
        i += 1
    return f"{stem}-{i}.md"


def write_markdown(rd: RenderedDoc, dest_dir: Path, filename: str | None = None) -> Path:
    """落盘。用 newline="" 保持 LF，避免 Windows 换行把行号搞乱。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    path = dest_dir / (filename or md_filename(rd.doc_name))
    with path.open("w", encoding="utf-8", newline="") as fh:
        fh.write(rd.md)
        if not rd.md.endswith("\n"):
            fh.write("\n")
    return path
