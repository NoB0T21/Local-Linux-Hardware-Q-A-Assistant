# Architecture and Safety Decisions

This file records decisions made where `docs/IMPLEMENTATION_PLAN.md` leaves implementation details open. In all cases, the more restrictive and safer option is chosen.

## Phase 1

1. **Oversized stdout handling (`executor.py`)**
   - `docs/IMPLEMENTATION_PLAN.md` (Section 5) defines six `ErrorKind` values (`not_installed`, `permission_denied`, `timeout`, `nonzero_exit`, `parse_error`, `unknown_tool`) and requires capping stdout at ~1 MB (`1_048_576` bytes).
   - Decision: If a command's stdout exceeds `max_output_bytes`, `executor.py` stops before parsing and returns `ToolResult(status="error", error=ToolError(kind=ErrorKind.parse_error, ...))` with a clear size-limit message, rather than adding an undocumented `ErrorKind` or passing truncated/unbounded output to the LLM.

2. **Strict parameter validation (`registry.py`)**
   - Decision: Tool parameter inputs are validated with strict schemas (`extra="forbid"`). Any unknown parameter or non-boolean value for `include_empty_slots` is rejected before execution.

3. **Binary discovery (`capabilities.py`)**
   - Decision: `discover_binary` only searches the fixed tuple `("/usr/bin", "/bin", "/usr/sbin", "/sbin")` using `os.pathsep.join(...)` passed to `shutil.which(..., path=...)`. `os.environ.get("PATH")` is never read or trusted.

4. **`get_environment_info` execution (`registry.py` / `executor.py`)**
   - Decision: Environment detection reads `/proc/version`, `/proc/sys/fs/binfmt_misc/WSLInterop`, `/.dockerenv`, `/proc/1/cgroup`, and `/sys/class/dmi/id/*` via standard Python file I/O (with safe `OSError` handling). If `systemd-detect-virt` is checked as a fallback, it is executed strictly through `executor.py` so `subprocess` is never imported or called outside `executor.py`.

5. **Non-privileged execution (`executor.py`)**
   - Decision: `executor.py` always sets `shell=False`, `env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}`, and `timeout=settings.tool_timeout_s`.
