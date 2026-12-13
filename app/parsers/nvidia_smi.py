"""Parser for `nvidia-smi` CSV query output."""

from app.schemas.gpu import GPUDevice


def parse_nvidia_smi(raw_output: str) -> list[GPUDevice]:
    """Parse CSV output from nvidia-smi into GPUDevice entries."""
    if not raw_output or not raw_output.strip():
        return []

    devices: list[GPUDevice] = []
    for line in raw_output.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = [p.strip() for p in stripped.split(",")]
        if len(parts) < 3:
            raise ValueError(f"Malformed nvidia-smi CSV line: {stripped!r}")

        name, mem_str, driver_version = parts[0], parts[1], parts[2]
        vram_mib: int | None = None
        if mem_str and mem_str.isdigit():
            vram_mib = int(mem_str)

        devices.append(
            GPUDevice(
                vendor="NVIDIA",
                model=name or None,
                vram_mib=vram_mib,
                driver_version=driver_version or None,
                driver="nvidia",
            )
        )

    return devices
