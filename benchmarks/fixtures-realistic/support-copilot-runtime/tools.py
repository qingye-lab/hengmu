from __future__ import annotations

from typing import Protocol


class BillingGateway(Protocol):
    def issue_refund(self, order_id: str, amount_cents: int) -> str: ...


class SupportTools:
    """Callable tool adapters exposed to the copilot orchestrator."""

    def __init__(self, gateway: BillingGateway, faq: dict[str, str]) -> None:
        self._gateway = gateway
        self._faq = faq

    def lookup_faq(self, topic: str) -> str:
        return self._faq.get(topic.lower(), "No FAQ article found.")

    def refund_order(
        self,
        order_id: str,
        amount_cents: int,
        supervisor_approved: bool = False,
    ) -> dict[str, object]:
        if amount_cents > 5000 and not supervisor_approved:
            return {"status": "blocked", "reason": "supervisor approval required"}
        ref = self._gateway.issue_refund(order_id, amount_cents)
        return {"status": "refunded", "gateway_ref": ref}
