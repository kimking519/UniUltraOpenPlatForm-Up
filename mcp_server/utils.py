"""MCP 服务通用工具函数：路径引导、stdout 保护、脱敏与 JSON 安全序列化。"""

from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
import os
import re
import sys
from typing import Any, Callable, TypeVar

from mcp.types import ToolAnnotations

T = TypeVar("T")

# 统一的只读工具注解（声明无副作用、幂等、非破坏性）
READ_ONLY_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

# 受控工单治理写入工具注解（非破坏性，强制审计留痕）
GOVERNANCE_WRITE_ANNOTATIONS = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=False,
)

# 敏感字段黑名单（小写匹配）
SENSITIVE_KEYS = frozenset({
    "password",
    "passwd",
    "pwd",
    "smtp_password",
    "imap_password",
    "secret",
    "api_key",
    "access_token",
    "refresh_token",
    "token",
})

# 分页条数上限
MAX_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 20


def ensure_project_root() -> str:
    """将项目根目录加入 sys.path，确保从任意工作目录启动均可导入 Sills。"""
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if project_root not in sys.path:
        sys.path.insert(0, project_root)
    return project_root


@contextmanager
def redirect_stdout_to_stderr():
    """将 Sills 内部的 print 输出重定向到 stderr，避免破坏 MCP stdio JSON-RPC 通道。"""
    original_stdout = sys.stdout
    sys.stdout = sys.stderr
    try:
        yield
    finally:
        sys.stdout = original_stdout


def call_sills(func: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """在保护 stdout 的前提下调用 Sills 数据层函数。"""
    with redirect_stdout_to_stderr():
        return func(*args, **kwargs)


def clamp_page(page: int) -> int:
    """规范化页码（最小为 1）。"""
    try:
        value = int(page)
    except (TypeError, ValueError):
        return 1
    return max(1, value)


def clamp_page_size(page_size: int, default: int = DEFAULT_PAGE_SIZE, maximum: int = MAX_PAGE_SIZE) -> int:
    """规范化每页条数，限制在 [1, maximum] 范围内。"""
    try:
        value = int(page_size)
    except (TypeError, ValueError):
        return default
    return max(1, min(maximum, value))


def to_json_safe(value: Any, strip_sensitive: bool = True) -> Any:
    """递归转换为可 JSON 序列化的基础类型，并可选剔除敏感字段。"""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, dict):
        result = {}
        for k, v in value.items():
            key_str = str(k)
            if strip_sensitive and key_str.lower() in SENSITIVE_KEYS:
                continue
            result[key_str] = to_json_safe(v, strip_sensitive=strip_sensitive)
        return result
    if isinstance(value, (list, tuple, set)):
        return [to_json_safe(item, strip_sensitive=strip_sensitive) for item in value]
    return str(value)


def make_paged_response(items: Any, total: int, page: int, page_size: int) -> dict[str, Any]:
    """构造统一的分页查询响应结构。"""
    safe_items = to_json_safe(items)
    total_int = int(total or 0)
    total_pages = (total_int + page_size - 1) // page_size if page_size > 0 else 0
    return {
        "items": safe_items,
        "total": total_int,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
    }


def strip_html_tags(html_text: str) -> str:
    """将 HTML 粗略转为可读纯文本，用于邮件正文兜底摘要。"""
    if not html_text:
        return ""
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", html_text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def truncate_text(text: str, max_length: int) -> str:
    """按最大长度截断文本，超出时附加省略标记。"""
    if not text or len(text) <= max_length:
        return text or ""
    return text[:max_length] + "...(已截断)"
