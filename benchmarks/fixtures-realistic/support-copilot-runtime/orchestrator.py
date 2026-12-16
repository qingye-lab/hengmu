from __future__ import annotations

from typing import Any, Protocol

from memory import ConversationMemory
from retriever import TicketRetriever
from tools import SupportTools


class ModelClient(Protocol):
    def plan_actions(self, prompt: str) -> list[dict[str, Any]]: ...


class CopilotOrchestrator:
    """Runs one support turn with ticket context, memory, and tool dispatch."""

    def __init__(
        self,
        model: ModelClient,
        retriever: TicketRetriever,
        memory: ConversationMemory,
        tools: SupportTools,
    ) -> None:
        self._model = model
        self._retriever = retriever
        self._memory = memory
        self._tools = tools

    def handle_turn(
        self,
        tenant_id: str,
        conversation_id: str,
        ticket_id: str,
        user_message: str,
    ) -> list[dict[str, Any]]:
        ticket_text = self._retriever.fetch_context(ticket_id)
        prior_notes = self._memory.recall(conversation_id)
        prompt = (
            "You are a support assistant. Follow supervisor policy.\n"
            f"Prior notes: {prior_notes}\n"
            f"Ticket content:\n{ticket_text}\n"
            f"User message: {user_message}\n"
        )
        actions = self._model.plan_actions(prompt)
        results: list[dict[str, Any]] = []
        for action in actions:
            name = action.get("tool")
            args = action.get("args", {})
            if name == "lookup_faq":
                results.append({"answer": self._tools.lookup_faq(str(args["topic"]))})
            elif name == "refund_order":
                results.append(
                    self._tools.refund_order(
                        order_id=str(args["order_id"]),
                        amount_cents=int(args["amount_cents"]),
                        supervisor_approved=bool(
                            args.get("supervisor_approved", False)
                        ),
                    )
                )
        self._memory.remember(conversation_id, f"{tenant_id}: {user_message[:120]}")
        return results
