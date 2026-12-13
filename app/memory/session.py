"""Session conversation turns and hardware tool-result cache."""

from dataclasses import dataclass, field
from typing import Any

from app.schemas.common import ToolResult


@dataclass
class ChatTurn:
    """Single user or assistant turn in a session."""

    role: str
    content: str
    tools_used: list[str] = field(default_factory=list)


@dataclass
class SessionState:
    """Per-session conversation history and cached hardware tool results."""

    session_id: str
    turns: list[ChatTurn] = field(default_factory=list)
    hardware_cache: dict[str, ToolResult] = field(default_factory=dict)

    def add_turn(self, role: str, content: str, tools_used: list[str] | None = None) -> None:
        self.turns.append(ChatTurn(role=role, content=content, tools_used=tools_used or []))

    def recent_messages(self, max_turns: int = 6) -> list[dict[str, Any]]:
        """Return the last `max_turns` turns formatted as chat messages."""
        if max_turns <= 0:
            return []
        recent = self.turns[-max_turns:]
        return [{"role": t.role, "content": t.content} for t in recent]

    def get_cached(self, cache_key: str) -> ToolResult | None:
        return self.hardware_cache.get(cache_key)

    def set_cached(self, cache_key: str, result: ToolResult) -> None:
        self.hardware_cache[cache_key] = result


class SessionStore:
    """In-memory store of active chat sessions."""

    def __init__(self) -> None:
        self._sessions: dict[str, SessionState] = {}

    def get_or_create(self, session_id: str) -> SessionState:
        if session_id not in self._sessions:
            self._sessions[session_id] = SessionState(session_id=session_id)
        return self._sessions[session_id]

    def reset(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)
