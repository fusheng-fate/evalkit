"""token 估算。

内网无法下载 tiktoken 的 BPE 文件，所以用字符启发式，且刻意**高估**——
预算宁可保守，爆窗口不可接受。
"""

from __future__ import annotations

import re

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff]")
_LATIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-.@/]*")


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    cjk = len(_CJK.findall(text))
    latin = len(_LATIN.findall(text))
    other = max(0, len(text) - cjk - sum(len(m) for m in _LATIN.findall(text)))
    return max(1, int(cjk * 1.0 + latin * 1.3 + other / 4.0 + 0.999))
