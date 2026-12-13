"""Parser for `free -b` command output (under LC_ALL=C)."""

from app.schemas.memory import MemorySummary


def _parse_int(token: str | None) -> int | None:
    if token is None:
        return None
    try:
        return int(token)
    except ValueError:
        return None


def parse_free(raw_output: str) -> MemorySummary:
    """Parse `free -b` output into MemorySummary (values in bytes)."""
    if not raw_output or not raw_output.strip():
        raise ValueError("Empty free output")

    mem_parts: list[str] | None = None
    swap_parts: list[str] | None = None

    for line in raw_output.splitlines():
        stripped = line.strip()
        if stripped.startswith("Mem:"):
            mem_parts = stripped.split()
        elif stripped.startswith("Swap:"):
            swap_parts = stripped.split()

    if mem_parts is None or len(mem_parts) < 4:
        raise ValueError("Missing or malformed 'Mem:' row in free output")

    total = _parse_int(mem_parts[1])
    used = _parse_int(mem_parts[2])
    if total is None or used is None:
        raise ValueError("Non-integer memory values in free output")

    # Modern procps-ng `free` has 7 tokens: Mem: total used free shared buff/cache available
    available = _parse_int(mem_parts[6]) if len(mem_parts) >= 7 else None

    swap_total: int | None = None
    swap_used: int | None = None
    if swap_parts is not None and len(swap_parts) >= 3:
        swap_total = _parse_int(swap_parts[1])
        swap_used = _parse_int(swap_parts[2])

    return MemorySummary(
        total_bytes=total,
        used_bytes=used,
        available_bytes=available,
        swap_total_bytes=swap_total,
        swap_used_bytes=swap_used,
    )
