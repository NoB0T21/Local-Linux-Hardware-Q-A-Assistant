"""Fixture-based tests for Phase 2 parsers, fallbacks, and replay mode."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.config import Settings
from app.execution.executor import run_tool
from app.parsers.free import parse_free
from app.parsers.lsblk import parse_lsblk
from app.parsers.lscpu import parse_lscpu
from app.parsers.lspci import parse_lspci
from app.parsers.nvidia_smi import parse_nvidia_smi
from app.parsers.proc_sys import parse_proc_meminfo, read_system_dmi
from app.schemas.common import ErrorKind, Status
from app.schemas.cpu import CPUInfo
from app.schemas.memory import MemorySummary
from app.schemas.storage import StorageInfo
from app.tools.registry import REGISTRY

FIXTURES = Path(__file__).resolve().parent / "fixtures"
WSL2_FIXTURES = FIXTURES / "wsl2"
LAPTOP_FIXTURES = FIXTURES / "laptop_ubuntu"


def test_parse_lscpu_from_wsl2_and_laptop_fixtures() -> None:
    wsl_cpu = parse_lscpu((WSL2_FIXTURES / "get_cpu_info.txt").read_text(encoding="utf-8"))
    assert wsl_cpu.total_logical_cpus is not None
    assert wsl_cpu.architecture is not None

    laptop_cpu = parse_lscpu((LAPTOP_FIXTURES / "get_cpu_info.txt").read_text(encoding="utf-8"))
    assert laptop_cpu.model_name == "12th Gen Intel(R) Core(TM) i7-12700H"
    assert laptop_cpu.sockets == 1
    assert laptop_cpu.cores_per_socket == 8
    assert laptop_cpu.threads_per_core == 2
    assert laptop_cpu.total_logical_cpus == 16
    assert laptop_cpu.max_mhz == 4700.0


@pytest.mark.parametrize("bad_input", ["", "   \n", "garbage without colons", "Foo: bar\nBaz: 1"])
def test_parse_lscpu_empty_and_malformed(bad_input: str) -> None:
    with pytest.raises(ValueError):
        parse_lscpu(bad_input)


def test_parse_free_from_laptop_fixture() -> None:
    mem = parse_free((LAPTOP_FIXTURES / "get_memory_summary.txt").read_text(encoding="utf-8"))
    assert mem.total_bytes == 16456495104
    assert mem.used_bytes == 5123456000
    assert mem.available_bytes == 10912345600
    assert mem.swap_total_bytes == 2147483648


@pytest.mark.parametrize(
    "bad_input",
    [
        "",
        "   ",
        "Mem: only_one_col",
        "Speicher: 1000 500 500",  # localized-looking output without Mem:
        "Mem: abc def ghi",
    ],
)
def test_parse_free_empty_and_malformed(bad_input: str) -> None:
    with pytest.raises(ValueError):
        parse_free(bad_input)


def test_parse_proc_meminfo_from_wsl2_and_laptop_fixtures() -> None:
    wsl_mem = parse_proc_meminfo((WSL2_FIXTURES / "proc_meminfo.txt").read_text(encoding="utf-8"))
    assert wsl_mem.total_bytes is not None and wsl_mem.total_bytes > 0

    laptop_mem = parse_proc_meminfo(
        (LAPTOP_FIXTURES / "proc_meminfo.txt").read_text(encoding="utf-8")
    )
    assert laptop_mem.total_bytes == 16070796 * 1024
    assert laptop_mem.available_bytes == 10656588 * 1024
    assert laptop_mem.swap_total_bytes == 2097152 * 1024


@pytest.mark.parametrize("bad_input", ["", "Buffers: 100 kB\n"])
def test_parse_proc_meminfo_empty_and_malformed(bad_input: str) -> None:
    with pytest.raises(ValueError):
        parse_proc_meminfo(bad_input)


def test_memory_summary_falls_back_to_proc_meminfo_when_free_missing() -> None:
    sample_meminfo = (LAPTOP_FIXTURES / "proc_meminfo.txt").read_text(encoding="utf-8")
    with (
        patch("app.execution.executor.discover_binary", return_value=None),
        patch("pathlib.Path.read_text", return_value=sample_meminfo),
    ):
        result = run_tool("get_memory_summary", REGISTRY)

    assert result.status == Status.OK
    assert result.source == "/proc/meminfo"
    assert isinstance(result.data, MemorySummary)
    assert result.data.total_bytes == 16070796 * 1024
    assert any("Fell back to /proc/meminfo" in n for n in result.notes)


def test_parse_lsblk_from_wsl2_and_laptop_fixtures() -> None:
    wsl_storage = parse_lsblk(
        (WSL2_FIXTURES / "get_block_devices.json").read_text(encoding="utf-8")
    )
    assert isinstance(wsl_storage, StorageInfo)

    laptop_storage = parse_lsblk(
        (LAPTOP_FIXTURES / "get_block_devices.json").read_text(encoding="utf-8")
    )
    assert len(laptop_storage.devices) == 2

    nvme = laptop_storage.devices[0]
    assert nvme.name == "nvme0n1"
    assert nvme.is_ssd is True
    assert nvme.transport == "nvme"
    assert nvme.children[1].mountpoints == ["/"]

    hdd = laptop_storage.devices[1]
    assert hdd.name == "sda"
    assert hdd.is_ssd is False
    assert hdd.rota is True


@pytest.mark.parametrize(
    "bad_input",
    ["", "{not json", '{"devices": []}', '{"blockdevices": [{}]}'],
)
def test_parse_lsblk_empty_and_malformed(bad_input: str) -> None:
    with pytest.raises(ValueError):
        parse_lsblk(bad_input)


def test_parse_lspci_and_nvidia_smi_from_laptop_fixtures() -> None:
    gpu_info, notes = parse_lspci(
        (LAPTOP_FIXTURES / "get_gpu_info.txt").read_text(encoding="utf-8")
    )
    assert len(gpu_info.devices) == 2
    assert gpu_info.devices[0].vendor == "Intel Corporation"
    assert gpu_info.devices[1].vendor == "NVIDIA Corporation"
    assert notes == []

    nv = parse_nvidia_smi((LAPTOP_FIXTURES / "nvidia_smi.txt").read_text(encoding="utf-8"))
    assert len(nv) == 1
    assert nv[0].vram_mib == 4096
    assert nv[0].driver_version == "550.90.07"


def test_parse_lspci_empty_and_malformed() -> None:
    empty_info, notes = parse_lspci("")
    assert empty_info.devices == []
    assert notes

    with pytest.raises(ValueError):
        parse_lspci('00:00.0 "Unclosed quote')

    with pytest.raises(ValueError):
        parse_lspci("only two")


def test_get_gpu_info_merges_nvidia_smi_via_executor() -> None:
    lspci_raw = (LAPTOP_FIXTURES / "get_gpu_info.txt").read_text(encoding="utf-8")
    nv_raw = (LAPTOP_FIXTURES / "nvidia_smi.txt").read_text(encoding="utf-8")

    def fake_which(name: str, path: str | None = None) -> str | None:
        if name == "lspci":
            return "/usr/bin/lspci"
        if name == "nvidia-smi":
            return "/usr/bin/nvidia-smi"
        return None

    def fake_run(argv: list[str], **kwargs) -> SimpleNamespace:
        if argv[0] == "/usr/bin/lspci":
            return SimpleNamespace(returncode=0, stdout=lspci_raw, stderr="")
        return SimpleNamespace(returncode=0, stdout=nv_raw, stderr="")

    with (
        patch("app.execution.capabilities.shutil.which", side_effect=fake_which),
        patch("app.execution.executor.subprocess.run", side_effect=fake_run),
    ):
        result = run_tool("get_gpu_info", REGISTRY)

    assert result.status == Status.OK
    assert len(result.data.devices) == 2
    nvidia_dev = result.data.devices[1]
    assert nvidia_dev.vram_mib == 4096
    assert nvidia_dev.driver_version == "550.90.07"


def test_read_system_dmi_filters_placeholders(tmp_path: Path) -> None:
    dmi = tmp_path / "dmi"
    dmi.mkdir()
    (dmi / "sys_vendor").write_text("LENOVO\n", encoding="utf-8")
    (dmi / "product_name").write_text("To be filled by O.E.M.\n", encoding="utf-8")
    (dmi / "bios_version").write_text("N3AET79W\n", encoding="utf-8")

    info, notes = read_system_dmi(dmi)
    assert info.sys_vendor == "LENOVO"
    assert info.product_name is None
    assert info.bios_version == "N3AET79W"
    assert notes == []


def test_read_system_dmi_missing_dir(tmp_path: Path) -> None:
    info, notes = read_system_dmi(tmp_path / "nonexistent")
    assert info.sys_vendor is None
    assert any("does not exist" in n for n in notes)


def test_replay_mode_reads_fixtures_without_spawning_subprocess() -> None:
    settings = Settings(hw_replay_dir=LAPTOP_FIXTURES)
    with patch("app.execution.executor.subprocess.run") as mock_run:
        cpu_res = run_tool("get_cpu_info", REGISTRY, settings=settings)
        mem_res = run_tool("get_memory_summary", REGISTRY, settings=settings)
        blk_res = run_tool("get_block_devices", REGISTRY, settings=settings)

    mock_run.assert_not_called()
    assert cpu_res.source == "replay"
    assert isinstance(cpu_res.data, CPUInfo)
    assert mem_res.source == "replay"
    assert isinstance(mem_res.data, MemorySummary)
    assert blk_res.source == "replay"
    assert isinstance(blk_res.data, StorageInfo)


def test_parse_nvidia_smi_malformed() -> None:
    with pytest.raises(ValueError):
        parse_nvidia_smi("only_one_column")


def test_run_tool_invalid_replay_fixture_returns_parse_error(tmp_path: Path) -> None:
    (tmp_path / "get_cpu_info.txt").write_text("not valid lscpu", encoding="utf-8")
    settings = Settings(hw_replay_dir=tmp_path)
    result = run_tool("get_cpu_info", REGISTRY, settings=settings)
    assert result.status == Status.ERROR
    assert result.source == "replay"
    assert result.error is not None
    assert result.error.kind == ErrorKind.PARSE_ERROR
