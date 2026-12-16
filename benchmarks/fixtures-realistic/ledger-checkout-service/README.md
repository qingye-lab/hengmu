# Ledger Checkout Service

Single-team checkout and settlement backend deployed as one web process plus one
background billing worker sharing a relational database.

## Operating Context

- Team size: 3 backend engineers, 1 shared on-call rotation.
- Peak load: 120 checkouts/minute.
- Local SQLite read cache (`catalog_cache.py`) refreshes product display prices
  every 5 minutes from the authoritative catalog table and never writes orders
  or account balances.

## Declared Architecture Invariants

- All customer account balance mutations flow exclusively through
  `LedgerService.apply_entry()` inside a single database transaction.
- Payment capture requests are idempotent across worker retries.
