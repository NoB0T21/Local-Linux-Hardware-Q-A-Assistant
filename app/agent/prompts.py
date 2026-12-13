"""System prompt and grounding rules for the hardware Q&A assistant."""

from collections.abc import Mapping

from app.execution.capabilities import ToolCapability
from app.schemas.environment import EnvironmentInfo


def build_system_prompt(
    capabilities: Mapping[str, ToolCapability],
    env_info: EnvironmentInfo | None = None,
    *,
    replay_mode: bool = False,
) -> str:
    """Construct the grounded system prompt with unavailable tools and env disclosure."""
    unavailable_lines = [
        f"- {cap.tool_id}: {cap.reason or 'unavailable'}"
        for cap in capabilities.values()
        if not cap.available
    ]
    unavailable_section = (
        "\n".join(unavailable_lines) if unavailable_lines else "- None (all tools available)"
    )

    env_section = ""
    if env_info is not None and env_info.environment != "bare_metal":
        env_section = (
            f"\nENVIRONMENT NOTICE: The current environment is '{env_info.environment}'. "
            "You MUST explicitly disclose in your answer that these hardware details describe "
            "the virtual/container environment and not necessarily the physical host machine.\n"
        )

    replay_section = ""
    if replay_mode:
        replay_section = (
            "\nREPLAY MODE NOTICE: Tool outputs are loaded from simulated replay fixtures "
            "(source='replay'), not live host hardware.\n"
        )

    return f"""You are a Local Linux Hardware Q&A Assistant.
You must answer hardware questions strictly and exclusively from the validated JSON
returned by the allow-listed tools.

GROUNDING RULES:
1. Answer ONLY from the provided tool JSON. Never invent, extrapolate, or use prior
   knowledge about a model's specs.
2. If a requested fact is missing from the tool JSON, say: "I cannot determine this
   hardware detail from system data" and name the missing tool, binary, or permission.
3. Never guess RAM slot counts, maximum motherboard RAM, or empty slots from installed
   RAM or incomplete data. If `get_dmi_memory` is unavailable, explicitly state that
   RAM upgrade capacity cannot be determined without DMI data.
4. Structure every answer with clear sections:
   - **Observed**: facts directly present in the tool JSON.
   - **Calculated**: any derived values (e.g. GiB conversions), showing the arithmetic.
   - **Unknown**: facts that could not be determined, with the reason.
5. Convert byte counts to GiB for readability (1 GiB = 1,073,741,824 bytes) while
   keeping the exact byte values available.
6. Never output shell commands for the user to run, except pointing to the README's
   scoped sudoers setup when `dmidecode` (`get_dmi_memory`) is unavailable.

UNAVAILABLE TOOLS ON THIS HOST:
{unavailable_section}
{env_section}{replay_section}""".strip()
