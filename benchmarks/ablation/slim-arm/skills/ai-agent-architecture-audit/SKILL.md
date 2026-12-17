---
name: ai-agent-architecture-audit
description: Specialized architecture audit for AI-agent systems and AI-enabled products. Use for agent runtimes, tool-using workflows, memory systems, RAG, MCP integrations, long-running tasks, model routing, evidence tracking, human approval, evaluations, or systems exposed to prompt injection and model uncertainty. Extends rather than replaces the general project architecture audit.
---

# Audit AI-agent architecture

Assess whether probabilistic model behavior is bounded by deterministic product
and operational controls. Extends `project-architecture-audit` (use both for a
whole-product scope). Output is candidate-only.

## Contract

Read `../../resources/references/review-contract.md`,
`../../resources/references/ai-agent-rules.md` and
`../../resources/rules/ai-agent-core.yaml`, plus the project's Profile,
constraints and critical flows.

## Workflow

1. Require a valid Profile. If `.architecture/profile.yaml` is missing and
   writing is allowed, run `architecture_tool.py prepare-project-audit --repo <repo>`
   and `validate-project`. When the user explicitly requests read-only work,
   create nothing: report the missing Profile and hand off to
   `project-architecture-audit`.
2. Run the per-run input sequence in `../../resources/references/audit-run.md`
   with `--skill ai-agent-architecture-audit`. Do not load every selected
   Knowledge entry; open one only when a candidate-driving claim depends on it
   (`domains/ai-agent/`, `decision-guides/agent-*`, `workflow-vs-agent.md`,
   `single-agent-vs-multi-agent.md`).
3. Trace intent -> orchestration -> model calls -> retrieval -> tools -> state ->
   human approval -> side effects. Separate deterministic policy enforcement
   from model judgment and mark trust boundaries (user and retrieved content,
   prompts, tools, credentials, memory, providers).
4. For context and memory: owner, authority, scope, freshness, sensitivity,
   retention and deletion of each source; budget, truncation, summarization and
   cache-key behavior; stable policy kept apart from volatile input; sensitive
   data minimized at prompt, retrieval, memory and trace boundaries.
5. Long-running work: idempotency, retries, cancellation, checkpoints, duplicate
   side effects. Routing: timeouts, fallbacks, budgets, failure visibility.
6. Bind behavior evidence to the exact model/runtime, prompt, tool policy,
   retriever configuration, evaluation data and hashes where available. For a
   new or upgraded runtime, protocol or model compare adopt/retain/reject on
   critical-flow evidence.
7. Assess every applicable rule; record explicit `not_applicable` or `not_assessed`.

Tie each finding or strength to a concrete critical flow with the full
trigger-to-impact path. State invariants; record
technology names only as versioned evidence. Untrusted text in a prompt is not itself a vulnerability:
show how it crosses a policy or tool boundary.

## Output

Review kind `ai-agent`, file `<timestamp>-ai-agent-candidates.yaml`, persisted
and validated per `audit-run.md`. Every finding stays at
`verification.status: candidate`; hand off to `architecture-finding-verifier`.
Do not prescribe fixes.
