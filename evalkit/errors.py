"""异常体系。

每个异常带一个稳定的 `code`，接口层直接透出给前端做分类展示——
客户现场排查时，"模型报错"和"解析失败"必须能一眼分开。
"""

from __future__ import annotations


class EvalKitError(Exception):
    code = "evalkit_error"
    http_status = 500

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail

    def to_dict(self) -> dict[str, str | None]:
        return {"code": self.code, "message": self.message, "detail": self.detail}


class ConfigError(EvalKitError):
    code = "config_error"
    http_status = 500


class IntakeError(EvalKitError):
    """上传文件不合法：类型、大小、空文件。"""

    code = "intake_error"
    http_status = 400


class ExtractionError(EvalKitError):
    """文件解析失败：编码、表头、格式。"""

    code = "extraction_error"
    http_status = 422


class UpstreamUnavailable(EvalKitError):
    """opencode 不可达或进程未就绪。"""

    code = "upstream_unavailable"
    http_status = 503


class UpstreamTimeout(EvalKitError):
    code = "upstream_timeout"
    http_status = 504


class UpstreamError(EvalKitError):
    """opencode 返回错误（含会话报错）。"""

    code = "upstream_error"
    http_status = 502


class OutputParseError(EvalKitError):
    """模型输出无法解析成用例数组。"""

    code = "output_parse_error"
    http_status = 422


class JobCancelled(EvalKitError):
    code = "cancelled"
    http_status = 409
