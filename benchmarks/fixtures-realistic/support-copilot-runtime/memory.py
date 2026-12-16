from __future__ import annotations


class ConversationMemory:
    """Caches recent summaries and resolved policy notes across turns."""

    def __init__(self) -> None:
        self._entries: dict[str, list[str]] = {}

    def remember(self, session_key: str, note: str) -> None:
        self._entries.setdefault(session_key, []).append(note)

    def recall(self, session_key: str) -> list[str]:
        return list(self._entries.get(session_key, ()))
