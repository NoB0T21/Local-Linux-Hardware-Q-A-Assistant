# Local Linux Hardware Q&A Assistant

A local, offline-capable assistant that answers questions about the real hardware of the Linux machine it runs on, backed by an allow-listed tool registry, a single safe subprocess executor, Pydantic validation, and local Ollama tool calling.

## Architecture & Safety Model

- **Allow-listed tool registry** (`app/tools/registry.py`): The LLM only selects tool IDs from a fixed registry. Arbitrary commands or free-text arguments are rejected before any process is spawned.
- **Single safe executor** (`app/execution/executor.py`): The **only** module permitted to import `subprocess` (enforced by `tests/test_lint_subprocess.py`). Every command runs with a fixed `argv`, `shell=False`, `LC_ALL=C`, a timeout (`TOOL_TIMEOUT_S`, default `5s`), and a stdout byte cap (`MAX_OUTPUT_BYTES`, default `1 MiB`).
- **Trusted binary discovery** (`app/execution/capabilities.py`): Executables are resolved strictly within `("/usr/bin", "/bin", "/usr/sbin", "/sbin")`; `PATH` is never trusted.
- **Grounded answers** (`app/agent/prompts.py`, `app/agent/orchestrator.py`): Raw output is parsed into Pydantic models before reaching the LLM. Answers are structured as **Observed**, **Calculated**, and **Unknown**.
- **Privacy**: All hardware inspection, inference (via local Ollama), and web serving (`127.0.0.1`) stay on your machine. No cloud APIs are used.

## Installation (Linux / WSL2 Ubuntu)

Requires Python 3.11+.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

Start the web UI (bound to `127.0.0.1:8000`):

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Then open http://127.0.0.1:8000 in your browser.

## Ollama Setup & Model Choice

- **Default model**: `qwen2.5:7b-instruct` (strong tool-calling accuracy; requires ~5–6 GB RAM at 4-bit).
- **Fallback model**: `llama3.2:3b-instruct` (lighter option for memory-constrained machines; configure via `OLLAMA_MODEL=llama3.2:3b-instruct`).
- **Offline fallback**: If Ollama is unreachable, the assistant automatically falls back to `KeywordRouterClient` so hardware queries still return grounded **Observed / Calculated / Unknown** answers.

Pull the model once while online:

```bash
ollama pull qwen2.5:7b-instruct
```

### WSL2 + Ollama on Windows

If you run Ollama natively on Windows (recommended for GPU acceleration), point the app in WSL2 at it:

```bash
export OLLAMA_HOST=http://127.0.0.1:11434
```

If localhost forwarding does not work in your WSL2 setup, enable WSL mirrored networking or use the Windows host IP. If running Ollama inside WSL2, ensure `%UserProfile%\.wslconfig` allocates enough RAM (e.g. `memory=8GB`).

## Optional Privileged Tool: `dmidecode` (Sudoers Setup)

The app **never** runs as `root` and **never** modifies `/etc/sudoers`. RAM slot counts and motherboard maximum capacity require `dmidecode`, which is optional.

1. Print the scoped rule for your user (this script does not install anything):

   ```bash
   bash scripts/install_sudoers.sh
   ```

2. Create `/etc/sudoers.d/hw-assistant` with the single printed line:

   ```sudoers
   <username> ALL=(root) NOPASSWD: /usr/sbin/dmidecode -t memory
   ```

3. Set permissions and validate syntax with `visudo`:

   ```bash
   sudo chmod 0440 /etc/sudoers.d/hw-assistant
   sudo visudo -cf /etc/sudoers.d/hw-assistant
   ```

The rule permits **only** `/usr/sbin/dmidecode -t memory`. Without it, `get_dmi_memory` returns `permission_denied` with the hint `"scoped sudoers rule not installed"`, and the assistant states that RAM upgrade capacity cannot be determined without DMI data. See [docs/sudoers.md](docs/sudoers.md).

## Limitations & WSL2 / Container Behaviour

- Inside **WSL2** or **Docker**, `lscpu`, `free`, `lsblk`, and `lspci` reflect the lightweight VM rather than the physical laptop, and `dmidecode` / `/sys/class/dmi/id` are typically unavailable.
- The assistant runs `get_environment_info` at the start of every session and displays a banner and prompt disclosure whenever the environment is not `bare_metal`.

## Replay (Fixture) Mode

To demonstrate full hardware + DMI RAM-slot output on WSL2 or in a container, set `HW_REPLAY_DIR` to a captured fixture directory:

```bash
HW_REPLAY_DIR=tests/fixtures/laptop_ubuntu uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Replay mode is explicit and never the default. Every result carries `source="replay"` and the UI displays a permanent **SIMULATED DATA from fixtures** banner.

## Optional Docker Usage

A non-root `Dockerfile` is included for demos and replay mode. Do **not** run the container with `--privileged` or device passthrough.

```bash
docker build -t hw-assistant .
docker run --rm -p 127.0.0.1:8000:8000 -e HW_REPLAY_DIR=/app/tests/fixtures/laptop_ubuntu hw-assistant
```

## Demo Steps & Verification

Run the automated test suite and static `subprocess` lint check:

```bash
ruff check .
pytest -v
```

Run the Section 12 demo script (exercises CPU, cached follow-up GPU, RAM upgrade with/without DMI, missing `lspci`, and forged `run_command` rejection):

```bash
python scripts/demo.py
```

### Environments Verified

- **Unit, lint, Web API, and Section 12 demo suite**: `python:3.11-slim` Linux container on Windows/WSL2 (`76 passed` in pytest, `ruff check .` clean).
- **Live WSL2 container inspection**: `get_cpu_info` (`AMD Ryzen 5 5500`, 12 logical CPUs) and `get_environment_info` (`wsl2`).
- **DMI / RAM-slot & hybrid GPU scenarios**: verified via captured real-laptop fixtures in `tests/fixtures/laptop_ubuntu/` (live `dmidecode` requires bare-metal Linux or a VM with SMBIOS).
