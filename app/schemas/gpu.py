"""GPU schemas parsed from `lspci -mm` and optional `nvidia-smi`."""

from pydantic import BaseModel, Field


class GPUDevice(BaseModel):
    """Single graphics/display controller."""

    pci_address: str | None = None
    device_class: str | None = None
    vendor: str | None = None
    model: str | None = None
    driver: str | None = None
    vram_mib: int | None = None
    driver_version: str | None = None


class GPUInfo(BaseModel):
    """List of detected GPU / display devices."""

    devices: list[GPUDevice] = Field(default_factory=list)
