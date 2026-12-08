"""输出校验 —— 整个产品的质量闸门。

核心思路：**不信任模型，只信任知识文件本身**。
md 是我们自己生成的，行号是确定的，所以模型给的每一个引用都能被核验。

只有一件事是硬拒：**引用不存在**。因为那是唯一能 100% 判定为错的。
其余（数字对不上、疑似不实）一律软标记，保留给人看——避免误杀。
"""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable

from .models import Case, Citation, Coverage, MissingRow, RenderedDoc, VerifiedCase

# [文件名:L12] / [文件名:L12-L15]
CITE_RE = re.compile(r"\[\s*([^\[\]:\n]{1,120}?)\s*:\s*L(\d+)(?:\s*-\s*L(\d+))?\s*\]")
# 数字、百分比、日期 —— 幻觉最容易出现在这里
NUM_RE = re.compile(r"\d{4}-\d{2}-\d{2}|\d+(?:\.\d+)?%?")
# 引号里的术语
QUOTED_RE = re.compile(r"[「“\"]([^」”\"]{2,40})[」”\"]")

_PUNCT = re.compile(r"[\s，。、；：,.;:!?！？（）()\[\]【】\"'“”‘’`]")


def normalize(text: str) -> str:
    """归一化，用于去重和实体比对。"""
    text = unicodedata.normalize("NFKC", text or "")
    return _PUNCT.sub("", text).lower()


def parse_citations(text: str) -> list[Citation]:
    citations: list[Citation] = []
    for match in CITE_RE.finditer(text or ""):
        start = int(match.group(2))
        end = int(match.group(3)) if match.group(3) else start
        if end < start:
            start, end = end, start
        citations.append(
            Citation(raw=match.group(0), doc=match.group(1).strip(), start=start, end=end)
        )
    return citations


def _resolve_doc(name: str, docs: dict[str, RenderedDoc]) -> RenderedDoc | None:
    if name in docs:
        return docs[name]
    if name in {"本文件", "该文件", "此文件", "this"} and len(docs) == 1:
        return next(iter(docs.values()))
    base = name.rsplit("/", 1)[-1]
    for key, doc in docs.items():
        if key == base:
            return doc
        if key.rsplit(".", 1)[0] == base.rsplit(".", 1)[0]:
            return doc
    return None


def _missing_entities(expected: str, source: str) -> list[str]:
    source_norm = normalize(source)
    missing: list[str] = []
    for token in NUM_RE.findall(expected or ""):
        if normalize(token) not in source_norm:
            missing.append(token)
    for token in QUOTED_RE.findall(expected or ""):
        if normalize(token) not in source_norm:
            missing.append(f"「{token}」")
    seen: set[str] = set()
    return [t for t in missing if not (t in seen or seen.add(t))]


def _verify_one(index: int, case: Case, docs: dict[str, RenderedDoc]) -> VerifiedCase:
    verified = VerifiedCase(case=case, index=index)
    blob = "\n".join([case.input, case.expected, *case.evidence])
    citations = parse_citations(blob)
    verified.citations = citations

    if not citations:
        verified.accepted = False
        verified.reject_reason = "没有任何引用标记"
        return verified

    sources: list[str] = []
    fatal: list[str] = []
    for citation in citations:
        doc = _resolve_doc(citation.doc, docs)
        if doc is None:
            fatal.append(f"引用了不存在的文件「{citation.doc}」")
            continue
        span = doc.block(citation.start, citation.end)
        if not span.strip():
            fatal.append(f"{doc.doc_name}:L{citation.start}-L{citation.end} 越界或为空")
            continue
        sources.append(span)
        for sheet, row_no in doc.rows_in(citation.start, citation.end):
            verified.resolved_rows.add((doc.doc_name, sheet, row_no))

    if fatal:
        verified.accepted = False
        verified.reject_reason = "；".join(fatal[:3])
        return verified

    missing = _missing_entities(case.expected, "\n".join(sources))
    if missing:
        verified.issues.append(f"期望结果中的 {missing} 未在引用原文中出现")
    if not verified.resolved_rows:
        verified.issues.append("引用落在正文段落，未定位到数据行")
    return verified


def verify_cases(
    cases: Iterable[Case], docs: dict[str, RenderedDoc]
) -> tuple[list[VerifiedCase], Coverage, dict[str, int]]:
    """校验 + 去重 + 算覆盖率。返回 (全部用例, 覆盖率, 统计)。"""
    verified = [_verify_one(i, case, docs) for i, case in enumerate(cases)]

    stats = {"total": len(verified), "rejected": 0, "duplicates": 0, "flagged": 0}
    seen_input: set[str] = set()
    seen_row_type: set[tuple[frozenset[tuple[str, str, int]], str]] = set()

    for item in verified:
        if not item.accepted:
            stats["rejected"] += 1
            continue
        key = normalize(item.case.input)
        row_key = (frozenset(item.resolved_rows), item.case.type)
        duplicated = key in seen_input or (item.resolved_rows and row_key in seen_row_type)
        if duplicated:
            item.accepted = False
            item.reject_reason = "与已有用例重复"
            stats["duplicates"] += 1
            continue
        seen_input.add(key)
        if item.resolved_rows:
            seen_row_type.add(row_key)
        if item.issues:
            stats["flagged"] += 1

    return verified, _coverage(verified, docs), stats


def _coverage(verified: list[VerifiedCase], docs: dict[str, RenderedDoc]) -> Coverage:
    total = sum(len(rd.row_lines) for rd in docs.values())
    covered: set[tuple[str, str, int]] = set()
    for item in verified:
        if item.accepted:
            covered |= item.resolved_rows

    missing: list[MissingRow] = []
    for doc in docs.values():
        for (sheet, row_no), line_no in doc.row_lines.items():
            if (doc.doc_name, sheet, row_no) in covered:
                continue
            preview = doc.block(line_no).strip()
            if len(preview) > 100:
                preview = preview[:100] + "…"
            missing.append(
                MissingRow(doc_name=doc.doc_name, sheet=sheet, row_no=row_no, preview=preview)
            )

    missing.sort(key=lambda m: (m.doc_name, m.sheet, m.row_no))
    return Coverage(total_rows=total, covered_rows=len(covered), missing=missing)
