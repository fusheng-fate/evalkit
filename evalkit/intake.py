"""上传文件接入：类型白名单、体积上限、内容去重、落盘。

内网服务的输入不可信，三层拦截都在这里，不合格的文件绝不进入解析阶段。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .errors import IntakeError

ALLOWED_SUFFIXES = {".xlsx", ".xlsm", ".csv", ".txt", ".md", ".markdown"}

# 明确告诉用户该怎么办，而不是只说"不支持"
REJECT_HINT = {
    ".xls": "不支持 .xls 老格式，请另存为 .xlsx",
    ".docx": "暂不支持 Word，请先转成 .txt 或 .md",
    ".doc": "暂不支持 Word，请先转成 .txt 或 .md",
    ".pdf": "暂不支持 PDF，请先转成 .txt",
}

# 允许中文、字母、数字、下划线与少量符号，其余替换掉
_UNSAFE = re.compile(r"[^\w\u4e00-\u9fff.\-]+", re.UNICODE)


@dataclass(frozen=True)
class SavedFile:
    doc_id: str
    name: str
    suffix: str
    size: int
    path: Path


def _safe_name(filename: str) -> str:
    base = Path(filename or "upload").name  # 去掉任何路径成分
    cleaned = _UNSAFE.sub("_", base).strip("._") or "upload"
    return cleaned[:120]


def save_bytes(data: bytes, filename: str, dest_dir: Path, cfg: Config) -> SavedFile:
    """校验并落盘一个上传文件。"""
    name = _safe_name(filename)
    suffix = Path(name).suffix.lower()

    if suffix in REJECT_HINT:
        raise IntakeError(f"{name}: {REJECT_HINT[suffix]}")
    if suffix not in ALLOWED_SUFFIXES:
        allowed = "、".join(sorted(ALLOWED_SUFFIXES))
        raise IntakeError(f"{name}: 不支持的类型 {suffix or '(无扩展名)'}，允许 {allowed}")
    if not data:
        raise IntakeError(f"{name}: 空文件")
    if len(data) > cfg.max_file_bytes:
        limit = cfg.max_file_bytes // (1024 * 1024)
        raise IntakeError(f"{name}: 超过 {limit}MB 上限")

    doc_id = hashlib.sha256(data).hexdigest()[:16]
    dest_dir.mkdir(parents=True, exist_ok=True)
    path = dest_dir / f"{doc_id}{suffix}"
    if path.exists():
        path.unlink()  # 同内容重复上传，覆盖即可
    path.write_bytes(data)
    return SavedFile(doc_id=doc_id, name=name, suffix=suffix, size=len(data), path=path)
