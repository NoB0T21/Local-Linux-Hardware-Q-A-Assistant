"""Tool specification dataclass used by the registry and executor."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel


@dataclass(frozen=True)
class ToolSpec:
    """Immutable specification of an allow-listed hardware inspection tool."""

    tool_id: str
    description: str
    source: str
    argv: tuple[str, ...] = ()
    requires_privilege: bool = False
    parser: Callable[[str], Any] | None = None
    python_runner: Callable[[], Any] | None = None
    fallback_runner: Callable[[], Any] | None = None
    fallback_source: str | None = None
    secondary_argv: tuple[str, ...] = ()
    secondary_merger: Callable[[Any, str, list[str]], Any] | None = None
    param_model: type[BaseModel] | None = None
    post_filter: Callable[[Any, BaseModel, list[str]], Any] | None = None

    @property
    def binary_name(self) -> str | None:
        """Return the executable name required for this tool, if any."""
        if not self.argv:
            return None
        return self.argv[0]
