# Architecture & Implementation Guide (`approach.md`)

This document explains **every part of the Local Linux Hardware Q&A Assistant**: why it was designed this way, what technologies were chosen, how a question flows through the system, and **exactly which file and function** implements every piece of behavior.

---

## 1. Core Problem & Why This Approach Was Chosen

If you ask a normal LLM *"What CPU and RAM upgrade slots does my laptop have?"*, two things go wrong:
1. **Hallucination:** The LLM guesses from training data instead of reading the real machine.
2. **Command-injection risk:** Giving an LLM a generic `run_command(shell_string)` tool lets prompt injection or model mistakes execute arbitrary commands (`cat /etc/shadow`, `rm -rf /`, etc.).

This project solves both problems with **five strict architectural boundaries**:

| Problem | Architectural Decision | Where Enforced |
| --- | --- | --- |
| Arbitrary command execution | **Allow-listed Tool Registry:** The LLM can only choose from 7 fixed `tool_id` names. It never writes shell strings or command flags. | [`app/tools/registry.py`](app/tools/registry.py#L165-L252), [`app/execution/executor.py`](app/execution/executor.py#L248-L258) |
| Shell injection / `PATH` hijacking | **Single Safe Executor:** Only one file in the whole codebase may import `subprocess`. Commands run with `shell=False`, fixed `argv`, `LC_ALL=C`, a 5s timeout, a 1 MiB output cap, and binaries resolved strictly from `/usr/bin`, `/bin`, `/usr/sbin`, `/sbin`. | [`app/execution/executor.py`](app/execution/executor.py#L1-L195), [`app/execution/capabilities.py`](app/execution/capabilities.py#L10-L36), [`tests/test_lint_subprocess.py`](tests/test_lint_subprocess.py#L1-L52) |
| Raw text confusion / localized output | **Parse & Validate First:** `LC_ALL=C` forces English command output; deterministic Python parsers turn stdout into typed **Pydantic** models before the LLM sees anything. | [`app/parsers/`](app/parsers/), [`app/schemas/`](app/schemas/) |
| Guessing missing hardware facts | **Grounded Prompting + Explicit Unknowns:** The system prompt forces **Observed / Calculated / Unknown** sections and forbids guessing RAM slots or max RAM when `dmidecode` is unavailable. | [`app/agent/prompts.py`](app/agent/prompts.py#L9-L63) |
| Root privileges & WSL2/container limits | **Never Root + Virtualization Detection + Replay Mode:** `dmidecode` is optional via a hand-installed single-command `sudoers` rule. `get_environment_info` detects WSL2/containers/VMs, and `HW_REPLAY_DIR` allows fixture-based demos. | [`scripts/install_sudoers.sh`](scripts/install_sudoers.sh), [`app/tools/registry.py`](app/tools/registry.py#L45-L118), [`app/execution/executor.py`](app/execution/executor.py#L198-L234) |

---

## 2. Technology Stack & Why Each Tool Was Selected

| Technology | Role | Why Chosen |
| --- | --- | --- |
| **Python 3.11+** | Core language | Modern typing (`StrEnum`, `X \| Y` unions), fast stdlib `subprocess` / `json` / `shlex` / `ast`, and native Pydantic v2 support. |
| **FastAPI + Uvicorn** | Web server & REST API | Minimal boilerplate, automatic JSON request/response validation, clean dependency injection for `Origin` checks, and local `127.0.0.1` binding. |
| **Pydantic v2 + `pydantic-settings`** | Data schemas & config | Validates parsed tool output before the LLM sees it, enforces `StrictBool` and `extra="forbid"` on tool arguments, and loads `.env` settings safely. |
| **`httpx`** | HTTP client for Ollama | Clean synchronous HTTP client for `POST /api/chat` and `GET /api/tags` health checks with explicit timeouts. |
| **Ollama (`qwen2.5:7b-instruct` / `llama3.2:3b-instruct`)** | Local LLM inference | Runs 100% offline with tool calling; no data ever leaves the machine. |
| **KeywordRouterClient** | Deterministic fallback | Implements the same `LLMClient` protocol so the app and test suite work without Ollama running. |
| **Vanilla HTML / CSS / JS** | Single-page UI | Zero external CDNs, fonts, or build steps; works completely offline and prevents XSS by rendering text via `textContent`. |
| **`pytest` + `ruff`** | Testing & linting | Fast fixture-based unit/API testing and strict static linting (`E`, `F`, `I`, `UP`, `B`, `SIM`). |
| **Docker (non-root)** | Portable Linux runtime | Provides an isolated Linux environment (`python:3.11-slim`) for testing and replay demos without `--privileged`. |

---

## 3. End-to-End Request Flow

```mermaid
flowchart TD
    U["Browser UI (index.html + app.js)"] -->|"POST /api/chat (Origin checked)"| R["FastAPI Router (app/web/routes.py)"]
    R --> O["Orchestrator.handle_message (app/agent/orchestrator.py)"]
    O -->|"1. First turn in session"| ENV["get_environment_info (detect WSL2/container/VM/bare_metal)"]
    O -->|"2. Build prompt + last 6 turns"| LLM["LLMClient: OllamaClient or KeywordRouterClient (app/agent/llm_client.py)"]
    LLM -->|"Tool calls (max 4 rounds)"| CACHE{"Session Cache Hit? (app/memory/session.py)"}
    CACHE -->|Yes| O
    CACHE -->|No| EX["run_tool (app/execution/executor.py)"]
    EX -->|"Unknown ID / bad params"| ERR["Structured ToolError (never spawns subprocess)"]
    EX -->|"HW_REPLAY_DIR set"| REP["Read tests/fixtures/* (source='replay')"]
    EX -->|"Live mode"| SUB["subprocess.run(fixed argv, shell=False, LC_ALL=C, timeout=5s)"]
    SUB --> PAR["Parser (app/parsers/*) -> Pydantic Schema (app/schemas/*)"]
    PAR --> CACHE
    O -->|"Plain-text Observed/Calculated/Unknown answer"| U
```

### Step-by-step walkthrough of one question

Suppose you type **"What CPU do I have, and how many cores?"** and click **Ask**:
1. **Browser (`app/web/static/app.js`):** `sendMessage()` sends `POST /api/chat` with `{ "session_id": "...", "message": "..." }`.
2. **Origin & Length Guard (`app/web/routes.py`):**
   - `verify_origin` checks the `Origin` header and rejects anything other than `http(s)://127.0.0.1` or `http(s)://localhost` with HTTP `403`.
   - `ChatRequest` validates `1 <= len(message) <= 1000`.
3. **Environment Check (`app/agent/orchestrator.py`):**
   - `_ensure_environment()` sees this is a new session and executes `get_environment_info` first, caching it in `session.hardware_cache["get_environment_info:{}"]`.
4. **Prompt Construction (`app/agent/prompts.py`):**
   - `build_system_prompt()` builds instructions containing: JSON-only grounding rules, any unavailable tools + reasons, and a virtualization notice if `environment != "bare_metal"`.
5. **Tool-Call Loop (`app/agent/orchestrator.py`):**
   - `Orchestrator.handle_message()` calls `llm_client.chat(messages, tools=self.tool_definitions)` (up to `max_tool_rounds=4`).
   - If Ollama is unreachable (`OllamaUnavailableError`), it automatically falls back to `KeywordRouterClient`.
   - When the model requests `get_cpu_info`, `_execute_or_cache()` checks `session.hardware_cache`. On a cache miss, it calls `run_tool("get_cpu_info", ...)`.
6. **Safe Execution & Parsing (`app/execution/executor.py` + `app/parsers/lscpu.py`):**
   - `run_tool()` verifies `"get_cpu_info"` is in `REGISTRY`, checks parameter rules, resolves `lscpu` via `discover_binary("lscpu")` (only in `/usr/bin`, `/bin`, `/usr/sbin`, `/sbin`), and executes `["/usr/bin/lscpu"]` with `shell=False`, `LC_ALL=C`, and `timeout=5.0`.
   - `parse_lscpu()` parses `Key: value` lines into a `CPUInfo` Pydantic model and wraps it in `ToolResult(status="ok", source="lscpu", data=CPUInfo(...))`.
7. **Caching & Final Answer:**
   - The `ToolResult` is stored in `session.hardware_cache["get_cpu_info:{}"]` and passed back to the LLM as a `tool` message.
   - The LLM writes a grounded answer, the orchestrator saves the turn in `session.turns`, and returns `AgentReply` JSON to the browser.
8. **Safe UI Rendering (`app/web/static/app.js`):**
   - `appendMessage()` sets `bodyEl.textContent = text` (never `innerHTML`), renders `tools_used` chips (with `(cached)` on cache hits), and attaches a collapsible `<details>` viewer showing the raw `tool_results` JSON.

---

## 4. Exact Code Map (File by File)

### 4.1 Configuration

- **[`app/config.py`](app/config.py#L10-L39)**
  - `Settings` (`BaseSettings`): reads `.env` or environment variables:
    - `ollama_host` (`"http://127.0.0.1:11434"`), `ollama_model` (`"qwen2.5:7b-instruct"`), `ollama_fallback_model` (`"llama3.2:3b-instruct"`).
    - `host` (`"127.0.0.1"`), `port` (`8000`).
    - `tool_timeout_s` (`5.0`), `max_output_bytes` (`1_048_576` = 1 MiB).
    - `hw_replay_dir` (`Path | None = None`), `debug` (`False`).
    - `max_history_turns` (`6`), `max_tool_rounds` (`4`).
  - `get_settings()`: `@lru_cache(maxsize=1)` singleton accessor.

---

### 4.2 Data Contracts & Schemas (`app/schemas/`)

All tool results share one envelope so the agent, cache, and UI handle successes and errors uniformly:

- **[`app/schemas/common.py`](app/schemas/common.py#L9-L46)**
  - `Status(StrEnum)`: `"ok"`, `"partial"`, `"unavailable"`, `"error"`.
  - `ErrorKind(StrEnum)`: `"not_installed"`, `"permission_denied"`, `"timeout"`, `"nonzero_exit"`, `"parse_error"`, `"unknown_tool"`.
  - `ToolError`: `{ kind, message, hint }`.
  - `ToolResult`: `{ tool_id, status, source, data, error, notes, raw }` (`raw` is populated only if `debug=True`, truncated to 500 chars).
- **[`app/schemas/cpu.py`](app/schemas/cpu.py#L6-L19)** — `CPUInfo`: `model_name`, `architecture`, `sockets`, `cores_per_socket`, `threads_per_core`, `total_logical_cpus`, `max_mhz`, `min_mhz`, `l1d_cache`, `l1i_cache`, `l2_cache`, `l3_cache` (all nullable).
- **[`app/schemas/memory.py`](app/schemas/memory.py#L6-L13)** — `MemorySummary`: `total_bytes`, `used_bytes`, `available_bytes`, `swap_total_bytes`, `swap_used_bytes`.
- **[`app/schemas/storage.py`](app/schemas/storage.py#L8-L25)** — `BlockDevice` (`name`, `size_bytes`, `type`, `model`, `rota`, `is_ssd` derived from `not rota`, `transport`, `mountpoints`, recursive `children`) and `StorageInfo` (`devices`).
- **[`app/schemas/gpu.py`](app/schemas/gpu.py#L6-L22)** — `GPUDevice` (`pci_address`, `device_class`, `vendor`, `model`, `driver`, `vram_mib`, `driver_version`) and `GPUInfo` (`devices`).
- **[`app/schemas/dmi.py`](app/schemas/dmi.py#L6-L37)**
  - `SystemDMIInfo`: unprivileged fields from `/sys/class/dmi/id/*` (`sys_vendor`, `product_name`, `product_version`, `board_vendor`, `board_name`, `bios_vendor`, `bios_version`, `chassis_type`).
  - `DMIMemoryDevice`: per-slot fields (`locator`, `size_bytes`, `type`, `speed_mts`, `configured_speed_mts`, `manufacturer`, `part_number`, `populated`).
  - `DMIMemoryInfo`: `max_capacity_bytes`, `slots_total`, `slots_populated`, `slots_empty`, `devices`.
- **[`app/schemas/environment.py`](app/schemas/environment.py#L7-L14)** — `EnvironmentInfo`: `environment` (`"wsl2" | "container" | "vm" | "bare_metal" | "unknown"`), `signals`, `details`.

---

### 4.3 Tool Definitions, Allow-Listed Registry & Discovery

- **[`app/tools/definitions.py`](app/tools/definitions.py#L11-L33)**
  - `ToolSpec` (frozen dataclass): binds a `tool_id` to its immutable `argv` tuple, `source`, `requires_privilege`, `parser`, optional `python_runner`, `fallback_runner`/`fallback_source`, optional `secondary_argv`/`secondary_merger`, `param_model`, and `post_filter`.
- **[`app/tools/registry.py`](app/tools/registry.py#L165-L296)**
  - `REGISTRY` contains the **7** allow-listed tools:
    1. `get_cpu_info` → `("lscpu",)` → `parse_lscpu`
    2. `get_memory_summary` → `("free", "-b")` → `parse_free` (falls back to `read_proc_meminfo` when `free` is missing)
    3. `get_block_devices` → `("lsblk", "-J", "-b", "-o", "NAME,SIZE,TYPE,MOUNTPOINT,MODEL,ROTA,TRAN")` → `parse_lsblk`
    4. `get_gpu_info` → `("lspci", "-mm")` → `parse_lspci`, optionally enriched by `("nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits")` via `_merge_nvidia_smi` ([lines 141–162](app/tools/registry.py#L141-L162))
    5. `get_dmi_memory` → `("sudo", "-n", "/usr/sbin/dmidecode", "-t", "memory")` → `parse_dmidecode_memory` (`requires_privilege=True`), with `DMIMemoryParams` ([lines 121–126](app/tools/registry.py#L121-L126): `StrictBool` `include_empty_slots`, `extra="forbid"`) and `_filter_dmi_memory` ([lines 129–138](app/tools/registry.py#L129-L138))
    6. `get_system_dmi_info` → Python file reads via `read_system_dmi` (`/sys/class/dmi/id/*`)
    7. `get_environment_info` → Python file reads via `detect_environment` ([lines 45–118](app/tools/registry.py#L45-L118)): checks `/proc/version` (`microsoft`) and `/proc/sys/fs/binfmt_misc/WSLInterop` for `wsl2`, `/.dockerenv` and `/proc/1/cgroup` for `container`, `/sys/class/dmi/id/*` VM vendor strings for `vm`, else `bare_metal` or `unknown`.
  - `get_available_registry()` ([lines 255–265](app/tools/registry.py#L255-L265)) and `get_llm_tool_definitions()` ([lines 268–296](app/tools/registry.py#L268-L296)) expose **only available tools** to the LLM with `"additionalProperties": False`.
- **[`app/execution/capabilities.py`](app/execution/capabilities.py#L10-L83)**
  - `TRUSTED_BIN_DIRS = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")`.
  - `discover_binary(name)` rejects empty strings, `/`, `\`, or `..`, and calls `shutil.which(name, path=fixed_path)` so `os.environ["PATH"]` is never trusted.
  - `discover_capabilities(specs)` checks each tool at startup; for privileged `sudo` tools, it calls `check_sudo_capability()` (`sudo -n -l /usr/sbin/dmidecode -t memory`) without running `dmidecode`.

---

### 4.4 Safe Subprocess Executor (Security Core)

- **[`app/execution/executor.py`](app/execution/executor.py#L1-L402)** — **the only module in `app/` allowed to import `subprocess`**.
  - `SAFE_ENV` ([lines 20–23](app/execution/executor.py#L20-L23)): `{"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}`.
  - `_validate_params()` ([lines 33–62](app/execution/executor.py#L33-L62)): rejects any parameter when `param_model is None`, and validates strictly via Pydantic otherwise.
  - `check_sudo_capability()` ([lines 65–88](app/execution/executor.py#L65-L88)): runs `sudo -n -l <command_args>` with `shell=False` and `timeout=2.0` to detect whether the scoped sudoers rule is installed.
  - `_run_fixed_argv()` ([lines 91–195](app/execution/executor.py#L91-L195)):
    - Resolves the binary via `discover_binary()`.
    - Calls `subprocess.run(argv, shell=False, capture_output=True, text=True, timeout=cfg.tool_timeout_s, env=SAFE_ENV)`.
    - Maps `FileNotFoundError` → `NOT_INSTALLED`, `PermissionError` → `PERMISSION_DENIED`, `TimeoutExpired` → `TIMEOUT`.
    - Rejects stdout exceeding `cfg.max_output_bytes` (1 MiB) with `ErrorKind.PARSE_ERROR`.
    - Maps non-zero `sudo` exit to `PERMISSION_DENIED` with hint `"scoped sudoers rule not installed"`, and other non-zero exits to `NONZERO_EXIT`.
  - `_run_replay()` ([lines 198–234](app/execution/executor.py#L198-L234)): when `cfg.hw_replay_dir` is set, reads `<tool_id>.txt` or `<tool_id>.json`, runs the exact same parser + `post_filter`, and returns `source="replay"`.
  - `run_tool()` ([lines 237–402](app/execution/executor.py#L237-L402)): rejects unknown `tool_id` immediately with `ErrorKind.UNKNOWN_TOOL` before any binary lookup or `subprocess.run` call; runs replay, `python_runner`, or `_run_fixed_argv` + optional `fallback_runner` + optional `secondary_argv` merge.

---

### 4.5 Parsers (`app/parsers/`)

Every parser assumes `LC_ALL=C` (no localized labels) and raises `ValueError` on empty or malformed input so garbage never reaches the LLM:

- **[`app/parsers/lscpu.py`](app/parsers/lscpu.py#L30-L66)** — `parse_lscpu()`: splits `Key: value` lines, verifies at least one core CPU key exists, and extracts integers/floats/caches into `CPUInfo`.
- **[`app/parsers/free.py`](app/parsers/free.py#L15-L53)** — `parse_free()`: extracts `Mem:` and `Swap:` rows in bytes into `MemorySummary`.
- **[`app/parsers/proc_sys.py`](app/parsers/proc_sys.py#L32-L104)**
  - `parse_proc_meminfo()` / `read_proc_meminfo()`: parses `kB` lines from `/proc/meminfo` (`* 1024` bytes) as the unprivileged fallback for `free -b`.
  - `read_system_dmi()`: reads `/sys/class/dmi/id/*` and turns vendor placeholders (`"Default string"`, `"To be filled by O.E.M."`, `"Not Specified"`, etc.) into `None`.
- **[`app/parsers/lsblk.py`](app/parsers/lsblk.py#L79-L93)** — `parse_lsblk()`: uses `json.loads` (never column scraping), recursively parses `children`, normalizes `mountpoint`/`mountpoints`, and derives `is_ssd` from `rota == False`.
- **[`app/parsers/lspci.py`](app/parsers/lspci.py#L14-L60)** — `parse_lspci()`: uses `shlex.split` on `lspci -mm` lines and filters for VGA/3D/Display controllers.
- **[`app/parsers/nvidia_smi.py`](app/parsers/nvidia_smi.py#L6-L35)** — `parse_nvidia_smi()`: parses CSV `name, memory_mib, driver_version` lines.
- **[`app/parsers/dmidecode.py`](app/parsers/dmidecode.py#L75-L155)** — `parse_dmidecode_memory()`: splits sections on blank lines, aggregates multiple `Physical Memory Array` capacities/slot counts, converts `MB`/`MiB`/`GB`/`GiB` to bytes, treats `"No Module Installed"`, `"Unknown"`, and `"Not Specified"` as `None`, and computes `slots_populated` and `slots_empty`.

---

### 4.6 Agent, Session Cache, Prompts & Fallback Router

- **[`app/memory/session.py`](app/memory/session.py#L10-L55)** — `ChatTurn`, `SessionState` (`turns` + `hardware_cache`), and `SessionStore` (`get_or_create`, `reset`).
- **[`app/agent/prompts.py`](app/agent/prompts.py#L9-L63)** — `build_system_prompt()`: builds the grounding rules, lists `UNAVAILABLE TOOLS ON THIS HOST`, adds `ENVIRONMENT NOTICE` whenever `environment != "bare_metal"`, and adds `REPLAY MODE NOTICE` when `hw_replay_dir` is set.
- **[`app/agent/llm_client.py`](app/agent/llm_client.py#L28-L304)**
  - `LLMClient` (`Protocol`): single `chat(messages, tools)` method.
  - `OllamaClient` ([lines 44–114](app/agent/llm_client.py#L44-L114)): calls `POST {host}/api/chat` (`stream: False`) and `GET {host}/api/tags` in `health_check()`.
  - `KeywordRouterClient` ([lines 134–304](app/agent/llm_client.py#L134-L304)): deterministic fallback router matching regex rules (`cpu|processor`, `ram|memory`, `disk|storage|ssd`, `gpu|graphics`, `upgrade|slot`, `motherboard|bios`) to tool IDs, reading tool JSON outputs, computing GiB conversions with arithmetic shown, and reporting matching unavailable tools from the system prompt under **Unknown**.
- **[`app/agent/orchestrator.py`](app/agent/orchestrator.py#L41-L238)** — `Orchestrator`:
  - `_ensure_environment()` ([lines 68–77](app/agent/orchestrator.py#L68-L77)) runs `get_environment_info` once per session.
  - `_execute_or_cache()` ([lines 79–127](app/agent/orchestrator.py#L79-L127)) validates tool names, checks `session.hardware_cache` (unless user says `"refresh"` / `"re-run"`), and runs `run_tool()` on a cache miss.
  - `handle_message()` ([lines 129–238](app/agent/orchestrator.py#L129-L238)) runs the tool-call loop for at most `max_tool_rounds` (4), catches `OllamaUnavailableError` to fall back to `KeywordRouterClient`, forces a plain-text final answer with `tools=[]` if the round limit is reached, and returns `AgentReply`.

---

### 4.7 Web Backend & Offline Frontend

- **[`app/main.py`](app/main.py#L13-L45)** — `create_app()` mounts `/static` and includes the API router; `main()` runs `uvicorn` bound to `127.0.0.1:8000`.
- **[`app/web/routes.py`](app/web/routes.py#L55-L129)**
  - `verify_origin()` ([lines 55–66](app/web/routes.py#L55-L66)): `Depends(verify_origin)` on `POST /api/chat` and `POST /api/reset`; rejects any `Origin` whose hostname is not `127.0.0.1` or `localhost` with `403`.
  - `GET /` → serves `app/web/static/index.html`.
  - `GET /api/capabilities` → returns tool list, Ollama health/model, environment name, and `replay_mode`.
  - `POST /api/chat` → validates `1..1000` char message (`ChatRequest`), rejects blank messages with `422`, and calls `orchestrator.handle_message()`.
  - `POST /api/reset` → clears `session_id` from `SessionStore`.
- **[`app/web/static/index.html`](app/web/static/index.html)**, **[`style.css`](app/web/static/style.css)**, **[`app.js`](app/web/static/app.js)**
  - 100% offline (zero CDN `<script>` or `<link>` tags).
  - Displays permanent replay banner (`#replay-banner`), environment banner (`#env-banner`), unavailable-tools banner (`#unavailable-banner`), live host capabilities sidebar (`#cap-list`), quick-prompt buttons, tool chips (`(cached)` badge), and collapsible `"Data used"` `<details><pre>` JSON viewer.
  - Uses `textContent` everywhere (no `innerHTML`) to prevent XSS.

---

### 4.8 Supporting Scripts, Fixtures, Container & Docs

- **[`scripts/install_sudoers.sh`](scripts/install_sudoers.sh)** — prints the exact `/etc/sudoers.d/hw-assistant` rule (`<user> ALL=(root) NOPASSWD: /usr/sbin/dmidecode -t memory`), `chmod 0440`, and `visudo -cf` steps without modifying the system.
- **[`docs/sudoers.md`](docs/sudoers.md)** — documents the scoped sudoers setup and unprivileged fallback behavior.
- **[`docs/decisions.md`](docs/decisions.md)** — logs safety decisions made beyond `docs/IMPLEMENTATION_PLAN.md`.
- **[`tests/fixtures/`](tests/fixtures/)** — `wsl2/` (captured real Linux container outputs) and `laptop_ubuntu/` (full real-laptop fixture set including 1 populated + 1 empty RAM slot for `dmidecode`).
- **[`scripts/demo.py`](scripts/demo.py)** — automated walkthrough of all 5 Section 12 demo scenarios.
- **[`Dockerfile`](Dockerfile)** — non-root (`appuser`) container build for demos and replay mode (never `--privileged`).

---

## 5. How the Test Suite Verifies Every Safety Guarantee

All 76 tests in `tests/` run offline via `pytest -v`, alongside `ruff check .`:

| Test File | What It Verifies |
| --- | --- |
| [`tests/test_lint_subprocess.py`](tests/test_lint_subprocess.py) | Parses the Python AST of every file under `app/` and **fails** if `subprocess`, `os.system`, `os.popen`, or `shell=True` appears anywhere outside `app/execution/executor.py`. |
| [`tests/test_executor.py`](tests/test_executor.py) | Asserts `subprocess.run` is never called for forged IDs (`run_command`, `lscpu; rm -rf /`, `../../bin/sh`, `$(cat /etc/shadow)`) or unexpected params; tests `not_installed`, `timeout`, `nonzero_exit`, >1 MiB stdout rejection, `shell=False`, and `LC_ALL=C`. |
| [`tests/test_capabilities.py`](tests/test_capabilities.py) | Verifies `discover_binary()` ignores `os.environ["PATH"]` and rejects paths/`..`. |
| [`tests/test_environment.py`](tests/test_environment.py) | Tests `wsl2`, `container`, `vm`, `bare_metal`, and `unknown` detection using simulated `/proc` and `/sys` trees. |
| [`tests/test_registry.py`](tests/test_registry.py) | Verifies the 7 registered tool IDs and `"additionalProperties": False` in LLM tool schemas. |
| [`tests/test_parsers_phase2.py`](tests/test_parsers_phase2.py) | Fixture tests (normal, empty, malformed, localized-looking) for `lscpu`, `free`, `/proc/meminfo` fallback, `lsblk`, `lspci`, `nvidia-smi`, `/sys/class/dmi/id`, and `HW_REPLAY_DIR` replay mode. |
| [`tests/test_dmi.py`](tests/test_dmi.py) | Tests `dmidecode` with 1 populated + 1 empty slot, `"Unknown"`/`"Not Specified"`, multiple memory arrays, `include_empty_slots` filtering, `StrictBool` rejection of strings/ints, `permission_denied` hint, and `sudo -n -l` capability checks. |
| [`tests/test_agent.py`](tests/test_agent.py) | Uses mocked LLMs + `KeywordRouterClient` to test unknown tool call rejection, cache hits vs `"refresh"`, 4-round loop termination, unavailable-tool grounding, Ollama-unreachable fallback, and prompt disclosures. |
| [`tests/test_web.py`](tests/test_web.py) | Tests offline HTML, `/api/capabilities`, `Origin` 403 blocking vs localhost 200, 1000-char / blank message 422 rejection, chat + cache + reset flow, and absence of `innerHTML` in `app.js`. |
