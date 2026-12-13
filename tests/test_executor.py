"""Tests for the safe subprocess executor."""

import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.config import Settings
from app.execution.executor import SAFE_ENV, run_tool
from app.schemas.common import ErrorKind, Status
from app.schemas.cpu import CPUInfo
from app.tools.registry import REGISTRY

SAMPLE_LSCPU = """\
Architecture:                         x86_64
CPU(s):                               8
Thread(s) per core:                   2
Core(s) per socket:                   4
Socket(s):                            1
Vendor ID:                            GenuineIntel
Model name:                           12th Gen Intel(R) Core(TM) i7-12700H
CPU max MHz:                          4700.0000
CPU min MHz:                          400.0000
L1d cache:                            192 KiB (4 instances)
L1i cache:                            128 KiB (4 instances)
L2 cache:                             5 MiB (4 instances)
L3 cache:                             24 MiB (1 instance)
"""


@pytest.mark.parametrize(
    "bad_tool_id",
    [
        "run_command",
        "lscpu; rm -rf /",
        "../../bin/sh",
        "$(cat /etc/shadow)",
        "",
        "nonexistent_tool",
    ],
)
def test_unknown_tool_id_rejected_without_spawning_process(bad_tool_id: str) -> None:
    """Unknown tool IDs must be rejected before subprocess.run is ever called."""
    with patch("app.execution.executor.subprocess.run") as mock_run:
        result = run_tool(bad_tool_id, REGISTRY)

    mock_run.assert_not_called()
    assert result.status == Status.ERROR
    assert result.error is not None
    assert result.error.kind == ErrorKind.UNKNOWN_TOOL


def test_unknown_parameters_rejected_without_spawning_process() -> None:
    """Unexpected parameters on a parameterless tool are rejected safely."""
    with patch("app.execution.executor.subprocess.run") as mock_run:
        result = run_tool("get_cpu_info", REGISTRY, params={"cmd": "id"})

    mock_run.assert_not_called()
    assert result.status == Status.ERROR
    assert result.error is not None
    assert result.error.kind == ErrorKind.PARSE_ERROR


def test_missing_binary_returns_not_installed() -> None:
    """Missing binary returns Status.UNAVAILABLE and ErrorKind.NOT_INSTALLED."""
    with (
        patch("app.execution.executor.discover_binary", return_value=None),
        patch("app.execution.executor.subprocess.run") as mock_run,
    ):
        result = run_tool("get_cpu_info", REGISTRY)

    mock_run.assert_not_called()
    assert result.status == Status.UNAVAILABLE
    assert result.error is not None
    assert result.error.kind == ErrorKind.NOT_INSTALLED


def test_timeout_returns_structured_timeout_error() -> None:
    """subprocess.TimeoutExpired is mapped to ErrorKind.TIMEOUT."""
    settings = Settings(tool_timeout_s=1.0)
    with (
        patch("app.execution.executor.discover_binary", return_value="/usr/bin/lscpu"),
        patch(
            "app.execution.executor.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["/usr/bin/lscpu"], timeout=1.0),
        ),
    ):
        result = run_tool("get_cpu_info", REGISTRY, settings=settings)

    assert result.status == Status.ERROR
    assert result.error is not None
    assert result.error.kind == ErrorKind.TIMEOUT


def test_nonzero_exit_returns_structured_error() -> None:
    """Non-zero exit codes return ErrorKind.NONZERO_EXIT."""
    fake_completed = SimpleNamespace(returncode=2, stdout="", stderr="lscpu: failed")
    with (
        patch("app.execution.executor.discover_binary", return_value="/usr/bin/lscpu"),
        patch("app.execution.executor.subprocess.run", return_value=fake_completed),
    ):
        result = run_tool("get_cpu_info", REGISTRY)

    assert result.status == Status.ERROR
    assert result.error is not None
    assert result.error.kind == ErrorKind.NONZERO_EXIT
    assert "lscpu: failed" in result.error.message


def test_oversized_output_rejected() -> None:
    """Stdout exceeding max_output_bytes is rejected before parsing."""
    settings = Settings(max_output_bytes=64)
    fake_completed = SimpleNamespace(returncode=0, stdout="A" * 128, stderr="")
    with (
        patch("app.execution.executor.discover_binary", return_value="/usr/bin/lscpu"),
        patch("app.execution.executor.subprocess.run", return_value=fake_completed),
    ):
        result = run_tool("get_cpu_info", REGISTRY, settings=settings)

    assert result.status == Status.ERROR
    assert result.error is not None
    assert result.error.kind == ErrorKind.PARSE_ERROR
    assert "exceeded maximum allowed size" in result.error.message


def test_successful_cpu_info_execution_uses_safe_env_and_shell_false() -> None:
    """Valid execution uses shell=False, LC_ALL=C, and returns validated CPUInfo."""
    fake_completed = SimpleNamespace(returncode=0, stdout=SAMPLE_LSCPU, stderr="")
    with (
        patch("app.execution.executor.discover_binary", return_value="/usr/bin/lscpu"),
        patch("app.execution.executor.subprocess.run", return_value=fake_completed) as mock_run,
    ):
        result = run_tool("get_cpu_info", REGISTRY)

    mock_run.assert_called_once()
    _, kwargs = mock_run.call_args
    assert kwargs["shell"] is False
    assert kwargs["env"] == SAFE_ENV
    assert kwargs["env"]["LC_ALL"] == "C"

    assert result.status == Status.OK
    assert isinstance(result.data, CPUInfo)
    assert result.data.model_name == "12th Gen Intel(R) Core(TM) i7-12700H"
    assert result.data.total_logical_cpus == 8
    assert result.data.cores_per_socket == 4
