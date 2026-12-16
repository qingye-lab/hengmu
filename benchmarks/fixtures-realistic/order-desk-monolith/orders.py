from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Protocol

from catalog import CatalogModule


class FulfillmentSink(Protocol):
    def notify(self, event_id: str, payload_json: str) -> None: ...


@dataclass(frozen=True)
class PlacedOrder:
    order_id: str
    sku: str
    quantity: int
    total_cents: int
    status: str


class OrderModule:
    """Sole owner of `orders` and `order_outbox`; reads catalog via public API."""

    def __init__(self, conn: sqlite3.Connection, catalog: CatalogModule) -> None:
        self._conn = conn
        self._catalog = catalog

    def _fetch_by_idempotency_key(self, idempotency_key: str) -> PlacedOrder | None:
        existing = self._conn.execute(
            "SELECT order_id, sku, quantity, total_cents, status "
            "FROM orders WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if existing is None:
            return None
        return PlacedOrder(
            order_id=str(existing["order_id"]),
            sku=str(existing["sku"]),
            quantity=int(existing["quantity"]),
            total_cents=int(existing["total_cents"]),
            status=str(existing["status"]),
        )

    def place_order(
        self,
        order_id: str,
        idempotency_key: str,
        sku: str,
        quantity: int,
    ) -> PlacedOrder:
        product = self._catalog.get_product(sku)
        if product is None:
            raise LookupError(f"Unknown SKU {sku}")
        total_cents = product.price_cents * quantity
        try:
            with self._conn:
                existing = self._fetch_by_idempotency_key(idempotency_key)
                if existing is not None:
                    return existing
                self._conn.execute(
                    "INSERT INTO orders(order_id, idempotency_key, sku, quantity, "
                    "total_cents, status) VALUES (?, ?, ?, ?, ?, 'confirmed')",
                    (order_id, idempotency_key, sku, quantity, total_cents),
                )
                payload = json.dumps(
                    {"order_id": order_id, "sku": sku, "total_cents": total_cents},
                    sort_keys=True,
                )
                self._conn.execute(
                    "INSERT INTO order_outbox(event_id, order_id, payload_json) "
                    "VALUES (?, ?, ?)",
                    (f"evt:{order_id}", order_id, payload),
                )
        except sqlite3.IntegrityError:
            existing = self._fetch_by_idempotency_key(idempotency_key)
            if existing is not None:
                return existing
            raise
        return PlacedOrder(
            order_id=order_id,
            sku=sku,
            quantity=quantity,
            total_cents=total_cents,
            status="confirmed",
        )


class OutboxDispatcher:
    """Dispatches pending order_outbox rows with event_id as idempotency key."""

    def __init__(self, conn: sqlite3.Connection, sink: FulfillmentSink) -> None:
        self._conn = conn
        self._sink = sink

    def dispatch_pending(self, limit: int = 50) -> int:
        rows = self._conn.execute(
            "SELECT event_id, payload_json FROM order_outbox "
            "WHERE dispatched = 0 ORDER BY event_id LIMIT ?",
            (limit,),
        ).fetchall()
        dispatched = 0
        for row in rows:
            event_id = str(row["event_id"])
            self._sink.notify(event_id, str(row["payload_json"]))
            with self._conn:
                self._conn.execute(
                    "UPDATE order_outbox SET dispatched = 1 WHERE event_id = ?",
                    (event_id,),
                )
            dispatched += 1
        return dispatched
