"""Common result and error schemas shared across all tools."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class Status(StrEnum):
    """Execution status of a tool invocation."""

    OK = "ok"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"
    ERROR = "error"


class ErrorKind(StrEnum):
    """Structured error categories returned by the safe executor."""

    NOT_INSTALLED = "not_installed"
    PERMISSION_DENIED = "permission_denied"
    TIMEOUT = "timeout"
    NONZERO_EXIT = "nonzero_exit"
    PARSE_ERROR = "parse_error"
    UNKNOWN_TOOL = "unknown_tool"


class ToolError(BaseModel):
    """Structured error payload for failed or unavailable tools."""

    kind: ErrorKind
    message: str
    hint: str | None = None


class ToolResult(BaseModel):
    """Standard envelope returned by every tool execution."""

    tool_id: str
    status: Status
    source: str
    data: Any = None
    error: ToolError | None = None
    notes: list[str] = Field(default_factory=list)
    raw: str | None = None
