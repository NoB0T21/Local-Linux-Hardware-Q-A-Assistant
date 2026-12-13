"""Parser for `lscpu` command output (under LC_ALL=C)."""

from app.schemas.cpu import CPUInfo


def _parse_int(value: str | None) -> int | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        return int(cleaned)
    except ValueError:
        return None


def _parse_float(value: str | None) -> float | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def parse_lscpu(raw_output: str) -> CPUInfo:
    """Parse `lscpu` Key: value output into a validated CPUInfo model."""
    if not raw_output or not raw_output.strip():
        raise ValueError("Empty lscpu output")

    fields: dict[str, str] = {}
    for line in raw_output.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        k = key.strip()
        v = value.strip()
        if k:
            fields[k] = v

    if not fields:
        raise ValueError("No key-value pairs found in lscpu output")

    # Ensure at least one core CPU field is present so garbage text fails parsing.
    known_keys = {"Architecture", "Model name", "CPU(s)", "Vendor ID"}
    if not any(k in fields for k in known_keys):
        raise ValueError("Unrecognized lscpu output format")

    return CPUInfo(
        model_name=fields.get("Model name") or None,
        architecture=fields.get("Architecture") or None,
        sockets=_parse_int(fields.get("Socket(s)")),
        cores_per_socket=_parse_int(fields.get("Core(s) per socket")),
        threads_per_core=_parse_int(fields.get("Thread(s) per core")),
        total_logical_cpus=_parse_int(fields.get("CPU(s)")),
        max_mhz=_parse_float(fields.get("CPU max MHz")),
        min_mhz=_parse_float(fields.get("CPU min MHz")),
        l1d_cache=fields.get("L1d cache") or None,
        l1i_cache=fields.get("L1i cache") or None,
        l2_cache=fields.get("L2 cache") or None,
        l3_cache=fields.get("L3 cache") or None,
    )
