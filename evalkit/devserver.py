"""本地开发辅助：起一个 opencode 进程。

**生产不要用它。** 生产是两个容器，opencode 由编排层管。
这里只是让开发时不必每次拉两个容器起来。
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import time
from pathlib import Path


class DevServerError(RuntimeError):
    pass


def find_binary(explicit: str | None = None) -> Path:
    for candidate in filter(
        None,
        [
            explicit,
            os.environ.get("OPENCODE_BIN"),
            shutil.which("opencode"),
            str(Path.home() / ".opencode" / "bin" / "opencode"),
        ],
    ):
        path = Path(candidate)
        if path.is_file():
            return path
    raise DevServerError(
        "找不到 opencode 可执行文件。请设置 OPENCODE_BIN 或安装 opencode。\n"
        "注意：本包不会自动下载二进制（内网要求禁网）。"
    )


def _free_port(host: str) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def spawn(
    binary: str | None = None,
    hostname: str = "127.0.0.1",
    port: int | None = None,
    data_home: str | None = None,
    log_path: str | None = "opencode-dev.log",
    ready_timeout: float = 45.0,
) -> tuple[subprocess.Popen[bytes], str]:
    """启动 opencode serve 并等到就绪，返回 (进程, base_url)。"""
    from .client import OpencodeClient

    path = find_binary(binary)
    port = port or _free_port(hostname)
    env = dict(os.environ)
    env["OPENCODE_DISABLE_AUTOUPDATE"] = "1"
    if data_home:
        Path(data_home).mkdir(parents=True, exist_ok=True)
        env["HOME"] = data_home
        env["XDG_DATA_HOME"] = str(Path(data_home) / "data")
        env["XDG_CONFIG_HOME"] = str(Path(data_home) / "config")

    log = open(log_path, "ab") if log_path else subprocess.DEVNULL
    proc = subprocess.Popen(
        [str(path), "serve", "--hostname", hostname, "--port", str(port)],
        stdout=log,
        stderr=subprocess.STDOUT if log is not subprocess.DEVNULL else subprocess.DEVNULL,
        env=env,
        start_new_session=True,
    )

    base_url = f"http://{hostname}:{port}"
    client = OpencodeClient(base_url, timeout=3.0)
    deadline = time.monotonic() + ready_timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise DevServerError(f"opencode 提前退出，code={proc.returncode}，见日志 {log_path}")
        if client.healthy():
            return proc, base_url
        time.sleep(0.25)
    proc.kill()
    raise DevServerError(f"opencode 在 {ready_timeout}s 内未就绪")
