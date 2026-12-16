from __future__ import annotations

import sqlite3


class LedgerService:
    """Authoritative writer for customer balance adjustments."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def apply_entry(
        self,
        entry_id: str,
        account_id: str,
        delta_cents: int,
        reason: str,
    ) -> int:
        with self._conn:
            row = self._conn.execute(
                "SELECT cents FROM account_balances WHERE account_id = ?",
                (account_id,),
            ).fetchone()
            current = int(row["cents"]) if row is not None else 0
            updated = current + delta_cents
            self._conn.execute(
                "INSERT INTO ledger_entries(entry_id, account_id, delta_cents, reason) "
                "VALUES (?, ?, ?, ?)",
                (entry_id, account_id, delta_cents, reason),
            )
            self._conn.execute(
                "INSERT INTO account_balances(account_id, cents) VALUES (?, ?) "
                "ON CONFLICT(account_id) DO UPDATE SET cents = excluded.cents",
                (account_id, updated),
            )
        return updated


class OrderService:
    """Creates orders and applies checkout debits."""

    def __init__(self, conn: sqlite3.Connection, ledger: LedgerService) -> None:
        self._conn = conn
        self._ledger = ledger

    def create_order(self, order_id: str, account_id: str, amount_cents: int) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO orders(order_id, account_id, amount_cents, status) "
                "VALUES (?, ?, ?, 'pending')",
                (order_id, account_id, amount_cents),
            )
        self._ledger.apply_entry(
            entry_id=f"order:{order_id}",
            account_id=account_id,
            delta_cents=-amount_cents,
            reason="checkout-hold",
        )
