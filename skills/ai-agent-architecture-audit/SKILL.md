---
name: ai-agent-architecture-audit
description: Specialized architecture audit for AI-agent systems and AI-enabled products. Use for agent runtimes, tool-using workflows, memory systems, RAG, MCP integrations, long-running tasks, model routing, evidence tracking, human approval, evaluations, or systems exposed to prompt injection and model uncertainty. Extends rather than replaces the general project architecture audit.
---

# Audit AI-agent architecture

Assess whether probabilistic model behavior is bounded by deterministic product
and operational controls. Extends `project-architecture-audit` (use both for
whole-product scope). Output is candidate-only.

## Contract

Read `../../resources/references/review-contract.md`,
`../../resources/references/knowledge-contract.md`,
`../../resources/references/ai-agent-rules.md`,
`../../resources/rules/ai-agent-core.yaml`, and
`../../resources/knowledge/manifest.yaml`, plus the Profile, constraints, and
critical flows.

## Workflow

1. **Governance**: Require a valid Profile for persistent audits; if missing and
   persistence is allowed, run `architecture_tool.py prepare-project-audit --repo <repo>`
   and `validate-project <repo>`. When the user explicitly requests read-only
   work, write nothing: infer a provisional AI-agent Profile in memory, state
   the read-only constraint, label findings as candidates, and finish the audit.
2. **Per-run inputs**: Set one stable `<run-id>` under
   `.architecture/reviews/inputs/`; never reuse or overwrite a prior chain:

   ```bash
   T=../../resources/scripts/architecture_tool.py
   F=<repo>/.architecture/reviews/inputs/<run-id>-repository-facts.yaml
   P=<repo>/.architecture/reviews/inputs/<run-id>-profile.yaml
   S=<repo>/.architecture/reviews/inputs/<run-id>-knowledge-selection.yaml
   C=<repo>/.architecture/reviews/inputs/<run-id>-knowledge-context.yaml
   python3 $T inspect-repository --repo <repo> --output $F
   python3 $T build-profile --facts $F --declared <repo>/.architecture/profile.yaml --output $P
   python3 $T select-knowledge --facts $F --profile $P --task "<AI-agent audit request>" --skill ai-agent-architecture-audit --output $S --context-output $C
   python3 $T validate-knowledge-context $C --selection $S --facts $F --profile $P
   ```

   Read validated `$C` only; keep `$S` for scripts, Reviews, and Gates.
   Do not load every selected Markdown entry — open one (hash-checked) only when
   a candidate-driving claim, ambiguity, volatile fact, or trade-off depends on
   it.
3. **Control path and tool boundaries**: Trace intent -> orchestration -> model
   -> retrieval -> tools -> state -> human approval -> side effects. Separate
   deterministic policy from model judgment and mark trust boundaries
   (user/retrieved text, prompts, tools, credentials, memory, providers).
   Explicitly check **both** tool allowlisting by identity/task/scope/arguments
   (`AI.TOOL.001`) **and** deterministic argument/authority validation plus
   declared human confirmation before any important or irreversible
   side-effecting tool runs (`AI.TOOL.002`).
4. **Context, memory, and privacy** (`ai-agent-rules.md`): Inspect context
   source inventory (owner, necessity, authority, scope, freshness, sensitivity,
   retention, disposal), authority/provenance-preserving compression, ordering
   and cache-key invalidation, stable policy separated from volatile input,
   memory tiers/isolation, and independent data minimization across prompt,
   retrieval, memory, and traces.
5. **Durable state and partial-failure recovery**: Trace crash, timeout, retry,
   and cancellation between every pair of side-effecting steps in multi-step
   workflows. Check durable checkpoints/resumption (`AI.STATE.001`), duplicate
   side-effect prevention (`AI.IDEMPOTENCY.001`), **and** explicit
   partial-failure recovery — retry ownership, compensation/rollback after
   committed side effects, and escalation (`AI.RECOVERY.001`). Assess
   checkpoint durability and partial-failure recovery separately.
6. **Routing, evidence, and upgrades**: Inspect timeouts, fallbacks, degraded
   modes, budgets, observability, and human oversight. Bind behavior evidence to
   exact model/runtime, prompt, tool policy/schema, retriever config, context
   treatment, eval data, environment, time, and hashes. Compare new/upgraded
   runtimes, protocols, or models (adopt/retain/reject) against the baseline on
   critical-flow evidence. Record `not_applicable` or `not_assessed` explicitly.

## Precision and non-duplication

Tie each finding or strength to a concrete critical flow with the full
trigger-to-impact path. State invariants and record technology names only as versioned evidence.
Untrusted text in a prompt is not itself a vulnerability — prove how it crosses
a policy, credential, or tool boundary.

Map each proved failure path to the narrowest, most specific directly violated
rule(s) rather than stacking overlapping rules on one defect. On a single
prompt-injection-to-tool-authority path, cite the directly violated injection
and tool rules (`AI.INJECTION.001`, `AI.TOOL.001`, `AI.TOOL.002` as proved); do
**not** also stack generic boundary (`AI.BOUNDARY.001`) or stable/volatile
context separation (`AI.CONTEXT.005`) unless evidence proves a separate,
independent defect (e.g., delegating deterministic policy to model judgment
without injection, or leaking volatile data into a reusable cross-request
prompt cache).

## Output

Write Review 1.2 (`review.kind: ai-agent`) from
`../../resources/templates/review.yaml` to
`.architecture/reviews/<timestamp>-ai-agent-candidates.yaml`, binding facts,
Profile, selection hashes, and critical-flow coverage. Keep every finding at
`verification.status: candidate`; seal and validate:

```bash
python3 $T seal-review --project <repo> --review <review.yaml> --in-place
python3 $T validate-review <review.yaml> --project <repo>
python3 $T validate-coverage --project <repo> --review <review.yaml> --allow-candidates
python3 $T verify-evidence --repo <repo> --review <review.yaml>
```

Hand off to `$architecture-finding-verifier` for confirmation and the final
report. Do not prescribe fixes.
