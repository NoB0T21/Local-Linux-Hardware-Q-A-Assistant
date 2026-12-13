"""DMI schemas (unprivileged /sys/class/dmi/id/* and Phase 3 dmidecode)."""

from pydantic import BaseModel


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
