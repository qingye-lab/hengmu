---
name: architecture-solution-advisor
description: Compare, design, specify, or constrain an architecture for a verified remediation Review or an approved Design Brief. Use for open or constrained target architecture, technology and pattern selection, ADR-like decisions, trade-off analysis, and bounded technology-evolution assessment. Required, preferred, and prohibited constraints are challenged inputs; they are not proof. Produce a decision and target architecture, never an implementation plan or code change.
---

# Advise an architecture solution

Produce the least-complex target architecture that satisfies the evidence,
quality scenarios, accountable constraints and operating reality, as a
**proposed** decision. Never an implementation plan or code change; acceptance
is a separate authority transition.

## Contract

Read `../../resources/references/review-contract.md`,
`../../resources/references/solution-decision-contract.md`,
`references/decision-artifact-workflow.md`, and the Profile, constraints and
critical flows. Choose exactly one source mode:

- **Remediation:** a verified Review; include only confirmed unresolved Findings.
- **Legacy open Greenfield:** approved Design Brief 1.0 -> Decision 1.3.
- **Current Greenfield:** approved Design Brief 1.1, `open` or `constrained` ->
  Decision 1.4. The Brief is the design question, not proof. Never fabricate a
  Review or Finding list.

Stop when remediation has no confirmed unresolved Finding, Greenfield has no
approved Brief or measurable scenario, or no decision owner exists. Do not
invent scale, budget, team capability, compliance or migration requirements.

## Constraints are inputs to challenge

Record each constraint's kind, disposition, target, scope, authority, rationale
and review trigger. `required`: challenge for conflict, authority, feasibility
and hidden consequences; generate only variants complying with surviving ones,
and stop on conflict rather than weakening. `preferred`: weighted, may lose to
quality, safety, cost or compatibility. `prohibited`: hard-eliminate with the
exact reason. Keep fact, inference, assumption and unknown apart; a "must" in
prose or a detected dependency is not an observed fact.

## Compare and decide

Create a decision-specific Knowledge selection (see the workflow reference) and
bind IDs, versions and SHA-256. Read a selected entry in full only when the
decision depends on it, typically `decision-guides/`, then `architecture-styles/`,
`patterns/`, `technology-profiles/`, `anti-patterns/` and `case-studies/` for the
options in play. Restate measurable quality scenarios (source, stimulus,
environment, response, measure). Compare at least keep-current/smallest local
fix, the smallest compatible structural improvement, and a materially viable
alternative if evidence supports one, on fit, quality, team, runtime burden,
compatibility, migration/rollback, operations, cost, reversibility and
lock-in. Reject microservices, durable workflow, event sourcing, offline-first
or multi-agent designs unless their independent invariant is evidenced. Say why
each rejected option loses.

## Technology evolution: a narrow lens, not trend recommendations

Only when the user explicitly asks about an emerging technology, upgrade or
replacement, and a valid source exists. Require a measured gap,
current official evidence for volatile claims, compatibility, migration,
operational and team fit, lock-in, rollback, bounded shadow or pilot evidence (or an explicit
keep-current disposition) and measurable revisit triggers. Novelty, popularity,
vendor claims and benchmarks are not project fit; never pin versions from memory.

## Output

Decision YAML plus companion Markdown under the review directory, status
`proposed`, validated with `validate-decision` per the workflow reference.
Decision 1.4 includes a target architecture: runtime and deployment units,
data ownership, interfaces, trust boundaries, per-critical-flow bindings,
operations, one assessment per constraint, and the exact Knowledge snapshot.
Greenfield keeps `problem.finding_ids` empty.
