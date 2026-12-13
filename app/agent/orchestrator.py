"""Agent orchestrator managing the tool-call loop, session cache, and grounding."""

import json
import re
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, Field

from app.agent.llm_client import (
    KeywordRouterClient,
    LLMClient,
    OllamaClient,
    OllamaUnavailableError,
)
from app.agent.prompts import build_system_prompt
from app.config import Settings, get_settings
from app.execution.capabilities import ToolCapability, discover_capabilities
from app.execution.executor import run_tool
from app.memory.session import SessionState
from app.schemas.common import ErrorKind, Status, ToolError, ToolResult
from app.schemas.environment import EnvironmentInfo
from app.tools.definitions import ToolSpec
from app.tools.registry import REGISTRY, get_available_registry, get_llm_tool_definitions

_REFRESH_RE = re.compile(r"\b(refresh|re-run|rerun|recheck|update cache)\b", re.I)


class AgentReply(BaseModel):
    """Structured response returned by Orchestrator.handle_message()."""

    answer: str
    tools_used: list[str] = Field(default_factory=list)
    cache_hits: list[str] = Field(default_factory=list)
    tool_results: list[ToolResult] = Field(default_factory=list)
    errors: list[ToolError] = Field(default_factory=list)
    environment: EnvironmentInfo | None = None
    used_fallback_router: bool = False


class Orchestrator:
    """Coordinates LLM tool calls, session caching, and safe tool execution."""

    def __init__(
        self,
        *,
        llm_client: LLMClient | None = None,
        registry: Mapping[str, ToolSpec] = REGISTRY,
        capabilities: Mapping[str, ToolCapability] | None = None,
        settings: Settings | None = None,
        fallback_to_router: bool = True,
    ) -> None:
        self.settings = settings or get_settings()
        self.registry = dict(registry)
        self.capabilities = (
            dict(capabilities)
            if capabilities is not None
            else discover_capabilities(self.registry.values())
        )
        self.available_registry = get_available_registry(self.registry, self.capabilities)
        self.tool_definitions = get_llm_tool_definitions(self.available_registry)
        self.llm_client: LLMClient = llm_client or OllamaClient(
            host=self.settings.ollama_host,
            model=self.settings.ollama_model,
        )
        self.fallback_to_router = fallback_to_router

    def _ensure_environment(self, session: SessionState) -> EnvironmentInfo | None:
        """Call get_environment_info first on every new session."""
        cache_key = "get_environment_info:{}"
        cached = session.get_cached(cache_key)
        if cached is None and "get_environment_info" in self.registry:
            cached = run_tool("get_environment_info", self.registry, settings=self.settings)
            session.set_cached(cache_key, cached)
        if cached is not None and isinstance(cached.data, EnvironmentInfo):
            return cached.data
        return None

    def _execute_or_cache(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        session: SessionState,
        *,
        force_refresh: bool,
    ) -> tuple[ToolResult, bool]:
        """Validate tool name, check cache, or execute via safe executor.

        Returns (ToolResult, is_cache_hit).
        """
        if tool_name not in self.registry:
            # Let executor return structured UNKNOWN_TOOL without spawning.
            return run_tool(tool_name, self.registry, settings=self.settings), False

        if tool_name not in self.available_registry:
            cap = self.capabilities.get(tool_name)
            reason = cap.reason if cap and cap.reason else "tool unavailable on this host"
            return (
                ToolResult(
                    tool_id=tool_name,
                    status=Status.UNAVAILABLE,
                    source=self.registry[tool_name].source,
                    error=ToolError(
                        kind=ErrorKind.PERMISSION_DENIED
                        if "sudoers" in reason
                        else ErrorKind.NOT_INSTALLED,
                        message=f"Tool {tool_name!r} is unavailable: {reason}",
                        hint=reason,
                    ),
                ),
                False,
            )

        cache_key = f"{tool_name}:{json.dumps(arguments, sort_keys=True)}"
        if not force_refresh:
            cached = session.get_cached(cache_key)
            if cached is not None:
                return cached, True

        result = run_tool(
            tool_name,
            self.available_registry,
            params=arguments,
            settings=self.settings,
        )
        session.set_cached(cache_key, result)
        return result, False

    def handle_message(
        self,
        session: SessionState,
        user_message: str,
        *,
        refresh: bool = False,
    ) -> AgentReply:
        """Process a user question through the tool-call loop and return a grounded reply."""
        env_info = self._ensure_environment(session)
        force_refresh = refresh or bool(_REFRESH_RE.search(user_message))

        system_prompt = build_system_prompt(
            self.capabilities,
            env_info,
            replay_mode=self.settings.hw_replay_dir is not None,
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            *session.recent_messages(self.settings.max_history_turns),
            {"role": "user", "content": user_message},
        ]

        tools_used: list[str] = []
        cache_hits: list[str] = []
        tool_results: list[ToolResult] = []
        errors: list[ToolError] = []
        used_fallback_router = False
        active_client: LLMClient = self.llm_client

        final_answer = ""

        for _ in range(self.settings.max_tool_rounds):
            try:
                response = active_client.chat(messages, tools=self.tool_definitions)
            except OllamaUnavailableError:
                if not self.fallback_to_router:
                    raise
                active_client = KeywordRouterClient()
                used_fallback_router = True
                response = active_client.chat(messages, tools=self.tool_definitions)

            if not response.tool_calls:
                # Guard against small models skipping tool calls and answering from memory.
                if not tool_results:
                    router_probe = KeywordRouterClient().chat(
                        [{"role": "user", "content": user_message}],
                        tools=self.tool_definitions,
                    )
                    if router_probe.tool_calls:
                        response = router_probe
                if not response.tool_calls:
                    final_answer = response.content.strip()
                    break

            messages.append(
                {
                    "role": "assistant",
                    "content": response.content,
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {"name": tc.name, "arguments": tc.arguments},
                        }
                        for tc in response.tool_calls
                    ],
                }
            )

            for tc in response.tool_calls:
                result, is_hit = self._execute_or_cache(
                    tc.name,
                    tc.arguments,
                    session,
                    force_refresh=force_refresh,
                )
                if tc.name not in tools_used:
                    tools_used.append(tc.name)
                if is_hit and tc.name not in cache_hits:
                    cache_hits.append(tc.name)
                tool_results.append(result)
                if result.error is not None:
                    errors.append(result.error)

                messages.append(
                    {
                        "role": "tool",
                        "name": tc.name,
                        "content": result.model_dump_json(),
                    }
                )
        else:
            # Hit max_tool_rounds without plain text; request final answer with no tools.
            try:
                final_resp = active_client.chat(messages, tools=[])
                final_answer = final_resp.content.strip()
            except OllamaUnavailableError:
                if self.fallback_to_router:
                    used_fallback_router = True
                    final_answer = KeywordRouterClient().chat(messages, tools=[]).content.strip()

        if not final_answer:
            final_answer = (
                "I cannot determine this hardware detail from system data "
                "(no final answer was produced within the tool-call limit)."
            )

        session.add_turn("user", user_message)
        session.add_turn("assistant", final_answer, tools_used=tools_used)

        return AgentReply(
            answer=final_answer,
            tools_used=tools_used,
            cache_hits=cache_hits,
            tool_results=tool_results,
            errors=errors,
            environment=env_info,
            used_fallback_router=used_fallback_router,
        )
