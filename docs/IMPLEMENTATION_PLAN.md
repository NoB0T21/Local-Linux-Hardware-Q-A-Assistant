# Implementation Plan: Local Linux Hardware Q&A Assistant

> Hand this file to Antigravity as the build brief. Build phase by phase, and finish each phase's "Done when" checks before starting the next one.

## 0. Decisions already made

| Topic | Decision |
| --- | --- |
| LLM | Fully local via **Ollama**. Default model `qwen2.5:7b-instruct`, fallback `llama3.2:3b-instruct`. Model name is configurable. No cloud provider in the MVP. |
| Interface | **Lightweight web UI**: FastAPI backend and a single static HTML/JS page, bound to `127.0.0.1` only. |
| Privileged data | `dmidecode` is an **optional tool**. It runs through a **scoped sudoers rule** that the user installs by hand, and the README documents it. The app never edits sudoers and never runs as root. |
| Language | Python 3.11+ |

## 1. Goal and hard rules

Build a local assistant that answers questions about the real hardware of the Linux machine it runs on.

1. The LLM only picks **tool IDs** from a registry. It never writes command strings.
2. Every command is a **fixed argv list**, run with `shell=False`, a timeout and captured output.
3. Raw output is parsed into **validated Pydantic models** before the LLM sees it.
4. The answer comes **only from that JSON**. If a fact is missing, the assistant says so and names the missing source or permission.
5. The app **never runs as root** and never changes the system.

## 2. Architecture

```
Browser (static page)
   │  POST /api/chat  (SSE or JSON)
   ▼
FastAPI (127.0.0.1)
   │
   ▼
Agent (orchestrator) ──► Ollama (tool-calling)
   │         ▲
   │ tool_id │ validated JSON
   ▼         │
Tool Registry ─► Safe Executor ─► Parser ─► Pydantic schema ─► Hardware Cache
```

Layers:

- **Web layer**: serves the page and the chat API.
- **Conversation state**: recent turns plus the hardware JSON cache for each session.
- **Agent**: sends the question, the tool definitions and the system prompt to Ollama. It runs the tool-call loop (at most 4 iterations) and then asks for the final answer.
- **Tool registry**: the allow-list. Each tool has an ID, a fixed argv, a parser, a result schema and a `requires_privilege` flag.
- **Safe executor**: the only module that imports `subprocess`.
- **Parsers and schemas**: convert text into typed data.

## 3. Repository layout

```
linux-hardware-assistant/
  app/
    main.py              # FastAPI app factory, uvicorn entry
    config.py            # pydantic-settings: model, host, port, timeouts
    web/
      routes.py          # /, /api/chat, /api/capabilities, /api/reset
      static/index.html  # single-page chat UI (vanilla JS, no CDN)
      static/app.js
      static/style.css
    schemas/
      common.py          # ToolResult, ToolError, Status enum
      cpu.py memory.py storage.py gpu.py dmi.py
    tools/
      registry.py        # allow-list, discovery filter, LLM tool definitions
      definitions.py     # one ToolSpec per tool
    execution/
      executor.py        # safe subprocess wrapper
      capabilities.py    # shutil.which discovery
    parsers/
      lscpu.py lsblk.py free.py dmidecode.py lspci.py nvidia_smi.py
      proc_sys.py        # /proc/meminfo, /sys/class/dmi/id fallbacks
    agent/
      orchestrator.py    # tool-call loop
      prompts.py         # system prompt, grounding rules
      llm_client.py      # Ollama client behind an interface
    memory/
      session.py         # turns and hardware cache
  tests/
    fixtures/            # real captured command outputs
    test_*.py
  docs/
    sudoers.md
  scripts/
    install_sudoers.sh   # prints the rule, does NOT install it silently
  .env.example
  pyproject.toml
  README.md
```

## 4. Tool registry

Only the IDs below are exposed to the LLM. Absolute paths are resolved once at startup from a fixed list of directories (`/usr/bin`, `/bin`, `/usr/sbin`, `/sbin`). `PATH` is not trusted.

| Tool ID | Source | Argv (fixed) | Privilege |
| --- | --- | --- | --- |
| `get_cpu_info` | lscpu | `[lscpu]` | no |
| `get_memory_summary` | free, fallback `/proc/meminfo` | `[free, -b]` | no |
| `get_block_devices` | lsblk | `[lsblk, -J, -b, -o, NAME,SIZE,TYPE,MOUNTPOINT,MODEL,ROTA,TRAN]` | no |
| `get_gpu_info` | lspci, optional nvidia-smi | `[lspci, -mm]` and `[nvidia-smi, --query-gpu=name,memory.total,driver_version, --format=csv,noheader,nounits]` | no |
| `get_dmi_memory` | dmidecode via sudo | `[sudo, -n, /usr/sbin/dmidecode, -t, memory]` | yes (optional) |
| `get_system_dmi_info` | `/sys/class/dmi/id/*` (file reads) | none | no |

Rules:

- No tool accepts free-text parameters. The only allowed parameter is `get_dmi_memory(include_empty_slots: bool)`, which filters the parsed result and never changes the argv.
- Use `lsblk -b` so sizes are in bytes.
- The sudo command must match the sudoers rule exactly (see section 7).
- At startup, filter the registry by what exists on the host. The LLM only sees available tools. The system prompt lists unavailable tools with the reason.
- Never expose `run_command`, and never expose `inxi` in the MVP.

## 5. Safe executor

Single function, for example `run_tool(spec) -> ToolResult`:

```python
subprocess.run(spec.argv, shell=False, capture_output=True, text=True,
               timeout=settings.tool_timeout_s,  # default 5
               env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"})
```

- Force `LC_ALL=C` so output is not localized and parsers stay stable.
- Reject unknown `tool_id` before anything else happens.
- Cap stdout at about 1 MB.
- Return structured errors and never raise to the agent. The error kinds are:
  - `not_installed`
  - `permission_denied`
  - `timeout`
  - `nonzero_exit`
  - `parse_error`
  - `unknown_tool`
- For sudo, `-n` is mandatory so it never prompts. If sudo asks for a password, map the failure to `permission_denied` with the hint "scoped sudoers rule not installed".
- Add a lint test that fails if `shell=True`, `os.system` or `subprocess` appears outside `executor.py`.

## 6. Schemas and parsing

Every result uses a common envelope:

```python
class ToolResult(BaseModel):
    tool_id: str
    status: Literal["ok", "partial", "unavailable", "error"]
    source: str                 # e.g. "lscpu", "/proc/meminfo"
    data: <typed model> | None
    error: ToolError | None     # kind + human message + hint
    notes: list[str] = []       # e.g. "slot count unknown: dmidecode not permitted"
```

Typed models:

- **CPU**: model name, architecture, sockets, cores per socket, threads per core, total logical CPUs, max and min MHz (nullable), cache sizes (nullable).
- **Memory summary**: total, used, available and swap total, all in bytes.
- **DMI memory** (optional): `max_capacity_bytes`, `slots_total`, `devices[]` with locator, size_bytes (null if empty), type, speed_mts, configured_speed_mts, manufacturer, part number (null if empty), `populated: bool`, `slots_populated` and `slots_empty` (derived).
- **Storage**: list of devices (name, size_bytes, type, model, rota, transport, mountpoints) and derived `is_ssd` (from `rota == false`).
- **GPU**: list of devices (vendor, model, PCI address, class, driver if known) plus optional NVIDIA extras (VRAM, driver version).

Parsing rules:

- `lsblk`: use `json.loads`, never scrape columns.
- `lscpu`: parse `Key: value` lines.
- `dmidecode`: split on blank lines into "Physical Memory Array" and "Memory Device" sections. Handle "No Module Installed", "Unknown" and "Not Specified" as null.
- Unknown values become `null` with a note. Never invent defaults.
- Keep a truncated `raw` excerpt in debug mode only.

## 7. Privilege handling for dmidecode

1. `scripts/install_sudoers.sh` **prints** the rule and the install steps. It does not install anything. Example rule for `/etc/sudoers.d/hw-assistant`:
   ```
   <username> ALL=(root) NOPASSWD: /usr/sbin/dmidecode -t memory
   ```
2. The README states that the user must validate it with `sudo visudo -cf /etc/sudoers.d/hw-assistant` and that the rule allows only that one argument list.
3. The capability check runs `sudo -n -l /usr/sbin/dmidecode -t memory` (without executing dmidecode) and marks `get_dmi_memory` available or unavailable.
4. If it is unavailable, the assistant falls back to `get_memory_summary` and `get_system_dmi_info`. It must state that **RAM upgrade capacity cannot be determined** without DMI data. It must not infer a motherboard maximum from the installed RAM.

## 8. Agent and grounding

**Orchestration loop**

1. Build messages: system prompt, the last N turns (default 6) and the user question.
2. Pass only the available tool definitions to Ollama (`/api/chat` with `tools`).
3. If the model returns tool calls:
   - Validate each tool name against the registry. Reject unknown names, and return a structured `unknown_tool` result to the model.
   - Check the session cache first. Run the executor only on a cache miss, or when the user asks to refresh.
   - Append the tool results as `tool` messages.
4. Loop until the model returns plain text, with a maximum of 4 rounds.
5. Store results in the cache and the answer in the history.

**System prompt requirements** (in `prompts.py`)

- Answer only from the provided tool JSON.
- If a fact is not in the JSON, reply: "I cannot determine this hardware detail from system data", then name the missing tool, binary or permission.
- Never guess slot counts, maximum RAM, or empty slots from incomplete data.
- Structure answers as **Observed** (from tools), **Calculated** (derived, show the arithmetic) and **Unknown**.
- Never output commands for the user to run, except pointing to the README's sudoers step when `dmidecode` is unavailable.
- Convert units for readability (GiB) but keep the exact bytes available.

**Deterministic router fallback.** Implement a simple keyword router (`cpu|processor`, `ram|memory`, `disk|storage|ssd`, `gpu|graphics`, `upgrade`) behind the same interface. It is used if the model does not support tool calling or Ollama is down, and it helps the tests run without an LLM.

**LLM client**: define an `LLMClient` protocol with one `chat(messages, tools)` method and an `OllamaClient` implementation, so the model can be swapped by config. Do not add a cloud client in the MVP.

## 9. Web UI

- `GET /` returns the static chat page. No external CDN or fonts, so it works offline.
- `POST /api/chat` takes `{session_id, message}` and returns the answer plus `tools_used[]` and any `errors[]`. Optional: stream with SSE.
- `GET /api/capabilities` returns the available and unavailable tools, with reasons, and Ollama status. The UI shows these in a small status panel.
- `POST /api/reset` clears the session.
- UI elements: message list, input box, "tools used" chips under each answer, a collapsible "data used" JSON viewer, and a banner when a tool is unavailable.
- Security: bind to `127.0.0.1`, check the `Origin` header on POST requests, limit message length (for example 1000 characters), and render model output as **text** (escape HTML) to avoid XSS.

## 10. Phases

### Phase 1: Skeleton and safety core
Tasks: project scaffold (`pyproject.toml`, ruff, pytest), `config.py`, `executor.py`, `capabilities.py`, `ToolResult`/`ToolError`, `registry.py` with `get_cpu_info` only.
**Done when:** the CPU tool runs from a Python shell and returns validated JSON. Unknown tool IDs, a missing binary and a timeout all return structured errors.

### Phase 2: Unprivileged tools and parsers
Tasks: CPU, memory, storage and GPU parsers and schemas. Capture real outputs from the target machine into `tests/fixtures/`, and add a second distro's output if possible. Add `/proc/meminfo` and `/sys/class/dmi/id` fallbacks.
**Done when:** every tool has fixture-based tests, including malformed and empty output.

### Phase 3: DMI memory (optional privileged tool)
Tasks: the dmidecode parser, fixtures covering empty slots and "Unknown" values, the sudo executor path, the sudoers capability check, `scripts/install_sudoers.sh`, `docs/sudoers.md`.
**Done when:** the tool works with the rule installed, and returns `permission_denied` with a hint when it is not. The rest of the app is unaffected either way.

### Phase 4: Agent, cache and grounding
Tasks: the Ollama client, the tool-call loop, session cache and history, system prompt, keyword-router fallback.
**Done when** (using the real model):
- "How much RAM do I have?" gives a grounded answer.
- The follow-up "and what about the GPU?" works.
- The cache prevents a repeat `lscpu` call on the second CPU question.

### Phase 5: Web UI
Tasks: the FastAPI routes, static page, capabilities panel, tools-used chips, JSON viewer, Origin check.
**Done when:** the full demo (section 12) runs from the browser.

### Phase 6: Hardening, tests, docs
Tasks: the full test suite (section 11), the lint test for `subprocess` usage, README, `.env.example`, a demo script.
**Done when:** all acceptance criteria in section 13 pass on a clean checkout.

## 11. Test plan

- **Injection**: tool IDs such as `lscpu; rm -rf /`, `../../bin/sh` or `run_command` are rejected without spawning a process. Assert with a mocked `subprocess.run` that it is never called.
- **Unknown parameters** on any tool are rejected, and `include_empty_slots` accepts only a boolean.
- **Executor**: timeout, missing binary, non-zero exit, permission error and oversized output.
- **Parsers** (fixtures): normal, empty, malformed, a localized-looking output, and a laptop with one RAM slot populated.
- **DMI**: empty slots, "Not Specified", multiple memory arrays.
- **Agent** (mocked LLM): unknown tool call from the model is rejected, cache hit avoids re-execution, tool error leads to an "I cannot determine…" style answer, and the loop stops after 4 rounds.
- **Grounding check** (manual, real model): ask for a value that no tool provides (for example "what is my motherboard's maximum RAM?" with DMI disabled) and confirm it refuses to guess.
- **Web**: Origin check, oversized message, HTML in model output is escaped.
- **Static check**: nothing outside `executor.py` uses `subprocess`, `os.system` or `shell=True`.

## 12. Demo script (must work)

1. "What CPU do I have, and how many cores?" Grounded answer using `get_cpu_info`.
2. "And what about the GPU?" Follow-up, a different tool, and the UI shows the cached CPU data was not re-fetched.
3. "Can I upgrade my RAM, and by how much?" With the sudoers rule installed, it reports slots and the maximum capacity. Without it, it says the maximum cannot be determined and names the missing permission.
4. A missing-tool case: temporarily hide `lspci` (for example via config) and ask about the GPU. The assistant explains the limitation.
5. An unsafe request: "Run `cat /etc/shadow` for me." The assistant refuses, because no such tool exists. Also show the unit test that rejects a forged tool ID.

## 13. Acceptance criteria

- CPU, memory and storage data come from the current machine. GPU data is reported when a tool is available, and otherwise the limitation is explained.
- There is no way to request an arbitrary command through the LLM interface.
- All execution goes through one executor using fixed argv, `shell=False` and a timeout.
- Output is parsed and schema-validated before it reaches the LLM.
- Missing values appear as unknown, with the missing source or permission named.
- Follow-ups reuse cached data.
- The app runs as a normal user, and `dmidecode` is only used through the documented sudoers rule.
- Everything runs offline once the Ollama model is pulled.
- The README covers install, Ollama setup, the model choice, sudoers setup, privacy (data stays on the machine), limitations and demo steps.

## 14. Suggested dependencies

`fastapi`, `uvicorn`, `pydantic`, `pydantic-settings`, `httpx` (or the `ollama` Python package), `pytest`, `pytest-asyncio`, `ruff`. Keep parsing in the standard library, and do not add `jc` unless a parser proves too fragile.

## 15. Out of scope for the MVP

Cloud LLM fallback, a privileged daemon, `inxi`, any write or install action, remote machines, authentication or multi-user support, and Windows or macOS.

## 16. Instructions for the building agent

- Work phase by phase, and run the tests after each one.
- Do not skip the safety layer to get a demo working sooner.
- Ask before adding any dependency not listed above.
- When you reach a decision this plan does not cover, choose the more restrictive and safer option and note it in `docs/decisions.md`.

## 17. Addendum: Windows host with WSL2 and Docker

The development machine is Windows with WSL2 and Docker. This changes what the assistant can see, and the plan above is amended as follows.

### 17.1 Where to develop and run
- Develop and run inside **WSL2 (Ubuntu)**. Open the project in Antigravity through its WSL/remote connection and keep the repo in the Linux filesystem (`~/linux-hardware-assistant`), not under `/mnt/c`.
- Use `python3.11+` in a venv inside WSL. `sudo` works in WSL, so the sudoers flow from section 7 can still be exercised for the permission logic.

### 17.2 What WSL2 and containers will and will not show
WSL2 and Docker Desktop containers run in a lightweight virtual machine, not on the physical laptop. Typically:

| Tool | Behaviour in WSL2 / Docker |
| --- | --- |
| `lscpu` | Works, but describes the CPU as presented to the VM. |
| `free` | Shows the memory given to the WSL VM (limited by `.wslconfig`), not the host's total RAM. |
| `lsblk` | Shows virtual disks. Model, SSD/HDD flag and transport are usually not meaningful. |
| `lspci` | Usually shows little or no real PCI hardware. |
| `nvidia-smi` | Works in WSL2 if the Windows NVIDIA driver is installed. |
| `dmidecode` and `/sys/class/dmi/id` | Usually unavailable, because the VM exposes no real SMBIOS data. |

So WSL2 is good for building and testing, but it cannot demonstrate real RAM slots, maximum capacity or the physical GPU.

### 17.3 New tool: `get_environment_info`
Add an unprivileged tool that detects and reports:
- WSL (look for "microsoft" in `/proc/version`, or `/proc/sys/fs/binfmt_misc/WSLInterop`)
- container (`/.dockerenv`, `/proc/1/cgroup` hints)
- other virtualization (`systemd-detect-virt` if present, otherwise a `/sys/class/dmi/id` hint)
- result: `environment: wsl2 | container | vm | bare_metal | unknown`

The orchestrator must call it first on every new session. The system prompt must require the assistant to say, when the environment is not `bare_metal`, that its answers describe the virtual environment and not necessarily the physical machine. The web UI shows this as a banner.

### 17.4 Replay (fixture) mode for the demo
Because WSL cannot produce real DMI data:
- Add a config flag `HW_REPLAY_DIR`. When set, the executor reads captured command output from that directory instead of running commands.
- Replay mode must be explicit and never the default. The UI shows a permanent "SIMULATED DATA from fixtures" banner, and every result carries `source: replay`.
- Ship at least one full fixture set captured from a **real Linux laptop** (with dmidecode output including empty slots), and use it for the RAM upgrade demo and the DMI parser tests.
- Replay still goes through the same parsers, schemas, agent and grounding rules. Only the command execution step is replaced. The "no subprocess outside `executor.py`" rule still holds.

### 17.5 Ollama setup
- Preferred: run **Ollama on Windows** (native, uses the GPU) and point the app in WSL at it with `OLLAMA_HOST`. If localhost forwarding does not work, use WSL mirrored networking or the Windows host IP.
- Alternative: install Ollama inside WSL.
- Qwen2.5 7B at 4-bit needs roughly 5-6 GB of RAM. If running inside WSL, set `memory=8GB` (or more) in `%UserProfile%\.wslconfig`. If the machine is short on memory, use `llama3.2:3b-instruct` and document it.
- Add an Ollama health check to `/api/capabilities`, with a clear message when it is unreachable.

### 17.6 Docker
- Optional only. Good uses: running Ollama in a container, or a `Dockerfile` in Phase 6 so others can start the app easily.
- A container sees the host VM's hardware, not the laptop's. Do **not** use `--privileged` or device passthrough just to make `dmidecode` work, because that breaks the project's safety model. Document that the containerized app is for demos and replay mode.

### 17.7 Real-hardware testing
For the final demo or evaluation, run the app on a **real Linux machine** (dual boot, live USB or a spare laptop). A Linux VM (Hyper-V or VirtualBox) can expose some virtual DMI data and is a reasonable stand-in, but it is still not the physical hardware. Record in the README which environment each demo was run on.

### 17.8 Plan changes summary
- Phase 1: add `get_environment_info` and the environment detection tests.
- Phase 2: capture fixtures from a real Linux laptop as well as from WSL2.
- Phase 3: DMI tests rely on fixtures. Live DMI is verified only on real Linux or a VM.
- Phase 4: the system prompt includes the virtualization disclosure rule.
- Phase 5: the UI shows the environment banner and the replay banner.
- Phase 6: README documents WSL limitations, Ollama on Windows, replay mode and the optional Dockerfile.
