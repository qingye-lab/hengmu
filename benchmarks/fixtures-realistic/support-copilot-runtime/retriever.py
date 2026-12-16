from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TicketDocument:
    ticket_id: str
    tenant_id: str
    body: str


class TicketRetriever:
    """Loads customer-submitted ticket text and attachments for context."""

    def __init__(self, store: dict[str, TicketDocument]) -> None:
        self._store = store

    def fetch_context(self, ticket_id: str) -> str:
        doc = self._store.get(ticket_id)
        if doc is None:
            return ""
        return f"[TICKET {doc.ticket_id}]\n{doc.body}"
