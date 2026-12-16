# Order Desk Application

Single-deployable web application owned by a two-engineer product team.

## Operating Context

- Team size: 2 full-stack engineers sharing one deployment pipeline and one
  on-call rotation.
- Traffic: peak 800 requests/minute across 4,000 daily active accounts.
- Persistence: one PostgreSQL/SQLite-compatible relational database with strict
  module ownership (`catalog` owns `products`, `orders` owns `orders` and
  `order_outbox`).
- External fulfillment notifications are persisted into `order_outbox` in the
  same transaction as order creation and dispatched with a unique idempotency
  key.
