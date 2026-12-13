"""Safe subprocess executor.

This is the ONLY module in the entire codebase permitted to import `subprocess`.
All commands run with fixed argv, shell=False, LC_ALL=C, a strict timeout,
and a stdout byte cap.
"""

import subprocess
from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from app.config import Settings, get_settings
from app.execution.capabilities import discover_binary
from app.schemas.common import ErrorKind, Status, ToolError, ToolResult
from app.tools.definitions import ToolSpec

SAFE_ENV: dict[str, str] = {
    "LC_ALL": "C",
    "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
}


def _validate_params(spec: ToolSpec, params: dict[str, Any] | None) -> ToolError | None:
    """Validate optional tool parameters strictly against spec.param_model."""
    if not params:
        if spec.param_model is not None:
            try:
                spec.param_model()
            except ValidationError as exc:
                return ToolError(
                    kind=ErrorKind.PARSE_ERROR,
                    message=f"Invalid parameters for {spec.tool_id}: {exc}",
                )
        return None

    if spec.param_model is None:
        return ToolError(
            kind=ErrorKind.PARSE_ERROR,
            message=f"Tool {spec.tool_id!r} does not accept any parameters.",
            hint=f"Unexpected parameters: {', '.join(sorted(params.keys()))}",
        )

    try:
        spec.param_model(**params)
    except ValidationError as exc:
        return ToolError(
            kind=ErrorKind.PARSE_ERROR,
            message=f"Invalid parameters for {spec.tool_id!r}: {exc}",
        )
    return None


def run_tool(
    tool_id: str,
    registry: Mapping[str, ToolSpec],
    *,
    params: dict[str, Any] | None = None,
    settings: Settings | None = None,
) -> ToolResult:
    """Execute an allow-listed tool by ID and return a structured ToolResult.

    Never raises to the caller; all failures are returned as structured ToolErrors.
    """
    if tool_id not in registry:
        return ToolResult(
            tool_id=tool_id,
            status=Status.ERROR,
            source="registry",
            error=ToolError(
                kind=ErrorKind.UNKNOWN_TOOL,
                message=f"Unknown tool ID: {tool_id!r}",
                hint="Select a valid tool ID from the registry.",
            ),
        )

    spec = registry[tool_id]
    cfg = settings or get_settings()

    param_error = _validate_params(spec, params)
    if param_error is not None:
        return ToolResult(
            tool_id=spec.tool_id,
            status=Status.ERROR,
            source=spec.source,
            error=param_error,
        )

    if spec.python_runner is not None:
        try:
            data = spec.python_runner()
        except OSError as exc:
            return ToolResult(
                tool_id=spec.tool_id,
                status=Status.ERROR,
                source=spec.source,
                error=ToolError(
                    kind=ErrorKind.PERMISSION_DENIED,
                    message=f"Failed to read system data: {exc}",
                ),
            )
        except Exception as exc:  # noqa: BLE001
            return ToolResult(
                tool_id=spec.tool_id,
                status=Status.ERROR,
                source=spec.source,
                error=ToolError(
                    kind=ErrorKind.PARSE_ERROR,
                    message=f"Failed to inspect {spec.source}: {exc}",
                ),
            )
        return ToolResult(
            tool_id=spec.tool_id,
            status=Status.OK,
            source=spec.source,
            data=data,
        )

    binary = spec.binary_name
    if binary is None:
        return ToolResult(
            tool_id=spec.tool_id,
            status=Status.ERROR,
            source=spec.source,
            error=ToolError(
                kind=ErrorKind.PARSE_ERROR,
                message=f"Tool {spec.tool_id!r} has neither argv nor python_runner configured.",
            ),
        )

    resolved_binary = discover_binary(binary)
    if resolved_binary is None:
        return ToolResult(
            tool_id=spec.tool_id,
            status=Status.UNAVAILABLE,
            source=spec.source,
            error=ToolError(
                kind=ErrorKind.NOT_INSTALLED,
                message=f"Required binary {binary!r} is not installed in trusted directories.",
                hint=(
                    f"Install {binary} and ensure it resides in "
                    "/usr/bin, /bin, /usr/sbin, or /sbin."
                ),
            ),
        )

    argv = [resolved_binary, *spec.argv[1:]]

    try:
        completed = subprocess.run(
            argv,
            shell=False,
            capture_output=True,
            text=True,
            timeout=cfg.tool_timeout_s,
            env=SAFE_ENV,
        )
    except FileNotFoundError:
        return ToolResult(
            tool_id=spec.tool_id,
            status=Status.UNAVAILABLE,
            source=spec.source,
            error=ToolError(
                kind=ErrorKind.NOT_INSTALLED,
                message=f"Binary {resolved_binary!r} could not be executed (not found).",
            ),
        )
    except PermissionError as exc:
        return ToolResult(
            tool_id=spec.tool_id,
            status=Status.ERROR,
            source=spec.source,
            error=ToolError(
                kind=ErrorKind.PERMISSION_DENIED,
                message=f"Permission denied executing {resolved_binary!r}: {exc}",
            ),
        )
    except subprocess.TimeoutExpired:
        return ToolResult(
            tool_id=spec.tool_id,
            status=Status.ERROR,
            source=spec.source,
            error=ToolError(
                kind=ErrorKind.TIMEOUT,
                message=f"Tool {spec.tool_id!r} timed out after {cfg.tool_timeout_s}s.",
            ),
        )

    stdout = completed.stdout or ""
    stderr = (completed.stderr or "").strip()

    if len(stdout.encode("utf-8", errors="replace")) > cfg.max_output_bytes:
        return ToolResult(
            tool_id=spec.tool_id,
            status=Status.ERROR,
            source=spec.source,
            error=ToolError(
                kind=ErrorKind.PARSE_ERROR,
                message=(
                    f"Output from {spec.tool_id!r} exceeded maximum allowed size "
                    f"({cfg.max_output_bytes} bytes)."
                ),
                hint="Inspect command output limits; oversized output is rejected for safety.",
            ),
        )

    if completed.returncode != 0:
        if spec.requires_privilege and binary == "sudo":
            return ToolResult(
                tool_id=spec.tool_id,
                status=Status.UNAVAILABLE,
                source=spec.source,
                error=ToolError(
                    kind=ErrorKind.PERMISSION_DENIED,
                    message=stderr or f"sudo failed with exit code {completed.returncode}.",
                    hint="scoped sudoers rule not installed",
                ),
            )
        return ToolResult(
            tool_id=spec.tool_id,
            status=Status.ERROR,
            source=spec.source,
            error=ToolError(
                kind=ErrorKind.NONZERO_EXIT,
                message=stderr or f"Command exited with status {completed.returncode}.",
            ),
        )

    if spec.parser is None:
        return ToolResult(
            tool_id=spec.tool_id,
            status=Status.ERROR,
            source=spec.source,
            error=ToolError(
                kind=ErrorKind.PARSE_ERROR,
                message=f"No parser configured for {spec.tool_id!r}.",
            ),
        )

    try:
        parsed = spec.parser(stdout)
    except Exception as exc:  # noqa: BLE001
        return ToolResult(
            tool_id=spec.tool_id,
            status=Status.ERROR,
            source=spec.source,
            error=ToolError(
                kind=ErrorKind.PARSE_ERROR,
                message=f"Failed to parse output from {spec.source}: {exc}",
            ),
            raw=stdout[:500] if cfg.debug else None,
        )

    return ToolResult(
        tool_id=spec.tool_id,
        status=Status.OK,
        source=spec.source,
        data=parsed,
        raw=stdout[:500] if cfg.debug else None,
    )
