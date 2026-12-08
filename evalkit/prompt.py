"""提示词构造。

用户的提示词原样保留 —— 我们不解析、不校验、不约束它。
我们只**在后面追加一段输出契约**，因为校验层需要固定的引用格式，
这是系统能保证「每条用例都有出处」的唯一前提。
"""

from __future__ import annotations

from typing import Sequence

OUTPUT_CONTRACT = """## 输出要求（必须严格遵守）

1. 只输出一个 JSON 数组，不要输出任何解释、前言、总结，不要用 ``` 代码块包裹。
2. 数组每一项的字段：
   - `input`：具体的用户输入或场景描述，必须是可独立理解的句子
   - `expected`：可判定的期望结果
   - `evidence`：证据引用，格式 `[文件名:L行号]`；跨行写 `[文件名:L12-L14]`
   - `type`：`正向` / `边界` / `反例` 三者之一
3. `evidence` 里的行号必须是知识文件中真实存在的行，**禁止编造或估算**。
   每条用例至少要有一个 evidence。
4. 尽量让用例覆盖不同的知识行，不要围绕同一行反复出题。"""

REPAIR_PROMPT = """你上一次的输出无法被解析成 JSON 数组。
请重新输出，且**只输出 JSON 数组本身**：
- 不要任何解释、前言、总结
- 不要 ``` 代码块围栏
- 每一对的字段必须是 input / expected / evidence / type
- evidence 用 `[文件名:L行号]` 格式，行号必须真实存在"""


def build_prompt(
    user_prompt: str,
    doc_names: Sequence[str],
    max_cases: int | None = None,
    extra_rules: str = "",
) -> str:
    files = "\n".join(f"- {n}" for n in doc_names)
    parts = [
        "你是企业知识库的评测数据集设计助手。下面是你需要参考的知识文件，"
        "它们已经在当前工作目录中。",
        "",
        "## 知识文件",
        files,
        "",
        "请先阅读相关文件（用 read / grep），确认内容后再出题。"
        "不要把知识原文整段抄进结果，只提炼成用例。",
        "",
        "## 需求",
        user_prompt.strip(),
        "",
    ]
    if max_cases:
        parts.append(f"## 数量\n请生成 {max_cases} 条左右用例。")
        parts.append("")
    if extra_rules.strip():
        parts += ["## 额外规则", extra_rules.strip(), ""]
    parts.append(OUTPUT_CONTRACT)
    return "\n".join(parts)
