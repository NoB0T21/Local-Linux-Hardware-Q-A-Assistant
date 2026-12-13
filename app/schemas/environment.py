"""Runtime environment detection schema (WSL2, container, VM, bare metal)."""

from typing import Literal

from pydantic import BaseModel, Field

EnvironmentKind = Literal["wsl2", "container", "vm", "bare_metal", "unknown"]


class EnvironmentInfo(BaseModel):
    """Detected execution environment and supporting signals."""

    environment: EnvironmentKind
    signals: list[str] = Field(default_factory=list)
    details: str | None = None
