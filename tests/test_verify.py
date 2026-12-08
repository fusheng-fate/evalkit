"""解析与校验测试：模型输出乱不乱、引用假不假，都要挡得住。"""

from __future__ import annotations

from pathlib import Path

import pytest

from evalkit import extract, markdown
from evalkit.config import Config
from evalkit.errors import OutputParseError
from evalkit.intake import save_bytes
from evalkit.models import Case
from evalkit.parse import parse_cases
from evalkit.verify import normalize, parse_citations, verify_cases
from tests.fixtures import txt_bytes, xlsx_bytes


def _docs(workdir: Path) -> dict:
    cfg = Config(workspace_root=workdir / "ws", dataset_root=workdir / "ds")
    docs = {}
    for data, name, md_name in (
        (xlsx_bytes(), "退款规则.xlsx", "退款规则.md"),
        (txt_bytes(), "售后政策.txt", "售后政策.md"),
    ):
        saved = save_bytes(data, name, workdir / "in", cfg)
        doc = extract.load(
            saved.path, doc_id=saved.doc_id, doc_name=saved.name, suffix=saved.suffix, cfg=cfg
        )
        rendered = markdown.render(doc)
        rendered.doc_name = md_name
        docs[md_name] = rendered
    return docs


def _row_line(docs: dict, md_name: str = "退款规则.md") -> int:
    lines = docs[md_name].lines
    return next(i for i, text in enumerate(lines, 1) if text.startswith("| 3 |"))


# ---------------------------------------------------------------- 解析


def test_parse_plain_array() -> None:
    text = '[{"input":"a","expected":"b","evidence":"[x.md:L1]","type":"正向"}]'
    cases = parse_cases(text)
    assert len(cases) == 1
    assert cases[0].input == "a"
    assert cases[0].evidence == ["[x.md:L1]"]


def test_parse_fenced_and_wrapped() -> None:
    fenced = '```json\n[{"input":"a","expected":"b"}]\n```'
    assert parse_cases(fenced)[0].input == "a"

    wrapped = '{"cases": [{"input":"a","expected":"b"}]}'
    assert parse_cases(wrapped)[0].expected == "b"


def test_parse_jsonl() -> None:
    text = '{"input":"a","expected":"b"}\n{"input":"c","expected":"d"}\n'
    assert len(parse_cases(text)) == 2


def test_parse_with_prose_around() -> None:
    text = '好的，我生成了以下用例：\n[{"input":"a","expected":"b"}]\n希望有帮助。'
    assert parse_cases(text)[0].input == "a"


def test_parse_chinese_field_aliases() -> None:
    text = '[{"输入":"a","期望":"b","引用":"[x.md:L1]","类型":"边界"}]'
    case = parse_cases(text)[0]
    assert (case.input, case.expected, case.type) == ("a", "b", "边界")


def test_parse_garbage_raises() -> None:
    with pytest.raises(OutputParseError):
        parse_cases("完全不是 JSON 的一段话")


# ---------------------------------------------------------------- 校验


def test_citation_parsing(workdir: Path) -> None:
    citations = parse_citations("见 [退款规则.md:L12] 与 [退款规则.md:L20-L22]")
    assert len(citations) == 2
    assert (citations[1].start, citations[1].end) == (20, 22)


def test_valid_case_is_accepted(workdir: Path) -> None:
    docs = _docs(workdir)
    line = _row_line(docs)
    case = Case(input="签收第5天申请退货", expected="全额退款", evidence=[f"[退款规则.md:L{line}]"])
    verified, coverage, stats = verify_cases([case], docs)

    assert verified[0].accepted
    assert not verified[0].issues
    assert verified[0].resolved_rows == {("退款规则.md", "退款规则", 3)}
    assert coverage.total_rows == 4
    assert coverage.covered_rows == 1
    assert stats["rejected"] == 0


def test_unknown_file_is_hard_rejected(workdir: Path) -> None:
    docs = _docs(workdir)
    case = Case(input="a", expected="b", evidence=["[不存在的文件.md:L1]"])
    verified, _, stats = verify_cases([case], docs)

    assert not verified[0].accepted
    assert "不存在的文件" in verified[0].reject_reason
    assert stats["rejected"] == 1


def test_out_of_range_line_is_hard_rejected(workdir: Path) -> None:
    docs = _docs(workdir)
    case = Case(input="a", expected="b", evidence=["[退款规则.md:L99999]"])
    verified, _, _ = verify_cases([case], docs)
    assert not verified[0].accepted


def test_case_without_citation_is_hard_rejected(workdir: Path) -> None:
    docs = _docs(workdir)
    verified, _, _ = verify_cases([Case(input="a", expected="b")], docs)
    assert not verified[0].accepted
    assert "引用" in verified[0].reject_reason


def test_fabricated_number_is_flagged_not_rejected(workdir: Path) -> None:
    docs = _docs(workdir)
    line = _row_line(docs)
    case = Case(input="a", expected="退款 999 元", evidence=[f"[退款规则.md:L{line}]"])
    verified, _, _ = verify_cases([case], docs)

    assert verified[0].accepted, "软标记不应该丢数据"
    assert any("999" in issue for issue in verified[0].issues)


def test_same_input_is_deduped(workdir: Path) -> None:
    docs = _docs(workdir)
    line = _row_line(docs)
    case = Case(input="签收第5天申请退货", expected="全额退款", evidence=[f"[退款规则.md:L{line}]"])
    twin = Case(input="签收第5天申请退货。", expected="全额退款", evidence=[f"[退款规则.md:L{line}]"])

    verified, _, stats = verify_cases([case, twin], docs)
    assert sum(1 for c in verified if c.accepted) == 1
    assert stats["duplicates"] == 1


def test_same_row_different_type_kept(workdir: Path) -> None:
    docs = _docs(workdir)
    line = _row_line(docs)
    a = Case(input="输入一", expected="全额退款", evidence=[f"[退款规则.md:L{line}]"], type="正向")
    b = Case(input="输入二", expected="全额退款", evidence=[f"[退款规则.md:L{line}]"], type="边界")

    verified, _, _ = verify_cases([a, b], docs)
    assert sum(1 for c in verified if c.accepted) == 2, "同一行不同题型都该保留"


def test_normalize_ignores_punctuation() -> None:
    assert normalize("签收后 7 天，可退货。") == normalize("签收后7天可退货")
