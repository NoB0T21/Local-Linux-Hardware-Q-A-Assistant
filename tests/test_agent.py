"""Tests for Phase 4 agent orchestrator, session cache, prompts, and router fallback."""

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

from app.agent.llm_client import (
    KeywordRouterClient,
    LLMResponse,
    OllamaUnavailableError,
    ToolCallRequest,
)
from app.agent.orchestrator import Orchestrator
from app.agent.prompts import build_system_prompt
from app.config import Settings
from app.execution.capabilities import ToolCapability
from app.memory.session import SessionStore
from app.schemas.common import ErrorKind
from app.schemas.environment import EnvironmentInfo
from app.tools.registry import REGISTRY

LAPTOP_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "laptop_ubuntu"


def _all_available_caps() -> dict[str, ToolCapability]:
    return {
        tid: ToolCapability(tool_id=tid, available=True, resolved_binary="/usr/bin/mock")
        for tid in REGISTRY
    }


class _SequenceLLM:
    """Mocked LLM returning a preconfigured sequence of LLMResponse objects."""

    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        self.calls.append({"messages": messages, "tools": tools})
        if self._responses:
            return self._responses.pop(0)
        return LLMResponse(content="Done.")


class _AlwaysToolCallLLM:
    """Mocked LLM that never stops emitting tool calls (tests max_tool_rounds)."""

    def __init__(self) -> None:
        self.call_count = 0

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        self.call_count += 1
        if tools == []:
            return LLMResponse(content="Final grounded summary after max rounds.")
        return LLMResponse(
            tool_calls=[ToolCallRequest(id=f"c_{self.call_count}", name="get_cpu_info")]
        )


def test_unknown_tool_call_from_model_is_rejected() -> None:
    llm = _SequenceLLM(
        [
            LLMResponse(
                tool_calls=[
                    ToolCallRequest(id="bad_1", name="run_command", arguments={"cmd": "id"})
                ]
            ),
            LLMResponse(content="I cannot determine this hardware detail from system data."),
        ]
    )
    orch = Orchestrator(
        llm_client=llm,
        capabilities=_all_available_caps(),
        settings=Settings(hw_replay_dir=LAPTOP_FIXTURES),
    )
    session = SessionStore().get_or_create("s1")

    with patch("app.execution.executor.subprocess.run") as mock_run:
        reply = orch.handle_message(session, "Run id for me")

    mock_run.assert_not_called()
    assert len(reply.errors) == 1
    assert reply.errors[0].kind == ErrorKind.UNKNOWN_TOOL
    tool_msg = next(m for m in llm.calls[1]["messages"] if m.get("role") == "tool")
    assert json.loads(tool_msg["content"])["error"]["kind"] == "unknown_tool"


def test_cache_hit_avoids_reexecution_and_refresh_bypasses_cache() -> None:
    settings = Settings(hw_replay_dir=LAPTOP_FIXTURES)
    orch = Orchestrator(
        llm_client=KeywordRouterClient(),
        capabilities=_all_available_caps(),
        settings=settings,
    )
    session = SessionStore().get_or_create("s_cache")

    with patch("app.agent.orchestrator.run_tool") as mock_run_tool:
        from app.execution.executor import run_tool as real_run_tool

        mock_run_tool.side_effect = real_run_tool

        reply1 = orch.handle_message(session, "What CPU do I have?")
        assert "get_cpu_info" in reply1.tools_used
        assert reply1.cache_hits == []
        # 1st call: get_environment_info, 2nd call: get_cpu_info
        assert mock_run_tool.call_count == 2

        reply2 = orch.handle_message(session, "How many cores does my CPU have?")
        assert "get_cpu_info" in reply2.cache_hits
        assert mock_run_tool.call_count == 2  # No new tool execution!

        reply3 = orch.handle_message(session, "Please refresh my CPU info")
        assert reply3.cache_hits == []
        assert mock_run_tool.call_count == 3  # Re-executed get_cpu_info


def test_loop_stops_after_4_rounds() -> None:
    llm = _AlwaysToolCallLLM()
    orch = Orchestrator(
        llm_client=llm,
        capabilities=_all_available_caps(),
        settings=Settings(hw_replay_dir=LAPTOP_FIXTURES, max_tool_rounds=4),
    )
    session = SessionStore().get_or_create("s_rounds")

    reply = orch.handle_message(session, "Tell me about my CPU")
    # 4 tool-call rounds + 1 final call with tools=[]
    assert llm.call_count == 5
    assert "Final grounded summary" in reply.answer


def test_tool_error_produces_cannot_determine_answer() -> None:
    caps = _all_available_caps()
    caps["get_dmi_memory"] = ToolCapability(
        tool_id="get_dmi_memory",
        available=False,
        reason="scoped sudoers rule not installed",
    )
    orch = Orchestrator(
        llm_client=KeywordRouterClient(),
        capabilities=caps,
        settings=Settings(hw_replay_dir=LAPTOP_FIXTURES),
    )
    session = SessionStore().get_or_create("s_err")

    reply = orch.handle_message(session, "Can I upgrade my RAM?")
    assert "Observed" in reply.answer
    assert "16.00 GiB" in reply.answer or "16456495104" in reply.answer


def test_ollama_unreachable_falls_back_to_keyword_router() -> None:
    class _BrokenOllama:
        def chat(self, messages, tools=None):
            raise OllamaUnavailableError("connection refused")

    orch = Orchestrator(
        llm_client=_BrokenOllama(),
        capabilities=_all_available_caps(),
        settings=Settings(hw_replay_dir=LAPTOP_FIXTURES),
        fallback_to_router=True,
    )
    session = SessionStore().get_or_create("s_fallback")

    reply = orch.handle_message(session, "What CPU do I have?")
    assert reply.used_fallback_router is True
    assert "12th Gen Intel(R) Core(TM) i7-12700H" in reply.answer


def test_system_prompt_includes_unavailable_tools_and_virtualization_disclosure() -> None:
    caps = _all_available_caps()
    caps["get_dmi_memory"] = ToolCapability(
        tool_id="get_dmi_memory",
        available=False,
        reason="scoped sudoers rule not installed",
    )
    env = EnvironmentInfo(environment="wsl2", signals=["/proc/version contains 'microsoft'"])

    prompt = build_system_prompt(caps, env, replay_mode=True)
    assert "get_dmi_memory: scoped sudoers rule not installed" in prompt
    assert "wsl2" in prompt
    assert "virtual/container environment" in prompt
    assert "REPLAY MODE NOTICE" in prompt


def test_environment_info_called_first_on_new_session() -> None:
    orch = Orchestrator(
        llm_client=KeywordRouterClient(),
        capabilities=_all_available_caps(),
        settings=Settings(hw_replay_dir=LAPTOP_FIXTURES),
    )
    session = SessionStore().get_or_create("s_env")

    reply = orch.handle_message(session, "What CPU do I have?")
    assert reply.environment is not None
    assert "get_environment_info:{}" in session.hardware_cache


def test_zero_tool_hallucination_guard_forces_matching_tool() -> None:
    """If an LLM skips calling an available tool, orchestrator executes it first."""
    llm = _SequenceLLM(
        [
            # Round 1: LLM skips calling get_block_devices and tries to hallucinate
            LLMResponse(content="Observed: /dev/fake 999 GB"),
            # Round 2: after tool result is injected, LLM answers from real JSON
            LLMResponse(content="Observed: Samsung SSD 980 PRO 500GB (nvme0n1)."),
        ]
    )
    orch = Orchestrator(
        llm_client=llm,
        capabilities=_all_available_caps(),
        settings=Settings(hw_replay_dir=LAPTOP_FIXTURES),
    )
    session = SessionStore().get_or_create("s_guard")

    reply = orch.handle_message(session, "What storage drives do I have?")
    assert "get_block_devices" in reply.tools_used
    assert "Samsung SSD 980 PRO" in reply.answer
