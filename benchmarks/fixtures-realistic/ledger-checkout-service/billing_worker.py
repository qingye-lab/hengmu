from __future__ import annotations

import sqlite3
from typing import Protocol


class PaymentGateway(Protocol):
    def capture(self, order_id: str, amount_cents: int) -> str: ...


class BillingWorker:
    """Processes pending checkout captures and refund credits."""

    def __init__(self, conn: sqlite3.Connection, gateway: PaymentGateway) -> None:
        self._conn = conn
        self._gateway = gateway

    def process_order(self, order_id: str) -> str:
        order = self._conn.execute(
            "SELECT order_id, account_id, amount_cents, status "
            "FROM orders WHERE order_id = ?",
            (order_id,),
        ).fetchone()
        if order is None:
            raise LookupError(f"Unknown order {order_id}")
        gateway_ref = self._gateway.capture(order_id, int(order["amount_cents"]))
        self._conn.execute(
            "UPDATE orders SET status = 'captured' WHERE order_id = ?",
            (order_id,),
        )
        self._conn.commit()
        return gateway_ref

    def apply_promotional_credit(self, account_id: str, bonus_cents: int) -> int:
        row = self._conn.execute(
            "SELECT cents FROM account_balances WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        current = int(row["cents"]) if row is not None else 0
        updated = current + bonus_cents
        self._conn.execute(
            "UPDATE account_balances SET cents = ? WHERE account_id = ?",
            (updated, account_id),
        )
        self._conn.commit()
        return updated
