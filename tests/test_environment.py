"""Tests for environment detection (WSL2, container, VM, bare metal, unknown)."""

from pathlib import Path

from app.execution.executor import run_tool
from app.schemas.common import Status
from app.schemas.environment import EnvironmentInfo
from app.tools.registry import REGISTRY, detect_environment


def test_detect_wsl2_via_proc_version(tmp_path: Path) -> None:
    proc_dir = tmp_path / "proc"
    proc_dir.mkdir(parents=True)
    (proc_dir / "version").write_text(
        "Linux version 5.15.153.1-microsoft-standard-WSL2 (root@build) #1 SMP",
        encoding="utf-8",
    )

    info = detect_environment(root=tmp_path)
    assert info.environment == "wsl2"
    assert any("microsoft" in s.lower() for s in info.signals)


def test_detect_wsl2_via_interop_file(tmp_path: Path) -> None:
    interop = tmp_path / "proc" / "sys" / "fs" / "binfmt_misc" / "WSLInterop"
    interop.parent.mkdir(parents=True)
    interop.write_text("enabled\n", encoding="utf-8")

    info = detect_environment(root=tmp_path)
    assert info.environment == "wsl2"
    assert any("WSLInterop" in s for s in info.signals)


def test_detect_container_via_dockerenv(tmp_path: Path) -> None:
    (tmp_path / ".dockerenv").write_text("", encoding="utf-8")

    info = detect_environment(root=tmp_path)
    assert info.environment == "container"
    assert "/.dockerenv exists" in info.signals


def test_detect_container_via_cgroup(tmp_path: Path) -> None:
    cgroup = tmp_path / "proc" / "1" / "cgroup"
    cgroup.parent.mkdir(parents=True)
    cgroup.write_text("0::/system.slice/containerd.service\n", encoding="utf-8")

    info = detect_environment(root=tmp_path)
    assert info.environment == "container"
    assert any("containerd" in s for s in info.signals)


def test_detect_vm_via_dmi_hint(tmp_path: Path) -> None:
    dmi = tmp_path / "sys" / "class" / "dmi" / "id"
    dmi.mkdir(parents=True)
    (dmi / "sys_vendor").write_text("QEMU\n", encoding="utf-8")

    info = detect_environment(root=tmp_path)
    assert info.environment == "vm"
    assert any("QEMU" in s for s in info.signals)


def test_detect_bare_metal(tmp_path: Path) -> None:
    proc_dir = tmp_path / "proc"
    proc_dir.mkdir(parents=True)
    (proc_dir / "version").write_text(
        "Linux version 6.8.0-45-generic (buildd@lcy02-amd64-044)",
        encoding="utf-8",
    )
    dmi = tmp_path / "sys" / "class" / "dmi" / "id"
    dmi.mkdir(parents=True)
    (dmi / "sys_vendor").write_text("LENOVO\n", encoding="utf-8")
    (dmi / "product_name").write_text("ThinkPad T14 Gen 3\n", encoding="utf-8")

    info = detect_environment(root=tmp_path)
    assert info.environment == "bare_metal"


def test_detect_unknown_when_no_linux_files_exist(tmp_path: Path) -> None:
    info = detect_environment(root=tmp_path)
    assert info.environment == "unknown"


def test_get_environment_info_tool_runs_via_executor() -> None:
    result = run_tool("get_environment_info", REGISTRY)
    assert result.status == Status.OK
    assert isinstance(result.data, EnvironmentInfo)
    assert result.data.environment in {"wsl2", "container", "vm", "bare_metal", "unknown"}
