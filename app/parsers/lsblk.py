"""Parser for `lsblk -J -b -o NAME,SIZE,TYPE,MOUNTPOINT,MODEL,ROTA,TRAN`."""

import json
from typing import Any

from app.schemas.storage import BlockDevice, StorageInfo


def _parse_size(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _parse_rota(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return bool(value)
    if isinstance(value, str):
        cleaned = value.strip().lower()
        if cleaned in {"1", "true"}:
            return True
        if cleaned in {"0", "false"}:
            return False
    return None


def _parse_mountpoints(item: dict[str, Any]) -> list[str]:
    if "mountpoints" in item and isinstance(item["mountpoints"], list):
        return [str(mp) for mp in item["mountpoints"] if mp]
    mp = item.get("mountpoint")
    if isinstance(mp, str) and mp:
        return [mp]
    return []


def _parse_device(item: dict[str, Any]) -> BlockDevice:
    name = item.get("name")
    if not isinstance(name, str) or not name:
        raise ValueError("Block device entry missing 'name'")

    rota = _parse_rota(item.get("rota"))
    is_ssd = (not rota) if rota is not None else None

    raw_model = item.get("model")
    model = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else None

    raw_tran = item.get("tran")
    tran = raw_tran.strip() if isinstance(raw_tran, str) and raw_tran.strip() else None

    raw_type = item.get("type")
    dev_type = raw_type.strip() if isinstance(raw_type, str) and raw_type.strip() else None

    children_raw = item.get("children") or []
    if not isinstance(children_raw, list):
        raise ValueError(f"Invalid children list for device {name!r}")
    children = [_parse_device(child) for child in children_raw]

    return BlockDevice(
        name=name,
        size_bytes=_parse_size(item.get("size")),
        type=dev_type,
        model=model,
        rota=rota,
        is_ssd=is_ssd,
        transport=tran,
        mountpoints=_parse_mountpoints(item),
        children=children,
    )


def parse_lsblk(raw_output: str) -> StorageInfo:
    """Parse `lsblk -J -b` JSON output into StorageInfo."""
    if not raw_output or not raw_output.strip():
        raise ValueError("Empty lsblk output")

    try:
        payload = json.loads(raw_output)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON from lsblk: {exc}") from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("blockdevices"), list):
        raise ValueError("lsblk JSON missing 'blockdevices' list")

    devices = [_parse_device(item) for item in payload["blockdevices"]]
    return StorageInfo(devices=devices)
