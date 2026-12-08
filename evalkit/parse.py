"""解析模型输出。

模型不一定守格式，所以这里逐级降级：
1. 整段就是 JSON 数组 / `{"cases":[...]}`
2. 被 ``` 包住
3. 文本里第一个 `[...]` 片段
4. 一行一个 JSON 对象（JSONL）
5. 逐个 `{...}` 对象

任何一级成功就算成功——黑盒场景下，能捞出来就别丢。
"""

from __future__ import annotations

import json
import re
from typing import Any

from .errors import OutputParseError
from .models import Case

_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "input": ("input", "输入", "question", "query", "用户输入", "场景"),
    "expected": ("expected", "期望", "期望结果", "预期", "answer", "输出", "结果"),
    "evidence": ("evidence", "引用", "来源", "证据", "citation", "source"),
    "type": ("type", "类型", "类别"),
    "rationale": ("rationale", "理由", "说明", "依据"),
}

_FENCE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*|\s*```\s*$")


def _pick(obj: dict[str, Any], field: str) -> Any:
    for key in _FIELD_ALIASES[field]:
        if key in obj:
            return obj[key]
    return None


def _pick_str(obj: dict[str, Any], field: str) -> str:
    value = _pick(obj, field)
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return " ".join(str(v) for v in value).strip()
    return str(value).strip()


def _to_case(obj: dict[str, Any]) -> Case | None:
    text_in = _pick_str(obj, "input")
    text_out = _pick_str(obj, "expected")
    if not text_in or not text_out:
        return None
    raw_evidence = _pick(obj, "evidence")
    if isinstance(raw_evidence, str):
        evidence = [raw_evidence]
    elif isinstance(raw_evidence, (list, tuple)):
        evidence = [str(e) for e in raw_evidence]
    else:
        evidence = []
    return Case(
        input=text_in,
        expected=text_out,
        evidence=evidence,
        type=_pick_str(obj, "type"),
        rationale=_pick_str(obj, "rationale"),
        raw=obj,
    )


def _balanced_array(text: str) -> list[Any] | None:
    """找到第一个配平的 [...] 并解析，正确处理字符串里的括号。"""
    start = text.find("[")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                try:
                    data = json.loads(text[start : i + 1])
                except json.JSONDecodeError:
                    return None
                return data if isinstance(data, list) else None
    return None


def _objects_from(text: str) -> list[dict[str, Any]]:
    cleaned = _FENCE.sub("", text.strip())

    # 1 / 2：整段解析
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        data = None
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for key in ("cases", "data", "items", "用例", "result"):
            if isinstance(data.get(key), list):
                return [x for x in data[key] if isinstance(x, dict)]

    # 3：第一个配平的数组
    array = _balanced_array(cleaned)
    if array:
        return [x for x in array if isinstance(x, dict)]

    # 4：JSONL
    out: list[dict[str, Any]] = []
    for line in cleaned.splitlines():
        line = line.strip().rstrip(",")
        if not (line.startswith("{") and line.endswith("}")):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    if out:
        return out

    # 5：逐个 {..}
    for match in re.finditer(r"\{[^{}]*\}", cleaned, flags=re.S):
        try:
            obj = json.loads(match.group(0))
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and ({"input", "输入"} & set(obj)):
            out.append(obj)
    return out


def parse_cases(text: str) -> list[Case]:
    """把模型输出解析成 Case 列表。解析不出任何用例时抛 OutputParseError。"""
    if not text or not text.strip():
        raise OutputParseError("模型输出为空")
    objects = _objects_from(text)
    cases = [c for c in (_to_case(o) for o in objects) if c is not None]
    if not cases:
        snippet = text.strip()[:400].replace("\n", " ")
        raise OutputParseError(f"输出里找不到合规用例（需要 input 与 expected 字段）：{snippet}")
    return cases
