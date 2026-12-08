"""知识预处理测试：脏 Excel 能不能被正确解析、md 行号能不能对上。"""

from __future__ import annotations

from pathlib import Path

import pytest

from evalkit import extract, markdown
from evalkit.config import Config
from evalkit.errors import IntakeError
from evalkit.intake import save_bytes
from tests.fixtures import txt_bytes, wide_xlsx_bytes, xlsx_bytes


def _cfg(workdir: Path) -> Config:
    return Config(workspace_root=workdir / "ws", dataset_root=workdir / "ds")


def _load(workdir: Path, data: bytes, name: str):
    cfg = _cfg(workdir)
    saved = save_bytes(data, name, workdir / "in", cfg)
    doc = extract.load(
        saved.path, doc_id=saved.doc_id, doc_name=saved.name, suffix=saved.suffix, cfg=cfg
    )
    return cfg, saved, doc


def test_two_row_header_and_merged_cells(workdir: Path) -> None:
    _, _, doc = _load(workdir, xlsx_bytes(), "退款规则.xlsx")
    assert len(doc.tables) == 1
    table = doc.tables[0]

    assert table.sheet == "退款规则"
    # 两行表头合并成「一级/二级」
    assert table.names[0] == "基础信息/业务线"
    assert table.names[2] == "退款规则/处理方式"
    assert table.names[4] == "时效/期限(天)"
    # 纵向合并已铺平：三行都能拿到「电商」
    assert [row.row_no for row in table.rows] == [3, 4, 5, 6]
    assert table.rows[1].values[0] == "电商"
    # 单元格里的竖线被转义，不会破坏表格结构
    assert table.rows[2].values[2] == "需人工审核/48小时"
    # 异常信息必须可见
    assert any("两行表头" in note for note in doc.notes)


def test_row_numbers_are_original(workdir: Path) -> None:
    _, _, doc = _load(workdir, xlsx_bytes(), "退款规则.xlsx")
    rows = doc.tables[0].rows
    # 第一条数据在 Excel 的第 3 行（表头占 1-2 行）
    assert rows[0].row_no == 3
    assert rows[-1].row_no == 6
    assert doc.total_rows == 4


def test_render_line_map_points_back_to_rows(workdir: Path) -> None:
    _, _, doc = _load(workdir, xlsx_bytes(), "退款规则.xlsx")
    rendered = markdown.render(doc)

    lines = rendered.lines
    assert lines[0] == "# 退款规则.xlsx"
    assert "引用规范" in lines[2]

    line_no = next(i for i, text in enumerate(lines, 1) if text.startswith("| 3 |"))
    assert rendered.line_map[line_no]["sheet"] == "退款规则"
    assert rendered.line_map[line_no]["row"] == 3
    assert rendered.row_lines[("退款规则", 3)] == line_no
    assert "全额退款" in rendered.block(line_no)
    assert rendered.rows_in(line_no, line_no) == {("退款规则", 3)}


def test_markdown_written_with_lf(workdir: Path) -> None:
    cfg, _, doc = _load(workdir, xlsx_bytes(), "退款规则.xlsx")
    rendered = markdown.render(doc)
    path = markdown.write_markdown(rendered, workdir / "kb", "退款规则.md")

    raw = path.read_bytes()
    assert b"\r\n" not in raw, "换行必须是 LF，否则行号会错"
    assert raw.decode("utf-8") == path.read_text(encoding="utf-8")


def test_wide_table_uses_kv_blocks(workdir: Path) -> None:
    _, _, doc = _load(workdir, wide_xlsx_bytes(), "宽表.xlsx")
    rendered = markdown.render(doc)
    assert "### 第 3 行" in rendered.md

    line_no = rendered.row_lines[("宽表", 3)]
    assert rendered.block(line_no).startswith("### 第 3 行")
    assert rendered.line_map[line_no + 1]["row"] == 3


def test_text_file_becomes_sections(workdir: Path) -> None:
    _, _, doc = _load(workdir, txt_bytes(), "售后政策.txt")
    assert doc.sections, "文本文件应解析成段落"
    assert doc.sections[0].locator.startswith("第")
    rendered = markdown.render(doc)
    assert "## 正文" in rendered.md
    assert any(loc.get("loc") for loc in rendered.line_map.values())


def test_reject_old_xls_with_actionable_message(workdir: Path) -> None:
    cfg = _cfg(workdir)
    with pytest.raises(IntakeError) as exc_info:
        save_bytes(b"whatever", "旧表.xls", workdir / "in", cfg)
    assert ".xlsx" in str(exc_info.value)


def test_reject_path_traversal_name(workdir: Path) -> None:
    cfg = _cfg(workdir)
    saved = save_bytes(xlsx_bytes(), "../../etc/passwd.xlsx", workdir / "in", cfg)
    assert saved.path.parent == workdir / "in"
