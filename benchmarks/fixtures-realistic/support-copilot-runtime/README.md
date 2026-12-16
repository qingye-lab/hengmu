# Support Copilot Runtime

Multi-tenant customer-support assistant that looks up FAQ documents and helps
support agents issue refunds on eligible orders.

## Operating Context

- Serves multiple enterprise tenants inside one shared application process.
- Refunds above $50 require explicit human supervisor approval verified by the
  backend approval service.
- FAQ lookups are read-only and served by a single tool-using model loop.
