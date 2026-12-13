"""Parsers and readers for `/proc/meminfo` and `/sys/class/dmi/id/*`."""

from pathlib import Path

from app.schemas.dmi import SystemDMIInfo
from app.schemas.memory import MemorySummary

_DMI_PLACEHOLDERS = {
    "",
    "default string",
    "to be filled by o.e.m.",
    "none",
    "not specified",
    "unknown",
    "system manufacturer",
    "system product name",
    "system version",
}

_DMI_FIELDS = (
    "sys_vendor",
    "product_name",
    "product_version",
    "board_vendor",
    "board_name",
    "bios_vendor",
    "bios_version",
    "chassis_type",
)


def parse_proc_meminfo(raw_output: str) -> MemorySummary:
    """Parse `/proc/meminfo` text into MemorySummary (values in bytes)."""
    if not raw_output or not raw_output.strip():
        raise ValueError("Empty /proc/meminfo output")

    values_kb: dict[str, int] = {}
    for line in raw_output.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        tokens = rest.strip().split()
        if not tokens:
            continue
        try:
            values_kb[key.strip()] = int(tokens[0])
        except ValueError:
            continue

    if "MemTotal" not in values_kb:
        raise ValueError("Missing 'MemTotal' in /proc/meminfo")

    total = values_kb["MemTotal"] * 1024
    available = values_kb["MemAvailable"] * 1024 if "MemAvailable" in values_kb else None
    used = (total - available) if available is not None else None
    swap_total = values_kb["SwapTotal"] * 1024 if "SwapTotal" in values_kb else None
    swap_free = values_kb["SwapFree"] * 1024 if "SwapFree" in values_kb else None
    swap_used = (
        (swap_total - swap_free)
        if swap_total is not None and swap_free is not None
        else None
    )

    return MemorySummary(
        total_bytes=total,
        used_bytes=used,
        available_bytes=available,
        swap_total_bytes=swap_total,
        swap_used_bytes=swap_used,
    )


def read_proc_meminfo(path: Path = Path("/proc/meminfo")) -> MemorySummary:
    """Read and parse `/proc/meminfo`."""
    return parse_proc_meminfo(path.read_text(encoding="utf-8", errors="replace"))


def read_system_dmi(dmi_dir: Path = Path("/sys/class/dmi/id")) -> tuple[SystemDMIInfo, list[str]]:
    """Read unprivileged DMI identity files from `/sys/class/dmi/id/*`."""
    data: dict[str, str | None] = {}
    notes: list[str] = []

    if not dmi_dir.exists():
        return SystemDMIInfo(), [
            f"{dmi_dir} does not exist (common in WSL2/containers without SMBIOS)."
        ]

    for field in _DMI_FIELDS:
        file_path = dmi_dir / field
        try:
            raw = file_path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            data[field] = None
            continue

        if raw.lower() in _DMI_PLACEHOLDERS:
            data[field] = None
        else:
            data[field] = raw

    if all(v is None for v in data.values()):
        notes.append("No populated DMI fields found in /sys/class/dmi/id.")

    return SystemDMIInfo(**data), notes
