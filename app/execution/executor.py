"""Safe subprocess executor.

This is the ONLY module in the entire codebase permitted to import `subprocess`.
All commands run with fixed argv, shell=False, LC_ALL=C, a strict timeout,
and a stdout byte cap.
"""

import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from app.config import Settings, get_settings
from app.execution.capabilities import discover_binary
from app.schemas.common import ErrorKind, Status, ToolError, ToolResult
from app.tools.definitions import ToolSpec

SAFE_ENV: dict[str, str] = {
    "LC_ALL": "C",
    "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
}


def _unpack_parsed(result: Any) -> tuple[Any, list[str]]:
    """Support parsers/runners returning either `model` or `(model, notes)`."""
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[1], list):
        return result[0], list(result[1])
    return result, []


def _validate_params(
    spec: ToolSpec,
    params: dict[str, Any] | None,
) -> tuple[BaseModel | None, ToolError | None]:
    """Validate optional tool parameters strictly against spec.param_model."""
    if not params:
        if spec.param_model is not None:
            try:
                return spec.param_model(), None
            except ValidationError as exc:
                return None, ToolError(
                    kind=ErrorKind.PARSE_ERROR,
                    message=f"Invalid parameters for {spec.tool_id}: {exc}",
                )
        return None, None

    if spec.param_model is None:
        return None, ToolError(
            kind=ErrorKind.PARSE_ERROR,
            message=f"Tool {spec.tool_id!r} does not accept any parameters.",
            hint=f"Unexpected parameters: {', '.join(sorted(params.keys()))}",
        )

    try:
        return spec.param_model(**params), None
    except ValidationError as exc:
        return None, ToolError(
            kind=ErrorKind.PARSE_ERROR,
            message=f"Invalid parameters for {spec.tool_id!r}: {exc}",
        )


def check_sudo_capability(
    command_args: tuple[str, ...],
    timeout_s: float = 2.0,
) -> tuple[bool, str | None]:
    """Check whether `sudo -n -l <command_args>` succeeds without running the command."""
    sudo_bin = discover_binary("sudo")
    if sudo_bin is None:
        return False, "Binary 'sudo' not found in trusted directories."

    try:
        completed = subprocess.run(
            [sudo_bin, "-n", "-l", *command_args],
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=SAFE_ENV,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"sudo capability check failed: {exc}"

    if completed.returncode == 0:
        return True, None
    return False, "scoped sudoers rule not installed"


def _run_fixed_argv(
    spec: ToolSpec,
    argv_tuple: tuple[str, ...],
    cfg: Settings,
) -> tuple[str | None, ToolResult | None]:
    """Run a fixed argv command safely, returning (stdout, None) or (None, ToolResult)."""
    binary = argv_tuple[0]
    resolved_binary = discover_binary(binary)
    if resolved_binary is None:
        return None, ToolResult(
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

    argv = [resolved_binary, *argv_tuple[1:]]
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
        return None, ToolResult(
            tool_id=spec.tool_id,
            status=Status.UNAVAILABLE,
            source=spec.source,
            error=ToolError(
                kind=ErrorKind.NOT_INSTALLED,
                message=f"Binary {resolved_binary!r} could not be executed (not found).",
            ),
        )
    except PermissionError as exc:
        return None, ToolResult(
            tool_id=spec.tool_id,
            status=Status.ERROR,
            source=spec.source,
            error=ToolError(
                kind=ErrorKind.PERMISSION_DENIED,
                message=f"Permission denied executing {resolved_binary!r}: {exc}",
            ),
        )
    except subprocess.TimeoutExpired:
        return None, ToolResult(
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
        return None, ToolResult(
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
            return None, ToolResult(
                tool_id=spec.tool_id,
                status=Status.UNAVAILABLE,
                source=spec.source,
                error=ToolError(
                    kind=ErrorKind.PERMISSION_DENIED,
                    message=stderr or f"sudo failed with exit code {completed.returncode}.",
                    hint="scoped sudoers rule not installed",
                ),
            )
        return None, ToolResult(
            tool_id=spec.tool_id,
            status=Status.ERROR,
            source=spec.source,
            error=ToolError(
                kind=ErrorKind.NONZERO_EXIT,
                message=stderr or f"Command exited with status {completed.returncode}.",
            ),
        )

    return stdout, None


def _run_replay(
    spec: ToolSpec,
    replay_dir: Path,
    cfg: Settings,
    param_obj: BaseModel | None = None,
) -> ToolResult | None:
    """If a replay fixture exists for spec.tool_id, parse and return it with source='replay'."""
    if spec.parser is None:
        return None

    for ext in (".txt", ".json"):
        candidate = replay_dir / f"{spec.tool_id}{ext}"
        if candidate.is_file():
            raw_text = candidate.read_text(encoding="utf-8", errors="replace")
            try:
                data, notes = _unpack_parsed(spec.parser(raw_text))
                if spec.post_filter is not None and param_obj is not None:
                    data = spec.post_filter(data, param_obj, notes)
            except Exception as exc:  # noqa: BLE001
                return ToolResult(
                    tool_id=spec.tool_id,
                    status=Status.ERROR,
                    source="replay",
                    error=ToolError(
                        kind=ErrorKind.PARSE_ERROR,
                        message=f"Failed to parse replay fixture {candidate.name}: {exc}",
                    ),
                )
            return ToolResult(
                tool_id=spec.tool_id,
                status=Status.OK,
                source="replay",
                data=data,
                notes=notes,
                raw=raw_text[:500] if cfg.debug else None,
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

    param_obj, param_error = _validate_params(spec, params)
    if param_error is not None:
        return ToolResult(
            tool_id=spec.tool_id,
            status=Status.ERROR,
            source=spec.source,
            error=param_error,
        )

    if cfg.hw_replay_dir is not None:
        replay_result = _run_replay(spec, cfg.hw_replay_dir, cfg, param_obj=param_obj)
        if replay_result is not None:
            return replay_result

    if spec.python_runner is not None:
        try:
            data, notes = _unpack_parsed(spec.python_runner())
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
            notes=notes,
        )

    if not spec.argv:
        return ToolResult(
            tool_id=spec.tool_id,
            status=Status.ERROR,
            source=spec.source,
            error=ToolError(
                kind=ErrorKind.PARSE_ERROR,
                message=f"Tool {spec.tool_id!r} has neither argv nor python_runner configured.",
            ),
        )

    stdout, err_result = _run_fixed_argv(spec, spec.argv, cfg)
    if err_result is not None:
        if (
            err_result.error is not None
            and err_result.error.kind == ErrorKind.NOT_INSTALLED
            and spec.fallback_runner is not None
        ):
            try:
                fb_data, fb_notes = _unpack_parsed(spec.fallback_runner())
                fb_notes.append(
                    f"Fell back to {spec.fallback_source or 'fallback'} "
                    f"because {spec.binary_name!r} is unavailable."
                )
                return ToolResult(
                    tool_id=spec.tool_id,
                    status=Status.OK,
                    source=spec.fallback_source or spec.source,
                    data=fb_data,
                    notes=fb_notes,
                )
            except Exception as exc:  # noqa: BLE001
                return ToolResult(
                    tool_id=spec.tool_id,
                    status=Status.ERROR,
                    source=spec.fallback_source or spec.source,
                    error=ToolError(
                        kind=ErrorKind.PARSE_ERROR,
                        message=f"Fallback {spec.fallback_source} failed: {exc}",
                    ),
                )
        return err_result

    assert stdout is not None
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
        parsed, notes = _unpack_parsed(spec.parser(stdout))
        if spec.post_filter is not None and param_obj is not None:
            parsed = spec.post_filter(parsed, param_obj, notes)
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

    if spec.secondary_argv and spec.secondary_merger is not None:
        sec_stdout, sec_err = _run_fixed_argv(spec, spec.secondary_argv, cfg)
        if sec_stdout is not None:
            try:
                parsed = spec.secondary_merger(parsed, sec_stdout, notes)
            except Exception as exc:  # noqa: BLE001
                notes.append(f"Optional secondary source failed to parse: {exc}")
        elif (
            sec_err is not None
            and sec_err.error is not None
            and sec_err.error.kind != ErrorKind.NOT_INSTALLED
        ):
            notes.append(
                f"Optional {spec.secondary_argv[0]} unavailable: {sec_err.error.message}"
            )

    return ToolResult(
        tool_id=spec.tool_id,
        status=Status.OK,
        source=spec.source,
        data=parsed,
        notes=notes,
        raw=stdout[:500] if cfg.debug else None,
    )
