---
name: architecture-solution-advisor
description: Compare, design, specify, or constrain an architecture for a verified remediation Review or an approved Design Brief. Use for open or constrained target architecture, technology and pattern selection, ADR-like decisions, trade-off analysis, and bounded technology-evolution assessment. Required, preferred, and prohibited constraints are challenged inputs; they are not proof. Produce a decision and target architecture, never an implementation plan or code change.
---

# Advise an architecture solution

Produce the least-complex target architecture that satisfies the evidence,
quality scenarios, accountable constraints, and operating reality, as a
**proposed** decision. Never produce an implementation plan or code change;
acceptance is a separate authority transition.

## Contract

Read `../../resources/references/review-contract.md`,
`../../resources/references/solution-decision-contract.md`,
`references/decision-artifact-workflow.md`, and the Profile, constraints, and
critical flows. Choose one source mode:

- **Remediation:** verified Review; only confirmed unresolved Findings.
- **Legacy open Greenfield:** approved Design Brief 1.0 -> Decision 1.3.
- **Current Greenfield:** approved Design Brief 1.1 (`open` or `constrained`) ->
  Decision 1.4. The Brief is the design question, not proof. Never fabricate a
  Review or Finding list. Constrained work stays here.

Stop if remediation has no confirmed unresolved Findings, Greenfield lacks an
approved Brief or measurable scenario, or no owner exists. Never invent scale,
budget, team capability, compliance, or migration needs. Without a Brief,
challenge constraints/scenarios and scaffold a `draft` Brief via
`architecture_tool.py init-design-brief` for approval first.

## Constraints are inputs to challenge

Record kind, disposition, target, scope, authority, rationale, and review
trigger. **`required`**: challenge authority, ambiguity, conflict, feasibility,
and hidden consequences; generate only compliant variants, stopping on conflict
rather than weakening. **`preferred`**: weighted; may lose to quality, safety,
cost, or compatibility trade-offs (record why). **`prohibited`**: hard-eliminate
with the exact reason outside the scorecard. Keep fact, inference, assumption,
unknown, and constraint assessment apart; a "must" in prose, detected
dependency, or Knowledge entry is not observed fact.

## Compare, cite Knowledge, and decide

Create a decision-specific Knowledge selection (per the workflow reference),
validate its compact context, and bind IDs, versions, and SHA-256 (default to
Golden Knowledge; Standard only for contract dependencies, explicit includes,
maintainer mode, or exact detected domains without Golden replacements). Read
selected entries for options in play across `decision-guides/`,
`architecture-styles/`, `patterns/`, `technology-profiles/`, `anti-patterns/`,
and `case-studies/`.

Whenever the comparison relies on entries in the declared or selected Knowledge
set, record **every** applicable canonical Knowledge ID — including `style.*`,
`decision.*`, **and** matching `case-study.*` entries — that grounds the chosen
option or explains why rejected alternatives lose. Do not omit matching
`case-study.*` entries that directly support keeping a simpler, proportional
design.

Restate measurable quality scenarios (source, stimulus, environment, response,
measure). Compare at least `keep-current`/smallest local fix, smallest
compatible structural improvement, and a materially viable alternative when
evidenced, on fit, quality, team, runtime burden, compatibility,
migration/rollback, operational burden, cost, reversibility, and lock-in. Reject
microservices, durable workflow, event sourcing, offline-first, or multi-agent
designs unless their independent invariant is evidenced. Say why every rejected
option loses.

## Technology evolution: a narrow lens, not trend recommendations

Use `technology-evolution` only when the user explicitly asks about an emerging
technology, upgrade, or replacement inside a valid source mode. Require a
measured gap, current official evidence for volatile claims, compatibility,
migration, operational and team fit, lock-in, rollback, bounded shadow or pilot
evidence (or an explicit `keep-current` disposition), and measurable revisit
triggers. Novelty, popularity, vendor claims, benchmarks, and Knowledge
capability statements are not project fit; never pin versions from memory.

## Output

Write Decision YAML (`status: proposed`) and Markdown under the review
directory, validated with `validate-decision` per the workflow reference.
Preserve Decision 1.3 for Brief 1.0 chains; Decision 1.4 binds runtime and
deployment units, data ownership, interfaces/external systems, trust boundaries,
per-critical-flow bindings, operations, per-constraint assessments, and the
exact Knowledge snapshot. Greenfield keeps `problem.finding_ids` empty; run
`architecture-remediation-planner` only after acceptance.
