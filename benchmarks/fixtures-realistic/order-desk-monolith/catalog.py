from __future__ import annotations

import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class Product:
    sku: str
    title: str
    price_cents: int


class CatalogModule:
    """Sole owner of the `products` table."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def upsert_product(self, product: Product) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO products(sku, title, price_cents) VALUES (?, ?, ?) "
                "ON CONFLICT(sku) DO UPDATE SET title = excluded.title, "
                "price_cents = excluded.price_cents",
                (product.sku, product.title, product.price_cents),
            )

    def get_product(self, sku: str) -> Product | None:
        row = self._conn.execute(
            "SELECT sku, title, price_cents FROM products WHERE sku = ?",
            (sku,),
        ).fetchone()
        if row is None:
            return None
        return Product(
            sku=str(row["sku"]),
            title=str(row["title"]),
            price_cents=int(row["price_cents"]),
        )
