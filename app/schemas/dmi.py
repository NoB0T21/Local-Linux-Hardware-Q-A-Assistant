"""DMI schemas (unprivileged /sys/class/dmi/id/* and privileged dmidecode)."""

from pydantic import BaseModel, Field


class SystemDMIInfo(BaseModel):
    """Unprivileged system/board/BIOS identity from /sys/class/dmi/id/*."""

    sys_vendor: str | None = None
    product_name: str | None = None
    product_version: str | None = None
    board_vendor: str | None = None
    board_name: str | None = None
    bios_vendor: str | None = None
    bios_version: str | None = None
    chassis_type: str | None = None


class DMIMemoryDevice(BaseModel):
    """Single memory slot / DIMM parsed from `dmidecode -t memory`."""

    locator: str | None = None
    size_bytes: int | None = None
    type: str | None = None
    speed_mts: int | None = None
    configured_speed_mts: int | None = None
    manufacturer: str | None = None
    part_number: str | None = None
    populated: bool


class DMIMemoryInfo(BaseModel):
    """Physical memory array and slot summary from `dmidecode -t memory`."""

    max_capacity_bytes: int | None = None
    slots_total: int | None = None
    slots_populated: int = 0
    slots_empty: int = 0
    devices: list[DMIMemoryDevice] = Field(default_factory=list)
