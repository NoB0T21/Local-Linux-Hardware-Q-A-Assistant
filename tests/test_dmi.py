"""Tests for Phase 3 DMI memory parsing, parameter strictness, and sudoers handling."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.config import Settings
from app.execution.capabilities import discover_capabilities
from app.execution.executor import run_tool
from app.parsers.dmidecode import parse_dmidecode_memory
from app.schemas.common import ErrorKind, Status
from app.schemas.dmi import DMIMemoryInfo
from app.tools.registry import REGISTRY

LAPTOP_DMI = Path(__file__).resolve().parent / "fixtures" / "laptop_ubuntu" / "get_dmi_memory.txt"

MULTI_ARRAY_DMI = """\
Handle 0x0010, DMI type 16, 23 bytes
Physical Memory Array
\tMaximum Capacity: 32 GB
\tNumber Of Devices: 2

Handle 0x0011, DMI type 17, 92 bytes
Memory Device
\tSize: 16384 MB
\tLocator: DIMM_A1
\tType: DDR4
\tSpeed: 2667 MT/s
\tManufacturer: Crucial
\tPart Number: CT16G4SFD8266

Handle 0x0020, DMI type 16, 23 bytes
Physical Memory Array
\tMaximum Capacity: 32 GB
\tNumber Of Devices: 2

Handle 0x0021, DMI type 17, 92 bytes
Memory Device
\tSize: No Module Installed
\tLocator: DIMM_B1
\tType: Unknown
\tSpeed: Unknown
\tManufacturer: Not Specified
\tPart Number: Not Specified
"""


def test_parse_dmidecode_laptop_with_one_populated_and_one_empty_slot() -> None:
    info, notes = parse_dmidecode_memory(LAPTOP_DMI.read_text(encoding="utf-8"))
    assert notes == []
    assert info.max_capacity_bytes == 64 * (1024**3)
    assert info.slots_total == 2
    assert info.slots_populated == 1
    assert info.slots_empty == 1
    assert len(info.devices) == 2

    slot0, slot1 = info.devices
    assert slot0.populated is True
    assert slot0.size_bytes == 16 * (1024**3)
    assert slot0.type == "DDR4"
    assert slot0.speed_mts == 3200
    assert slot0.configured_speed_mts == 3200
    assert slot0.manufacturer == "Samsung"
    assert slot0.part_number == "M471A2K43EB1-CWE"

    assert slot1.populated is False
    assert slot1.size_bytes is None
    assert slot1.type is None
    assert slot1.speed_mts is None
    assert slot1.manufacturer is None
    assert slot1.part_number is None


def test_parse_dmidecode_multiple_memory_arrays() -> None:
    info, _ = parse_dmidecode_memory(MULTI_ARRAY_DMI)
    assert info.max_capacity_bytes == 64 * (1024**3)
    assert info.slots_total == 4
    assert info.slots_populated == 1
    assert info.slots_empty == 3
    assert info.devices[0].size_bytes == 16384 * (1024**2)


@pytest.mark.parametrize(
    "bad_input",
    ["", "   \n", "Handle 0x0001, DMI type 0\nBIOS Information\n"],
)
def test_parse_dmidecode_empty_and_malformed(bad_input: str) -> None:
    with pytest.raises(ValueError):
        parse_dmidecode_memory(bad_input)


def test_get_dmi_memory_include_empty_slots_filter_and_strict_bool() -> None:
    settings = Settings(hw_replay_dir=LAPTOP_DMI.parent)

    res_all = run_tool(
        "get_dmi_memory",
        REGISTRY,
        params={"include_empty_slots": True},
        settings=settings,
    )
    assert res_all.status == Status.OK
    assert isinstance(res_all.data, DMIMemoryInfo)
    assert len(res_all.data.devices) == 2

    res_pop = run_tool(
        "get_dmi_memory",
        REGISTRY,
        params={"include_empty_slots": False},
        settings=settings,
    )
    assert res_pop.status == Status.OK
    assert len(res_pop.data.devices) == 1
    assert res_pop.data.devices[0].populated is True
    assert res_pop.data.slots_total == 2
    assert res_pop.data.slots_empty == 1

    # StrictBool must reject non-booleans like "false" or 1
    for bad_val in ("false", "true", 1, 0, "yes"):
        bad_res = run_tool(
            "get_dmi_memory",
            REGISTRY,
            params={"include_empty_slots": bad_val},
            settings=settings,
        )
        assert bad_res.status == Status.ERROR
        assert bad_res.error is not None
        assert bad_res.error.kind == ErrorKind.PARSE_ERROR


def test_get_dmi_memory_without_sudoers_returns_permission_denied() -> None:
    fake_sudo_fail = SimpleNamespace(
        returncode=1,
        stdout="",
        stderr="sudo: a password is required",
    )
    with (
        patch("app.execution.executor.discover_binary", return_value="/usr/bin/sudo"),
        patch("app.execution.executor.subprocess.run", return_value=fake_sudo_fail) as mock_run,
    ):
        result = run_tool("get_dmi_memory", REGISTRY)

    mock_run.assert_called_once()
    argv = mock_run.call_args.args[0]
    assert argv == ["/usr/bin/sudo", "-n", "/usr/sbin/dmidecode", "-t", "memory"]
    assert result.status == Status.UNAVAILABLE
    assert result.error is not None
    assert result.error.kind == ErrorKind.PERMISSION_DENIED
    assert result.error.hint == "scoped sudoers rule not installed"


def test_sudo_capability_check_uses_sudo_n_l() -> None:
    def fake_which(name: str, path: str | None = None) -> str | None:
        return f"/usr/bin/{name}"

    fake_denied = SimpleNamespace(returncode=1, stdout="", stderr="a password is required")
    with (
        patch("app.execution.capabilities.shutil.which", side_effect=fake_which),
        patch("app.execution.executor.subprocess.run", return_value=fake_denied) as mock_run,
    ):
        caps = discover_capabilities([REGISTRY["get_dmi_memory"]])

    mock_run.assert_called_once()
    assert mock_run.call_args.args[0] == [
        "/usr/bin/sudo",
        "-n",
        "-l",
        "/usr/sbin/dmidecode",
        "-t",
        "memory",
    ]
    assert caps["get_dmi_memory"].available is False
    assert caps["get_dmi_memory"].reason == "scoped sudoers rule not installed"

    fake_ok = SimpleNamespace(returncode=0, stdout="/usr/sbin/dmidecode -t memory\n", stderr="")
    with (
        patch("app.execution.capabilities.shutil.which", side_effect=fake_which),
        patch("app.execution.executor.subprocess.run", return_value=fake_ok),
    ):
        caps_ok = discover_capabilities([REGISTRY["get_dmi_memory"]])

    assert caps_ok["get_dmi_memory"].available is True
    assert caps_ok["get_dmi_memory"].reason is None
