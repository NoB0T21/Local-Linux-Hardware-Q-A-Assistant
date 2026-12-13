"""LLM client protocol, Ollama HTTP client, and deterministic keyword-router fallback."""

import json
import re
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, Field

_GIB = 1024**3


class ToolCallRequest(BaseModel):
    """Normalized tool call requested by an LLM or router."""

    id: str = "call_0"
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class LLMResponse(BaseModel):
    """Normalized response from an LLMClient.chat() call."""

    content: str = ""
    tool_calls: list[ToolCallRequest] = Field(default_factory=list)


class LLMClient(Protocol):
    """Protocol for swappable local LLM or deterministic router backends."""

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        """Send chat messages and optional tool schemas, returning an LLMResponse."""
        ...


class OllamaUnavailableError(RuntimeError):
    """Raised when Ollama is unreachable or returns an invalid HTTP response."""


class OllamaClient:
    """Local Ollama /api/chat client using httpx."""

    def __init__(
        self,
        host: str = "http://127.0.0.1:11434",
        model: str = "qwen2.5:7b-instruct",
        timeout_s: float = 60.0,
    ) -> None:
        self.host = host.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s

    def health_check(self) -> tuple[bool, str | None]:
        """Check whether Ollama is reachable at /api/tags and the model is available."""
        try:
            resp = httpx.get(f"{self.host}/api/tags", timeout=3.0)
            resp.raise_for_status()
            data = resp.json()
            models = {
                m.get("name", "")
                for m in (data.get("models") or [])
                if isinstance(m, dict)
            }
            if models and self.model not in models and f"{self.model}:latest" not in models:
                return False, f"Model {self.model!r} not pulled in Ollama (found: {sorted(models)})"
            return True, None
        except httpx.HTTPError as exc:
            return False, f"Ollama unreachable at {self.host}: {exc}"

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": 0},
        }
        if tools:
            payload["tools"] = tools

        try:
            resp = httpx.post(
                f"{self.host}/api/chat",
                json=payload,
                timeout=self.timeout_s,
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise OllamaUnavailableError(f"Ollama request failed: {exc}") from exc

        body = resp.json()
        message = body.get("message") or {}
        content = message.get("content") or ""
        raw_calls = message.get("tool_calls") or []

        parsed_calls: list[ToolCallRequest] = []
        for idx, call in enumerate(raw_calls):
            fn = call.get("function") or {}
            name = fn.get("name") or ""
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            if not isinstance(args, dict):
                args = {}
            parsed_calls.append(
                ToolCallRequest(
                    id=str(call.get("id") or f"call_{idx}"),
                    name=name,
                    arguments=args,
                )
            )

        return LLMResponse(content=content, tool_calls=parsed_calls)


_KEYWORD_RULES: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = (
    (re.compile(r"\b(cpu|processor|core|cores|thread|threads)\b", re.I), ("get_cpu_info",)),
    (re.compile(r"\b(ram|memory|swap)\b", re.I), ("get_memory_summary",)),
    (re.compile(r"\b(disk|storage|ssd|hdd|nvme|drive|mount)\b", re.I), ("get_block_devices",)),
    (re.compile(r"\b(gpu|graphics|vram|nvidia|display)\b", re.I), ("get_gpu_info",)),
    (
        re.compile(r"\b(upgrade|slot|slots|dimm|maximum ram|max ram)\b", re.I),
        ("get_dmi_memory", "get_memory_summary", "get_system_dmi_info"),
    ),
    (re.compile(r"\b(motherboard|board|bios|vendor|chassis)\b", re.I), ("get_system_dmi_info",)),
)


def _format_gib(num_bytes: int) -> str:
    return f"{num_bytes / _GIB:.2f} GiB ({num_bytes} / {_GIB})"


class KeywordRouterClient:
    """Deterministic keyword-router fallback implementing the LLMClient protocol."""

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        available_names = {
            t["function"]["name"]
            for t in (tools or [])
            if isinstance(t, dict) and isinstance(t.get("function"), dict)
        }

        # Find the latest user message and any tool results collected after it.
        last_user_idx = -1
        for idx, msg in enumerate(messages):
            if msg.get("role") == "user":
                last_user_idx = idx

        user_text = messages[last_user_idx].get("content", "") if last_user_idx >= 0 else ""
        tool_msgs = [
            msg for msg in messages[last_user_idx + 1 :] if msg.get("role") == "tool"
        ]

        if not tool_msgs:
            selected: list[str] = []
            for pattern, tool_ids in _KEYWORD_RULES:
                if pattern.search(user_text):
                    for tid in tool_ids:
                        if tid not in selected and (not available_names or tid in available_names):
                            selected.append(tid)

            if selected:
                return LLMResponse(
                    tool_calls=[
                        ToolCallRequest(id=f"router_{i}", name=tid, arguments={})
                        for i, tid in enumerate(selected)
                    ]
                )

            system_text = messages[0].get("content", "") if messages else ""
            unavailable_notes = self._matching_unavailable_from_system(user_text, system_text)
            unk_lines = "\n".join(unavailable_notes) if unavailable_notes else (
                "- I cannot determine this hardware detail from system data "
                "(no matching allow-listed tool for the request)."
            )
            return LLMResponse(
                content=(
                    "**Observed**\n- No matching available hardware tool for this question.\n\n"
                    "**Calculated**\n- None.\n\n"
                    f"**Unknown**\n{unk_lines}"
                )
            )

        system_text = messages[0].get("content", "") if messages else ""
        return LLMResponse(content=self._summarize_tool_results(tool_msgs, user_text, system_text))

    def _matching_unavailable_from_system(
        self,
        user_text: str,
        system_text: str,
    ) -> list[str]:
        wanted: set[str] = set()
        for pattern, tool_ids in _KEYWORD_RULES:
            if pattern.search(user_text):
                wanted.update(tool_ids)
        notes: list[str] = []
        for line in system_text.splitlines():
            stripped = line.strip()
            if not stripped.startswith("- "):
                continue
            for tid in wanted:
                if stripped.startswith(f"- {tid}:"):
                    notes.append(
                        f"- `{tid}`: I cannot determine this hardware detail from system data — "
                        f"{stripped[2:]}"
                    )
        return notes

    def _summarize_tool_results(
        self,
        tool_msgs: list[dict[str, Any]],
        user_text: str = "",
        system_text: str = "",
    ) -> str:
        observed: list[str] = []
        calculated: list[str] = []
        unknown: list[str] = self._matching_unavailable_from_system(user_text, system_text)

        for msg in tool_msgs:
            try:
                payload = json.loads(msg.get("content", "{}"))
            except json.JSONDecodeError:
                continue

            tool_id = payload.get("tool_id", "unknown")
            status = payload.get("status")
            data = payload.get("data")
            error = payload.get("error")

            if status != "ok" or data is None:
                reason = (error or {}).get("message") or "tool unavailable"
                hint = (error or {}).get("hint")
                hint_suffix = f" ({hint})" if hint else ""
                unknown.append(
                    f"- `{tool_id}`: I cannot determine this hardware detail from system data — "
                    f"{reason}{hint_suffix}."
                )
                continue

            if tool_id == "get_cpu_info":
                observed.append(
                    f"- CPU: {data.get('model_name') or 'Unknown'} "
                    f"({data.get('architecture') or 'Unknown'}), "
                    f"cores/socket={data.get('cores_per_socket')}, "
                    f"logical CPUs={data.get('total_logical_cpus')}."
                )
            elif tool_id == "get_memory_summary":
                total = data.get("total_bytes")
                avail = data.get("available_bytes")
                observed.append(
                    f"- Memory ({payload.get('source')}): total={total} bytes, "
                    f"available={avail} bytes, swap_total={data.get('swap_total_bytes')} bytes."
                )
                if isinstance(total, int):
                    calculated.append(f"- Total RAM: {_format_gib(total)}")
                if isinstance(avail, int):
                    calculated.append(f"- Available RAM: {_format_gib(avail)}")
            elif tool_id == "get_block_devices":
                for dev in data.get("devices", []):
                    size_b = dev.get("size_bytes")
                    observed.append(
                        f"- Disk `{dev.get('name')}`: model={dev.get('model')}, "
                        f"size={size_b} bytes, is_ssd={dev.get('is_ssd')}, "
                        f"transport={dev.get('transport')}."
                    )
                    if isinstance(size_b, int):
                        calculated.append(f"- `{dev.get('name')}`: {_format_gib(size_b)}")
            elif tool_id == "get_gpu_info":
                devs = data.get("devices", [])
                if not devs:
                    unknown.append("- `get_gpu_info`: No GPU devices reported.")
                for dev in devs:
                    observed.append(
                        f"- GPU: {dev.get('vendor') or ''} {dev.get('model') or 'Unknown'} "
                        f"(VRAM={dev.get('vram_mib')} MiB, driver={dev.get('driver_version')})."
                    )
            elif tool_id == "get_dmi_memory":
                max_cap = data.get("max_capacity_bytes")
                observed.append(
                    f"- DMI Memory: slots_total={data.get('slots_total')}, "
                    f"populated={data.get('slots_populated')}, empty={data.get('slots_empty')}, "
                    f"max_capacity={max_cap} bytes."
                )
                if isinstance(max_cap, int):
                    calculated.append(f"- Max RAM capacity: {_format_gib(max_cap)}")
                else:
                    unknown.append(
                        "- Maximum RAM capacity is Unknown/Not Specified in DMI data."
                    )
            elif tool_id == "get_system_dmi_info":
                observed.append(
                    f"- System DMI: vendor={data.get('sys_vendor')}, "
                    f"product={data.get('product_name')}, bios={data.get('bios_version')}."
                )

        obs_txt = "\n".join(observed) if observed else "- None."
        calc_txt = "\n".join(calculated) if calculated else "- None."
        unk_txt = "\n".join(unknown) if unknown else "- None."
        return f"**Observed**\n{obs_txt}\n\n**Calculated**\n{calc_txt}\n\n**Unknown**\n{unk_txt}"
