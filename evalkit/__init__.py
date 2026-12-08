"""evalkit —— 知识驱动的评测数据集生成。

对外的四个入口：

    from evalkit import Config, Runner, MemoryStore
    from evalkit.router import build_router

依赖方向刻意做成单向的：

    config / errors / models          ← 谁都可以依赖
    intake → extract → markdown       ← 知识预处理
    prompt / parse / verify / export  ← 生成与校验
    client                            ← opencode 瘦客户端
    runner                            ← 编排
    router                            ← 唯一依赖 FastAPI 的模块

所以除了 router.py，整个包可以在任何纯 Python 环境里跑（含单元测试）。
"""

from .config import Config
from .errors import (
    EvalKitError,
    ExtractionError,
    IntakeError,
    JobCancelled,
    OutputParseError,
    UpstreamError,
    UpstreamTimeout,
    UpstreamUnavailable,
)
from .models import Case, Coverage, Dataset, Doc, Job, RenderedDoc, VerifiedCase
from .runner import Runner
from .store import MemoryStore, Store

__version__ = "1.0.0"

__all__ = [
    "Case",
    "Config",
    "Coverage",
    "Dataset",
    "Doc",
    "EvalKitError",
    "ExtractionError",
    "IntakeError",
    "Job",
    "JobCancelled",
    "MemoryStore",
    "OutputParseError",
    "RenderedDoc",
    "Runner",
    "Store",
    "UpstreamError",
    "UpstreamTimeout",
    "UpstreamUnavailable",
    "VerifiedCase",
    "__version__",
]
