---
name: project-architecture-audit
description: Evidence-backed, persistent architecture audit and profile setup for one repository. Use when initializing `.architecture`, onboarding to a codebase, reviewing architecture health, preparing a refactor, investigating structural debt, or assessing module boundaries, ownership, contracts, resilience, security, observability, tests, deployment, and over-design. Automatically initializes missing project governance unless the user explicitly requests read-only work. Produces candidate findings for independent verification, not confirmed conclusions, fixes, or remediation plans.
---

# Audit one project

Produce evidence-backed **candidate** findings and strengths for one repository,
judged against its own Profile and constraints. Do not confirm your own
candidates, change production code, or recommend fixes; `architecture-finding-verifier`
confirms, and `architecture-remediation-planner` runs only after an accepted decision.

## Persistence

An explicit request to run this Skill is a persistent audit: initialize a
missing `.architecture/` and reuse an existing one without overwriting. Use
Advisory mode only when the user asks for read-only work or the checkout is not
writable: write no artifacts, run no Gate, label output as candidates, and cite
the write constraint (not a missing `.architecture/`) as the reason.

## Contract

Read `../../resources/references/review-contract.md`,
`../../resources/references/project-rules.md` and
`../../resources/rules/project-core.yaml`. `.architecture/profile.yaml`,
`constraints.md` and `critical-flows.md` are declared intent, not proof.
Consult `../../resources/references/profile-guide.md` only when filling or
changing a Profile or selecting Rule Packs.

## Workflow

1. Prepare (creates the control plane when missing, validates when present):

   ```bash
   python3 ../../resources/scripts/architecture_tool.py prepare-project-audit --repo <repo>
   python3 ../../resources/scripts/architecture_tool.py validate-project <repo>
   ```

   After first initialization, replace provisional owners, constraints and
   critical flows where repository evidence supports it; keep unknowns explicit.
   Use `init-project` only when the user supplies explicit initialization values.
2. Run the per-run input sequence in `../../resources/references/audit-run.md`
   with `--skill project-architecture-audit`.
3. Record commit, dirty-tree state and scope. Missing or inaccessible evidence
   is `not_assessed`, never a pass. Redact secrets and personal data.
4. Trace every declared critical flow end to end (modules, dependencies, data
   owners, trust boundaries, deployment, telemetry, tests); prefer runtime
   paths and ownership over directory names.
5. Assess every machine rule in each Profile `rule_packs` entry, including
   repository-local packs in `.architecture/rules/`, and any specialist audit
   listed in `required_reviews`; never substitute a generic rule for a specialist one.
6. For a repeat audit on a clean committed tree, `plan-review-execution
   --project <repo> --review <prior-verified-review> --base-commit <commit> --scope .`
   gives a deterministic reassessment list. Prior coverage is context only;
   fall back to a full audit when the tree is dirty or scope exclusions remain.

## Candidates

Each candidate names the violated or protected invariant and cites a current
path with line or symbol and a concrete observation, the affected flow and
owning boundary, impact, confidence, and the strongest benign counter-evidence.
Separate fact, inference and unknown; record the evidence level (E1-E5),
fingerprint, Rule Pack version, applicability and selected Knowledge. File size,
import count, a singleton, SQLite, a framework or a directory name are leads, not
findings. Leave `verification.status: candidate` and drop claims below the
evidence threshold.

Knowledge, only when a decision depends on it: `anti-patterns/`,
`foundations/`, and the matching `domains/<pack>/` entry named in the context.

## Output

Persist and validate per `audit-run.md`. Lead the handoff with the architecture
shape and label all findings candidates; include strengths, risks by
provisional severity, affected flows and ownership, per-rule coverage,
hotspots, open evidence questions, commit/scope and limitations. No remediation.
