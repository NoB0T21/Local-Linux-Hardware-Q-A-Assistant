"""Storage device schemas parsed from `lsblk -J -b`."""

from __future__ import annotations

from pydantic import BaseModel, Field


class BlockDevice(BaseModel):
    """Single block device or partition reported by lsblk."""

    name: str
    size_bytes: int | None = None
    type: str | None = None
    model: str | None = None
    rota: bool | None = None
    is_ssd: bool | None = None
    transport: str | None = None
    mountpoints: list[str] = Field(default_factory=list)
    children: list[BlockDevice] = Field(default_factory=list)


class StorageInfo(BaseModel):
    """List of block devices on the machine."""

    devices: list[BlockDevice] = Field(default_factory=list)
