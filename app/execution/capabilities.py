"""Host binary discovery using a fixed, trusted directory list."""

import os
import shutil
from collections.abc import Iterable
from dataclasses import dataclass

from app.tools.definitions import ToolSpec

TRUSTED_BIN_DIRS: tuple[str, ...] = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")


@dataclass(frozen=True)
class ToolCapability:
    """Availability status of a single tool on the current host."""

    tool_id: str
    available: bool
    resolved_binary: str | None = None
    reason: str | None = None


def discover_binary(
    name: str,
    search_dirs: tuple[str, ...] = TRUSTED_BIN_DIRS,
) -> str | None:
    """Resolve an executable name strictly within TRUSTED_BIN_DIRS.

    Never reads or trusts the process's PATH environment variable.
    Rejects any name containing path separators or traversal segments.
    """
    if not name or "/" in name or "\\" in name or ".." in name:
        return None

    fixed_path = os.pathsep.join(search_dirs)
    return shutil.which(name, path=fixed_path)


def discover_capabilities(specs: Iterable[ToolSpec]) -> dict[str, ToolCapability]:
    """Check host availability for each ToolSpec in the registry."""
    from app.execution.executor import check_sudo_capability

    capabilities: dict[str, ToolCapability] = {}
    for spec in specs:
        binary = spec.binary_name
        if binary is None:
            capabilities[spec.tool_id] = ToolCapability(
                tool_id=spec.tool_id,
                available=True,
                resolved_binary=None,
                reason=None,
            )
            continue

        resolved = discover_binary(binary)
        if resolved is None:
            if spec.fallback_runner is not None:
                capabilities[spec.tool_id] = ToolCapability(
                    tool_id=spec.tool_id,
                    available=True,
                    resolved_binary=None,
                    reason=None,
                )
                continue
            capabilities[spec.tool_id] = ToolCapability(
                tool_id=spec.tool_id,
                available=False,
                resolved_binary=None,
                reason=f"Binary {binary!r} not found in {', '.join(TRUSTED_BIN_DIRS)}",
            )
            continue

        if spec.requires_privilege and binary == "sudo":
            # Strip `sudo` and `-n` to verify the exact target command via `sudo -n -l`.
            cmd_args = tuple(arg for arg in spec.argv[1:] if arg != "-n")
            permitted, reason = check_sudo_capability(cmd_args)
            capabilities[spec.tool_id] = ToolCapability(
                tool_id=spec.tool_id,
                available=permitted,
                resolved_binary=resolved,
                reason=reason,
            )
            continue

        capabilities[spec.tool_id] = ToolCapability(
            tool_id=spec.tool_id,
            available=True,
            resolved_binary=resolved,
            reason=None,
        )
    return capabilities
