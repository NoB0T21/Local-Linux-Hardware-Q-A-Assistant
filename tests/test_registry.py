"""Tests for the tool registry and LLM tool definition generation."""

from app.tools.registry import REGISTRY, get_available_registry, get_llm_tool_definitions


def test_phase1_registry_contains_only_expected_tools() -> None:
    assert set(REGISTRY.keys()) == {"get_cpu_info", "get_environment_info"}


def test_llm_tool_definitions_forbid_extra_properties() -> None:
    available = get_available_registry(
        REGISTRY,
        capabilities=None,
    )
    defs = get_llm_tool_definitions(available)
    for tool_def in defs:
        params = tool_def["function"]["parameters"]
        assert params["additionalProperties"] is False
