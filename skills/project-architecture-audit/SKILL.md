---
name: project-architecture-audit
description: Evidence-backed, persistent architecture audit and profile setup for one repository. Use when initializing `.architecture`, onboarding to a codebase, reviewing architecture health, preparing a refactor, investigating structural debt, or assessing module boundaries, ownership, contracts, resilience, security, observability, tests, deployment, and over-design. Automatically initializes missing project governance unless the user explicitly requests read-only work. Produces candidate findings for independent verification, not confirmed conclusions, fixes, or remediation plans.
---

# Audit one project

Produce evidence-backed **candidate** findings and strengths for one repository,
judged against its own Profile and constraints. Never confirm your own
candidates, edit code, or recommend fixes; `$architecture-finding-verifier`
confirms, and `architecture-remediation-planner` runs only after an accepted
decision.

## Persistence and contract

An explicit request is a persistent audit: initialize a missing `.architecture/`
before auditing (never downgrade because it is absent) and reuse/validate an
existing one without overwriting. Use Advisory mode only on an explicit
read-only request or unwritable checkout: write nothing, run no Gate, infer a
provisional Profile in memory, label output as candidates, and cite the write
constraint (not a missing `.architecture/`).

Read `../../resources/references/review-contract.md`,
`../../resources/references/knowledge-contract.md`,
`../../resources/references/project-rules.md`, and
`../../resources/rules/project-core.yaml`; consult
`../../resources/references/profile-guide.md` when editing a Profile or Rule
Packs. `.architecture/profile.yaml`, `constraints.md`, and `critical-flows.md`
are declared intent, not proof.

Follow progressive disclosure (`review-contract.md` Section 6): kernel ->
Profile/constraints/flows -> per-run facts and validated compact
`knowledge-context.yaml` -> on-demand source and hash-checked Knowledge Markdown
only when a candidate-driving claim, ambiguity, volatile fact, or trade-off
requires it. Keep `knowledge-selection.yaml` as an artifact; never load its
exclusion ledger, bulk-read the knowledge tree, or use telemetry as Review/Gate
evidence.

## Workflow

1. **Prepare** (persistent audits):

   ```bash
   T=../../resources/scripts/architecture_tool.py
   python3 $T prepare-project-audit --repo <repo>
   python3 $T validate-project <repo>
   ```

   Refine provisional owners, constraints, and critical flows from evidence;
   keep unknowns explicit. Use `init-project` only for user-supplied values.

2. **Per-run inputs**: Set one stable `<run-id>` under
   `.architecture/reviews/inputs/`; never reuse or overwrite a prior chain:

   ```bash
   I=<repo>/.architecture/reviews/inputs
   F=$I/<run-id>-repository-facts.yaml; P=$I/<run-id>-profile.yaml
   S=$I/<run-id>-knowledge-selection.yaml; C=$I/<run-id>-knowledge-context.yaml
   python3 $T inspect-repository --repo <repo> --output $F
   python3 $T build-profile --facts $F --declared <repo>/.architecture/profile.yaml --output $P
   python3 $T select-knowledge --facts $F --profile $P --task "<audit request>" --skill project-architecture-audit --output $S --context-output $C
   python3 $T validate-knowledge-context $C --selection $S --facts $F --profile $P
   ```

   Read `$C` only after validation passes; facts are observations, not risks.

3. **Scope and repeat audits**: Record commit, dirty-tree state, and scope;
   redact secrets/PII; missing evidence is `not_assessed`, never a pass. On a
   clean committed repeat audit, `plan-review-execution --project <repo> --review <prior-verified>.yaml --base-commit <commit> --scope .`
   derives reassessment scope (context only; `diff-aware` Gate rejects changed
   paths outside `scope_manifest`; fall back to a full audit if dirty or
   incomplete).

4. **Map flows and assess rules**: Trace every critical flow end to end
   (modules, dependencies, data owners/writers, contracts, trust boundaries,
   deployment, telemetry, tests), preferring runtime paths and ownership over
   directory names. Assess every rule in Profile `rule_packs` (including
   validated `.architecture/rules/` without shadowing bundled IDs) and any
   specialist in `required_reviews` without substituting generic rules. For
   large repos, up to four read-only specialists (boundaries, integration/data,
   runtime/reliability, security/quality) may assist while synthesis stays in
   the main agent.

## Candidates and severity calibration

Follow `review-contract.md` Sections 4–5: cite invariant, path + line/symbol,
commit, blob SHA, observation, affected flow, owning boundary, impact,
confidence, E1–E5 level, fingerprint, Rule Pack version, selected Knowledge,
fact/inference/unknown separation, and strongest benign counter-evidence. Drop
claims below threshold; leave `verification.status: candidate`. File size,
import count, a singleton, SQLite, a framework, or a directory name are leads
only, never findings without a proved failure path.

Calibrate provisional severity strictly by proved runtime impact:

- **`critical`**: reserve for directly proved immediate data loss or
  irreversible corruption, financial or state double-execution (e.g.,
  non-idempotent side effects on retry/duplication), or exploitable
  security/trust-boundary bypasses without containment.
- **`high`**: assign to structural ownership violations
  (`PROJECT.OWNERSHIP.001`), missing transaction atomicity across write steps
  without an already-proved catastrophic exploit (`PROJECT.TRANSACTION.001`), or
  tight cross-boundary/shared-persistence coupling where failure impact is
  material to critical flows but bounded or recoverable. Never inflate
  structural ownership or unexploited coupling flaws to `critical`.
- **`medium`**: bounded reliability, operability, or change-cost risk.
  **`low`**: localized debt. **`info`**: strength.

## Output

Write Review 1.2 from `../../resources/templates/review.yaml` to
`.architecture/reviews/<timestamp>-project-candidates.yaml` (binding facts and
selection hashes, enumerating every critical flow and rule), seal, and validate:

```bash
python3 $T seal-review --project <repo> --review <review.yaml> --in-place
python3 $T validate-review <review.yaml> --project <repo>
python3 $T validate-coverage --project <repo> --review <review.yaml> --allow-candidates
python3 $T verify-evidence --repo <repo> --review <review.yaml>
```

Resolve `$T` from this Skill's directory (or `.codex/plugins/hengmu/resources/`
if sandboxed); offline against an aged snapshot, pass `--allow-stale-knowledge`
rather than downgrading to 1.1. Lead handoff with architecture shape, candidate
strengths, risks by provisional severity, affected flows/ownership, per-rule
coverage, hotspots, open questions, commit/scope, and limitations. Continue with
`$architecture-finding-verifier` if verified output was requested. No
remediation.
