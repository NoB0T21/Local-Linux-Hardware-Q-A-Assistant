"""Parser for `dmidecode -t memory` output (under LC_ALL=C)."""

import re

from app.schemas.dmi import DMIMemoryDevice, DMIMemoryInfo

_PLACEHOLDERS = {
    "",
    "no module installed",
    "unknown",
    "not specified",
    "none",
    "n/a",
}

_SIZE_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*(B|KB|KiB|MB|MiB|GB|GiB|TB|TiB)$", re.IGNORECASE)
_SPEED_RE = re.compile(r"^(\d+)\s*(?:MT/s|MHz)?$", re.IGNORECASE)

_UNIT_MULTIPLIERS = {
    "b": 1,
    "kb": 1024,
    "kib": 1024,
    "mb": 1024**2,
    "mib": 1024**2,
    "gb": 1024**3,
    "gib": 1024**3,
    "tb": 1024**4,
    "tib": 1024**4,
}


def _clean_str(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    if stripped.lower() in _PLACEHOLDERS:
        return None
    return stripped


def _parse_size_bytes(value: str | None) -> int | None:
    cleaned = _clean_str(value)
    if cleaned is None:
        return None
    match = _SIZE_RE.match(cleaned)
    if not match:
        return None
    num = float(match.group(1))
    unit = match.group(2).lower()
    return int(num * _UNIT_MULTIPLIERS[unit])


def _parse_speed_mts(value: str | None) -> int | None:
    cleaned = _clean_str(value)
    if cleaned is None:
        return None
    match = _SPEED_RE.match(cleaned)
    if not match:
        return None
    return int(match.group(1))


def _parse_kv_lines(lines: list[str]) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in lines:
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        k = key.strip()
        if k:
            fields[k] = val.strip()
    return fields


def parse_dmidecode_memory(raw_output: str) -> tuple[DMIMemoryInfo, list[str]]:
    """Parse `dmidecode -t memory` sections into DMIMemoryInfo and notes."""
    if not raw_output or not raw_output.strip():
        raise ValueError("Empty dmidecode output")

    sections = re.split(r"\r?\n\s*\r?\n", raw_output.strip())
    notes: list[str] = []

    array_capacities: list[int | None] = []
    array_slot_counts: list[int] = []
    devices: list[DMIMemoryDevice] = []
    found_memory_section = False

    for section in sections:
        lines = [line for line in section.splitlines() if line.strip()]
        if not lines:
            continue

        header_lines = [line.strip() for line in lines if ":" not in line]
        header_text = " ".join(header_lines)

        if "Physical Memory Array" in header_text:
            found_memory_section = True
            fields = _parse_kv_lines(lines)
            cap = _parse_size_bytes(fields.get("Maximum Capacity"))
            array_capacities.append(cap)
            num_dev_str = _clean_str(fields.get("Number Of Devices"))
            if num_dev_str and num_dev_str.isdigit():
                array_slot_counts.append(int(num_dev_str))
            continue

        if "Memory Device" in header_text and "Memory Device Mapped Address" not in header_text:
            found_memory_section = True
            fields = _parse_kv_lines(lines)
            size_bytes = _parse_size_bytes(fields.get("Size"))
            populated = size_bytes is not None and size_bytes > 0

            locator = _clean_str(fields.get("Locator")) or _clean_str(fields.get("Bank Locator"))
            configured_speed = _parse_speed_mts(
                fields.get("Configured Memory Speed") or fields.get("Configured Clock Speed")
            )

            devices.append(
                DMIMemoryDevice(
                    locator=locator,
                    size_bytes=size_bytes,
                    type=_clean_str(fields.get("Type")),
                    speed_mts=_parse_speed_mts(fields.get("Speed")),
                    configured_speed_mts=configured_speed,
                    manufacturer=_clean_str(fields.get("Manufacturer")),
                    part_number=_clean_str(fields.get("Part Number")),
                    populated=populated,
                )
            )

    if not found_memory_section:
        raise ValueError("No Physical Memory Array or Memory Device sections found")

    max_capacity_bytes: int | None = None
    if array_capacities:
        if all(c is not None for c in array_capacities):
            max_capacity_bytes = sum(c for c in array_capacities if c is not None)
        else:
            notes.append(
                "Maximum capacity for one or more memory arrays is Unknown/Not Specified."
            )

    slots_total = sum(array_slot_counts) if array_slot_counts else len(devices)
    slots_populated = sum(1 for d in devices if d.populated)
    slots_empty = max(0, slots_total - slots_populated)

    return (
        DMIMemoryInfo(
            max_capacity_bytes=max_capacity_bytes,
            slots_total=slots_total,
            slots_populated=slots_populated,
            slots_empty=slots_empty,
            devices=devices,
        ),
        notes,
    )
