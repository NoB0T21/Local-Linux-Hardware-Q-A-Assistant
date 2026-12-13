"""Memory summary schema parsed from `free -b` or `/proc/meminfo`."""

from pydantic import BaseModel


class MemorySummary(BaseModel):
    """System RAM and swap summary in bytes."""

    total_bytes: int | None = None
    used_bytes: int | None = None
    available_bytes: int | None = None
    swap_total_bytes: int | None = None
    swap_used_bytes: int | None = None
