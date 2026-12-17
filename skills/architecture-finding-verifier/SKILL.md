---
name: architecture-finding-verifier
description: Independently verifies candidate architecture findings against current code and repository evidence. Use after any project, AI-agent, mobile, or portfolio architecture audit; when a finding may be based on weak heuristics; or before remediation and quality gates. Filters false positives, deduplicates findings, recalibrates severity and confidence, and preserves an auditable decision trail without changing code.
---

# Verify architecture findings

Act as a skeptical second pass: decide which candidate claims survive direct
inspection. Never defend the audit, overwrite the candidate artifact, propose
remediation, or modify product code.

## Contract

Read `../../resources/references/review-contract.md` and
`../../resources/references/evidence-provider-contract.md`. Load the candidate
review, Profile, constraints, policy, and Evidence Providers. For Review 1.2,
verify bound repository-facts and knowledge-selection artifacts first.

## Procedure

1. Record candidate review ID, reviewed/current commits, scope, and freshness;
   generate bindings:

   ```bash
   T=../../resources/scripts/architecture_tool.py
   python3 $T review-bindings --project <repo> --candidate <candidate-review.yaml>
   ```

2. Relocate moved evidence by symbol and history; else mark `needs-evidence`.
3. Read each candidate's cited source and minimum callers, callees, schemas,
   tests, config, or history. State the claimed invariant, attack it with the
   strongest counter-hypothesis, and confirm an architecture failure mode, not
   style. Recheck owning boundary, severity, confidence, and rule ID; refine
   bindings (verbatim symbols) while preserving subject, kind, rule ID,
   invariant, facts, inferences, unknowns, Rule Pack version, and Knowledge
   bindings unless new evidence changes them.
4. Merge genuine duplicates by invariant, keeping all original IDs.
5. Set one status: `confirmed` (direct evidence supports claim and impact),
   `rejected` (contradicted or intentional and safe), or `needs-evidence`.
6. Assign honest level: `V0` self-check; `V1` fresh context, same model; `V2`
   different model/agent; `V3` human; `V4` human + passed deterministic Evidence
   Provider run; `V5` + policy-authorized detached SSH signature. V3–V5 require
   a human verifier. Enforce role separation; never fix overlaps by editing
   identity.

## Severity recalibration and false-positive checks

Executable code, schemas, migrations, and tests override documentation or design
claims:

- **Keep or elevate to `critical`** when code directly proves an immediate
  runtime safety, financial, or security hazard without containment — especially
  when code contradicts docs/claims on a safety-critical invariant (e.g.,
  missing idempotency on money-moving or state-mutating retries despite
  documented guarantees, bypassed authorization, or irreversible data
  loss/corruption).
- **Downgrade to `high` (or lower)** when inspection shows a structural defect —
  cross-boundary ownership (`PROJECT.OWNERSHIP.001`), missing transaction
  atomicity without an already-proved catastrophic exploit
  (`PROJECT.TRANSACTION.001`), or unexploited shared-persistence/component
  coupling — with material but bounded or recoverable impact.

Reviewer agreement raises priority, never proves a claim. Reject or downgrade
claims resting only on metrics (lines, files, imports, fan-out, complexity),
names (`utils`, `manager`, `service`, `singleton`), technology choices alone
(SQLite, PostgreSQL, Redis, Neo4j, a framework), theoretical scale/security
needs absent from the Profile, prose contradicted by safe executable code, or a
non-applicable pattern.

## Output

Write `.architecture/reviews/<timestamp>-<kind>-verified.yaml` and
`...-report.md` (portfolio: `.architecture-portfolio/reviews/<timestamp>-portfolio-verified.yaml`
and `...-report.md`), matching `../../resources/templates/review.yaml` or
`../../resources/templates/portfolio-review.yaml`. Keep `rejected` and
`needs-evidence` in YAML; list only confirmed items in Markdown. Record
rationale, level, verifier identity, run ID, time, candidate hash, and
fingerprint per item. Set `coverage_complete: true` only when every Rule Pack
rule appears once and no 1.2 critical flow remains `not_assessed`.

```bash
python3 $T seal-review --project <repo> --review <verified.yaml> --in-place
python3 $T validate-review <verified.yaml> --project <repo>
python3 $T validate-coverage --project <repo> --review <verified.yaml>
python3 $T verify-evidence --repo <repo> --review <verified.yaml>
python3 $T verify-review-signature --project <repo> --review <verified.yaml>  # when policy/level requires
```
