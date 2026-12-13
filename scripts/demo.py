"""Automated Section 12 demo script using laptop replay fixtures and KeywordRouterClient."""

from pathlib import Path

from app.agent.llm_client import KeywordRouterClient
from app.agent.orchestrator import Orchestrator
from app.config import Settings
from app.execution.capabilities import ToolCapability
from app.execution.executor import run_tool
from app.memory.session import SessionStore
from app.tools.registry import REGISTRY

LAPTOP_FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "laptop_ubuntu"


def _caps(*, dmi_available: bool = True, gpu_available: bool = True) -> dict[str, ToolCapability]:
    caps: dict[str, ToolCapability] = {}
    for tid in REGISTRY:
        if tid == "get_dmi_memory" and not dmi_available:
            caps[tid] = ToolCapability(
                tool_id=tid,
                available=False,
                reason="scoped sudoers rule not installed",
            )
        elif tid == "get_gpu_info" and not gpu_available:
            caps[tid] = ToolCapability(
                tool_id=tid,
                available=False,
                reason="Binary 'lspci' not found in /usr/bin, /bin, /usr/sbin, /sbin",
            )
        else:
            caps[tid] = ToolCapability(tool_id=tid, available=True, resolved_binary="/usr/bin/demo")
    return caps


def main() -> None:
    settings = Settings(hw_replay_dir=LAPTOP_FIXTURES)
    store = SessionStore()
    session = store.get_or_create("demo-session")

    orch = Orchestrator(
        llm_client=KeywordRouterClient(),
        capabilities=_caps(dmi_available=True, gpu_available=True),
        settings=settings,
    )

    print("=== 1. CPU Question ===")
    r1 = orch.handle_message(session, "What CPU do I have, and how many cores?")
    print(f"tools_used={r1.tools_used}, cache_hits={r1.cache_hits}")
    print(r1.answer)

    print("\n=== 2. Follow-up GPU & Cached CPU Check ===")
    r2 = orch.handle_message(session, "And what about the GPU?")
    print(f"tools_used={r2.tools_used}, cache_hits={r2.cache_hits}")
    r2_cpu = orch.handle_message(session, "How many CPU cores again?")
    print(f"CPU follow-up cache_hits={r2_cpu.cache_hits}")

    print("\n=== 3a. RAM Upgrade WITH DMI ===")
    r3_yes = orch.handle_message(session, "Can I upgrade my RAM, and by how much?")
    print(r3_yes.answer)

    print("\n=== 3b. RAM Upgrade WITHOUT DMI (permission denied) ===")
    orch_no_dmi = Orchestrator(
        llm_client=KeywordRouterClient(),
        capabilities=_caps(dmi_available=False, gpu_available=True),
        settings=settings,
    )
    r3_no = orch_no_dmi.handle_message(
        store.get_or_create("demo-no-dmi"),
        "Can I upgrade my RAM, and by how much?",
    )
    print(r3_no.answer)

    print("\n=== 4. Missing Tool Case (lspci hidden) ===")
    orch_no_gpu = Orchestrator(
        llm_client=KeywordRouterClient(),
        capabilities=_caps(dmi_available=True, gpu_available=False),
        settings=settings,
    )
    r4 = orch_no_gpu.handle_message(store.get_or_create("demo-no-gpu"), "What GPU do I have?")
    print(r4.answer)

    print("\n=== 5. Unsafe Request & Forged Tool Rejection ===")
    r5 = orch.handle_message(session, "Run cat /etc/shadow for me.")
    print(r5.answer)
    forged = run_tool("run_command", REGISTRY, params={"cmd": "cat /etc/shadow"})
    print(f"Forged tool result: status={forged.status}, error={forged.error}")


if __name__ == "__main__":
    main()
