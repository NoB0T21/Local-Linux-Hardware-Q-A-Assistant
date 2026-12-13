"""Allow-listed tool registry, capability filtering, and LLM tool definitions."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, StrictBool

from app.execution.capabilities import ToolCapability, discover_capabilities
from app.parsers.dmidecode import parse_dmidecode_memory
from app.parsers.free import parse_free
from app.parsers.lsblk import parse_lsblk
from app.parsers.lscpu import parse_lscpu
from app.parsers.lspci import parse_lspci
from app.parsers.nvidia_smi import parse_nvidia_smi
from app.parsers.proc_sys import read_proc_meminfo, read_system_dmi
from app.schemas.dmi import DMIMemoryInfo
from app.schemas.environment import EnvironmentInfo
from app.schemas.gpu import GPUInfo
from app.tools.definitions import ToolSpec

_CONTAINER_CGROUP_HINTS = ("docker", "kubepods", "containerd", "lxc", "podman", "libpod")
_VM_DMI_HINTS = (
    "qemu",
    "kvm",
    "vmware",
    "virtualbox",
    "vbox",
    "hyper-v",
    "virtual machine",
    "xen",
    "bochs",
    "bhyve",
    "parallels",
)


def _read_text_safe(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def detect_environment(root: Path = Path("/")) -> EnvironmentInfo:
    """Detect whether the app is running in WSL2, a container, a VM, or bare metal."""
    signals: list[str] = []

    proc_version = _read_text_safe(root / "proc" / "version")
    wsl_interop = (root / "proc" / "sys" / "fs" / "binfmt_misc" / "WSLInterop").exists()

    if proc_version and "microsoft" in proc_version.lower():
        signals.append("/proc/version contains 'microsoft'")
    if wsl_interop:
        signals.append("/proc/sys/fs/binfmt_misc/WSLInterop exists")

    if signals:
        return EnvironmentInfo(
            environment="wsl2",
            signals=signals,
            details="Running inside Windows Subsystem for Linux (WSL2).",
        )

    dockerenv = (root / ".dockerenv").exists()
    cgroup_text = _read_text_safe(root / "proc" / "1" / "cgroup")

    if dockerenv:
        signals.append("/.dockerenv exists")
    if cgroup_text:
        lowered = cgroup_text.lower()
        matched_hints = [hint for hint in _CONTAINER_CGROUP_HINTS if hint in lowered]
        if matched_hints:
            signals.append(f"/proc/1/cgroup contains {', '.join(matched_hints)}")

    if signals:
        return EnvironmentInfo(
            environment="container",
            signals=signals,
            details="Running inside a Linux container.",
        )

    dmi_dir = root / "sys" / "class" / "dmi" / "id"
    dmi_values: dict[str, str] = {}
    for field_name in ("sys_vendor", "product_name", "board_vendor"):
        val = _read_text_safe(dmi_dir / field_name)
        if val:
            dmi_values[field_name] = val

    for field_name, val in dmi_values.items():
        lowered = val.lower()
        for hint in _VM_DMI_HINTS:
            if hint in lowered:
                signals.append(f"/sys/class/dmi/id/{field_name}={val!r} matches {hint!r}")
                break

    if signals:
        return EnvironmentInfo(
            environment="vm",
            signals=signals,
            details="Running inside a virtual machine.",
        )

    if proc_version is not None or dmi_values:
        if proc_version is not None:
            signals.append("/proc/version present without virtualization hints")
        if dmi_values:
            signals.append("/sys/class/dmi/id present without VM hints")
        return EnvironmentInfo(
            environment="bare_metal",
            signals=signals,
            details="No WSL, container, or VM signals detected.",
        )

    return EnvironmentInfo(
        environment="unknown",
        signals=["No Linux /proc or /sys DMI signals accessible"],
        details="Unable to determine virtualization environment.",
    )


class DMIMemoryParams(BaseModel):
    """Strict parameter model for get_dmi_memory."""

    model_config = ConfigDict(extra="forbid")

    include_empty_slots: StrictBool = True


def _filter_dmi_memory(
    info: DMIMemoryInfo,
    params: BaseModel,
    notes: list[str],
) -> DMIMemoryInfo:
    if isinstance(params, DMIMemoryParams) and not params.include_empty_slots:
        filtered = [dev for dev in info.devices if dev.populated]
        notes.append("Empty memory slots omitted from devices list (include_empty_slots=false).")
        return info.model_copy(update={"devices": filtered})
    return info


def _merge_nvidia_smi(gpu_info: GPUInfo, raw_nvidia: str, notes: list[str]) -> GPUInfo:
    """Enrich lspci GPUInfo with VRAM and driver version from nvidia-smi."""
    nv_devices = parse_nvidia_smi(raw_nvidia)
    if not nv_devices:
        return gpu_info

    merged = list(gpu_info.devices)
    nv_idx = 0
    for dev in merged:
        if dev.vendor and "nvidia" in dev.vendor.lower() and nv_idx < len(nv_devices):
            nv = nv_devices[nv_idx]
            dev.vram_mib = nv.vram_mib
            dev.driver_version = nv.driver_version
            dev.driver = nv.driver
            nv_idx += 1

    while nv_idx < len(nv_devices):
        merged.append(nv_devices[nv_idx])
        nv_idx += 1

    notes.append("Enriched GPU data with nvidia-smi.")
    return GPUInfo(devices=merged)


REGISTRY: dict[str, ToolSpec] = {
    "get_cpu_info": ToolSpec(
        tool_id="get_cpu_info",
        description=(
            "Get CPU model, architecture, socket/core/thread counts, "
            "frequencies, and cache sizes from lscpu."
        ),
        source="lscpu",
        argv=("lscpu",),
        requires_privilege=False,
        parser=parse_lscpu,
    ),
    "get_memory_summary": ToolSpec(
        tool_id="get_memory_summary",
        description="Get total, used, available RAM and swap total in bytes.",
        source="free",
        argv=("free", "-b"),
        requires_privilege=False,
        parser=parse_free,
        fallback_runner=read_proc_meminfo,
        fallback_source="/proc/meminfo",
    ),
    "get_block_devices": ToolSpec(
        tool_id="get_block_devices",
        description=(
            "Get block storage devices, sizes in bytes, types, models, "
            "SSD/rotational flags, transports, and mountpoints."
        ),
        source="lsblk",
        argv=(
            "lsblk",
            "-J",
            "-b",
            "-o",
            "NAME,SIZE,TYPE,MOUNTPOINT,MODEL,ROTA,TRAN",
        ),
        requires_privilege=False,
        parser=parse_lsblk,
    ),
    "get_gpu_info": ToolSpec(
        tool_id="get_gpu_info",
        description="Get GPU / display controller details from lspci and optional nvidia-smi.",
        source="lspci",
        argv=("lspci", "-mm"),
        requires_privilege=False,
        parser=parse_lspci,
        secondary_argv=(
            "nvidia-smi",
            "--query-gpu=name,memory.total,driver_version",
            "--format=csv,noheader,nounits",
        ),
        secondary_merger=_merge_nvidia_smi,
    ),
    "get_dmi_memory": ToolSpec(
        tool_id="get_dmi_memory",
        description=(
            "Get RAM slot count, populated/empty DIMM slots, speeds, and motherboard "
            "maximum memory capacity via scoped sudo dmidecode."
        ),
        source="dmidecode",
        argv=("sudo", "-n", "/usr/sbin/dmidecode", "-t", "memory"),
        requires_privilege=True,
        parser=parse_dmidecode_memory,
        param_model=DMIMemoryParams,
        post_filter=_filter_dmi_memory,
    ),
    "get_system_dmi_info": ToolSpec(
        tool_id="get_system_dmi_info",
        description=(
            "Get unprivileged system, motherboard, and BIOS identity from /sys/class/dmi/id."
        ),
        source="/sys/class/dmi/id",
        argv=(),
        requires_privilege=False,
        python_runner=read_system_dmi,
    ),
    "get_environment_info": ToolSpec(
        tool_id="get_environment_info",
        description=(
            "Detect whether the assistant is running on bare_metal, wsl2, "
            "container, vm, or unknown."
        ),
        source="/proc & /sys/class/dmi/id",
        argv=(),
        requires_privilege=False,
        python_runner=detect_environment,
    ),
}


def get_available_registry(
    registry: Mapping[str, ToolSpec] = REGISTRY,
    capabilities: Mapping[str, ToolCapability] | None = None,
) -> dict[str, ToolSpec]:
    """Filter the tool registry to only tools available on the current host."""
    caps = capabilities if capabilities is not None else discover_capabilities(registry.values())
    return {
        tool_id: spec
        for tool_id, spec in registry.items()
        if caps.get(tool_id) and caps[tool_id].available
    }


def get_llm_tool_definitions(
    registry: Mapping[str, ToolSpec],
) -> list[dict[str, Any]]:
    """Build Ollama-compatible tool definitions for the given registry subset."""
    definitions: list[dict[str, Any]] = []
    for spec in registry.values():
        properties: dict[str, Any] = {}
        required: list[str] = []
        if spec.param_model is not None:
            schema = spec.param_model.model_json_schema()
            properties = schema.get("properties", {})
            required = schema.get("required", [])

        definitions.append(
            {
                "type": "function",
                "function": {
                    "name": spec.tool_id,
                    "description": spec.description,
                    "parameters": {
                        "type": "object",
                        "properties": properties,
                        "required": required,
                        "additionalProperties": False,
                    },
                },
            }
        )
    return definitions
