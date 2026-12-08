"""测试夹具。

刻意不用 pytest 的 `tmp_path`：它走 `tempfile.mkdtemp`，在 Windows 上以 0700
创建目录，某些受限令牌（含 CI 沙箱）会因此拿不到目录的列举权限。
这里用 `mkdir()`（默认权限）自建，跨环境都稳。
"""

from __future__ import annotations

import itertools
import os
import shutil
import uuid
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent / ".testtmp"
_counter = itertools.count()


@pytest.fixture()
def workdir() -> Path:
    _ROOT.mkdir(parents=True, exist_ok=True)
    path = _ROOT / f"t{next(_counter)}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    path.mkdir(parents=True, exist_ok=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)
