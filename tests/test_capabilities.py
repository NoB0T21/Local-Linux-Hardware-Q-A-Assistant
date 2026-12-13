"""Tests for host binary discovery using the fixed trusted directory list."""

from unittest.mock import patch

from app.execution.capabilities import TRUSTED_BIN_DIRS, discover_binary, discover_capabilities
from app.tools.registry import REGISTRY


def test_discover_binary_ignores_process_path(monkeypatch) -> None:
    """discover_binary must pass TRUSTED_BIN_DIRS to shutil.which, ignoring os.environ['PATH']."""
    monkeypatch.setenv("PATH", "/tmp/evil:/home/user/bin")
    with patch("app.execution.capabilities.shutil.which", return_value="/usr/bin/lscpu") as mock_w:
        resolved = discover_binary("lscpu")

    assert resolved == "/usr/bin/lscpu"
    mock_w.assert_called_once()
    _, kwargs = mock_w.call_args
    for directory in TRUSTED_BIN_DIRS:
        assert directory in kwargs["path"]
    assert "/tmp/evil" not in kwargs["path"]


def test_discover_binary_rejects_paths_and_traversal() -> None:
    """Binary names containing slashes or '..' must be rejected."""
    assert discover_binary("/usr/bin/lscpu") is None
    assert discover_binary("../sh") is None
    assert discover_binary("bin\\sh") is None
    assert discover_binary("") is None


def test_discover_capabilities_marks_python_tools_available() -> None:
    """Pure-Python tools like get_environment_info are always available."""
    with patch("app.execution.capabilities.discover_binary", return_value=None):
        caps = discover_capabilities(REGISTRY.values())

    assert caps["get_environment_info"].available is True
    assert caps["get_cpu_info"].available is False
    assert caps["get_cpu_info"].reason is not None
