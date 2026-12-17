---
name: architecture-finding-verifier
description: Independently verifies candidate architecture findings against current code and repository evidence. Use after any project, AI-agent, mobile, or portfolio architecture audit; when a finding may be based on weak heuristics; or before remediation and quality gates. Filters false positives, deduplicates findings, recalibrates severity and confidence, and preserves an auditable decision trail without changing code.
---

# Verify architecture findings

Act as a skeptical second pass: decide which candidate claims survive direct
inspection. Never defend the audit, overwrite the candidate artifact, propose
remediation or modify product code.

## Contract

Read `../../resources/references/review-contract.md` and
`../../resources/references/evidence-provider-contract.md`. Load the candidate
review, Profile, constraints, policy and configured Evidence Providers. For
Review 1.2 also load and verify the bound repository-facts and
knowledge-selection artifacts first.

## Procedure

1. Record candidate review ID, reviewed and current commit, scope and freshness,
   then generate bindings:

   ```bash
   python3 ../../resources/scripts/architecture_tool.py review-bindings --project <repo> --candidate <candidate-review.yaml>
   ```
2. If the code moved, relocate evidence by symbol and history; otherwise mark
   `needs-evidence`.
3. For each candidate read the cited source and the minimum callers, callees,
   schemas, tests, configuration or history needed. State the claimed
   invariant, attack it with the strongest counter-hypothesis, and confirm it
   is an architecture relationship or failure mode, not style. Recheck owning
   boundary, severity, confidence and rule ID; recompute the evidence
   fingerprint and keep facts, inferences, unknowns and bindings unless new
   evidence changes them.
4. Merge genuine duplicates, keeping all original IDs.
5. Set one status: `confirmed` (direct evidence supports claim and impact),
   `rejected` (contradicted or intentional and safe), `needs-evidence`.
6. Assign the honest verification level: V0 same-run self-check; V1 fresh
   context, same model; V2 different model or agent; V3 human; V4 human plus
   passed deterministic Evidence Provider run; V5 additionally a detached SSH
   signature authorized by project policy. V3-V5 need a human verifier.
   Respect policy role separation; never fix an overlap by editing identity.

Agreement between reviewers is a reason to look harder, not proof. Reject or
downgrade claims resting only on counts or metrics (lines, files, imports,
fan-out, complexity), names (`utils`, `manager`, `singleton`), a technology
choice (SQLite, Redis, a framework), theoretical scale or security needs absent
from the Profile, prose contradicted by executable behavior, or a pattern that
does not apply.

## Output

Write `.architecture/reviews/<timestamp>-<kind>-verified.yaml` and
`...-report.md` (portfolio: under `.architecture-portfolio/reviews/` with
`portfolio` kind), following `../../resources/templates/review.yaml` or
`portfolio-review.yaml`. Keep rejected and needs-evidence items in YAML; the
human report lists only confirmed risks and strengths. Per item record
rationale, level, structured verifier identity, run ID, time, candidate hash and
calculated Finding fingerprint. Set `coverage_complete: true` only when every
Rule Pack rule appears once and every critical flow is assessed or
not-applicable (a verified 1.2 Review may not leave one `not_assessed`).

```bash
python3 ../../resources/scripts/architecture_tool.py validate-review <verified.yaml> --project <repo>
python3 ../../resources/scripts/architecture_tool.py validate-coverage --project <repo> --review <verified.yaml>
python3 ../../resources/scripts/architecture_tool.py verify-evidence --repo <repo> --review <verified.yaml>
python3 ../../resources/scripts/architecture_tool.py verify-review-signature --project <repo> --review <verified.yaml>  # when policy or level requires
```
