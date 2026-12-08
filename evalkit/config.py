"""配置。全部可由环境变量覆盖，不改代码就能适配客户现场。"""

from __future__ import annotations

import os
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Config:
    # ---- opencode 连接（双容器，API 与 opencode 共享 network namespace）
    base_url: str = "http://127.0.0.1:4096"
    model: str | None = None  # 例："openai/qwen-max"，None 表示用服务端默认
    agent: str | None = "readonly"  # 只读 agent 名，必须与 opencode 侧配置一致
    request_timeout: float = 60.0  # 单次 HTTP 调用
    generate_timeout: float = 600.0  # 整个生成阶段
    poll_interval: float = 0.5

    # ---- 输入约束（超限即拒绝，不做静默降级）
    max_files: int = 10
    max_file_bytes: int = 50 * 1024 * 1024
    max_rows_per_sheet: int = 5000
    max_cell_chars: int = 800
    include_hidden_sheets: bool = False

    # ---- 路径
    workspace_root: Path = Path("/data/workspace")
    dataset_root: Path = Path("/data/datasets")
    keep_workspace: bool = False  # 排障时置 True，保留 md 与原始文件

    # ---- 生成
    default_max_cases: int = 20
    retry_on_parse_error: int = 1
    max_workers: int = 2

    @classmethod
    def from_env(cls, prefix: str = "EVALKIT_") -> "Config":
        """从环境变量构造，未设置的项用默认值。"""
        raw: dict[str, Any] = {}
        for f in fields(cls):
            key = f"{prefix}{f.name.upper()}"
            if key not in os.environ:
                continue
            value: Any = os.environ[key]
            if f.type in ("int", int):
                value = int(value)
            elif f.type in ("float", float):
                value = float(value)
            elif f.type in ("bool", bool):
                value = value.strip().lower() in ("1", "true", "yes", "on")
            elif "Path" in str(f.type):
                value = Path(value)
            elif "None" in str(f.type) and value.strip().lower() in ("", "none", "null"):
                value = None
            raw[f.name] = value
        return cls(**raw)

    def ensure_dirs(self) -> None:
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self.dataset_root.mkdir(parents=True, exist_ok=True)
