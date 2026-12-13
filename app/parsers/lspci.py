"""Parser for `lspci -mm` output (under LC_ALL=C)."""

import shlex

from app.schemas.gpu import GPUDevice, GPUInfo

_GPU_CLASSES = (
    "vga compatible controller",
    "3d controller",
    "display controller",
)


def parse_lspci(raw_output: str) -> tuple[GPUInfo, list[str]]:
    """Parse `lspci -mm` machine-readable output into GPUInfo and notes.

    Empty output returns an empty device list with a note (common on WSL2/headless).
    Malformed non-empty lines raise ValueError.
    """
    if not raw_output or not raw_output.strip():
        return GPUInfo(devices=[]), ["No PCI devices reported by lspci."]

    devices: list[GPUDevice] = []
    parsed_any_line = False

    for line in raw_output.splitlines():
        stripped = line.strip()
        if not stripped:
            continue

        try:
            tokens = shlex.split(stripped)
        except ValueError as exc:
            raise ValueError(f"Malformed lspci -mm line: {exc}") from exc

        # lspci -mm has at least: slot, class, vendor, device
        if len(tokens) < 4:
            raise ValueError(f"Unexpected lspci -mm field count ({len(tokens)}): {stripped!r}")

        parsed_any_line = True
        pci_address, dev_class, vendor, model = tokens[0], tokens[1], tokens[2], tokens[3]

        if any(cls in dev_class.lower() for cls in _GPU_CLASSES):
            devices.append(
                GPUDevice(
                    pci_address=pci_address or None,
                    device_class=dev_class or None,
                    vendor=vendor or None,
                    model=model or None,
                )
            )

    if not parsed_any_line:
        raise ValueError("No valid lines in lspci output")

    notes: list[str] = []
    if not devices:
        notes.append("No VGA/3D/Display controllers found in lspci output.")

    return GPUInfo(devices=devices), notes
