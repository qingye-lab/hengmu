from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class CachedPrice:
    sku: str
    cents: int
    currency: str


class CatalogReadCache:
    """Process-local SQLite display-price cache refreshed every 5 minutes."""

    def __init__(self, ttl_seconds: int = 300) -> None:
        self._ttl = ttl_seconds
        self._loaded_at = 0.0
        self._conn = sqlite3.connect(":memory:")
        self._conn.execute(
            "CREATE TABLE prices(sku TEXT PRIMARY KEY, cents INTEGER, currency TEXT)"
        )

    def refresh(self, items: list[CachedPrice]) -> None:
        with self._conn:
            self._conn.execute("DELETE FROM prices")
            self._conn.executemany(
                "INSERT INTO prices(sku, cents, currency) VALUES (?, ?, ?)",
                [(item.sku, item.cents, item.currency) for item in items],
            )
        self._loaded_at = time.monotonic()

    def get_display_price(self, sku: str) -> CachedPrice | None:
        if time.monotonic() - self._loaded_at > self._ttl:
            return None
        row = self._conn.execute(
            "SELECT sku, cents, currency FROM prices WHERE sku = ?",
            (sku,),
        ).fetchone()
        if row is None:
            return None
        return CachedPrice(sku=row[0], cents=int(row[1]), currency=row[2])


def validate_checkout_payload(payload: dict[str, object]) -> list[str]:
    """Verbose but cohesive input validation helper for HTTP request forms."""
    errors: list[str] = []
    if not isinstance(payload.get("order_id"), str) or not payload["order_id"]:
        errors.append("order_id must be a non-empty string")
    if not isinstance(payload.get("account_id"), str) or not payload["account_id"]:
        errors.append("account_id must be a non-empty string")
    amount = payload.get("amount_cents")
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        errors.append("amount_cents must be a positive integer")
    currency = payload.get("currency", "USD")
    if currency not in {"USD", "EUR", "GBP", "CNY"}:
        errors.append("currency is unsupported")
    items = payload.get("items")
    if not isinstance(items, list) or not items:
        errors.append("items must be a non-empty list")
    else:
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                errors.append(f"items[{index}] must be an object")
                continue
            sku = item.get("sku")
            qty = item.get("quantity")
            if not isinstance(sku, str) or not sku.strip():
                errors.append(f"items[{index}].sku must be non-empty")
            if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
                errors.append(f"items[{index}].quantity must be positive")
    note = payload.get("note")
    if note is not None and (not isinstance(note, str) or len(note) > 280):
        errors.append("note must be a string up to 280 characters")
    return errors
