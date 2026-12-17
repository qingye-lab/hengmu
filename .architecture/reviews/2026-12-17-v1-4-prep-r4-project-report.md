# Architecture Review Report: Hengmu

- **Review ID**: `hengmu-20261217-v1-4-prep-r4-project-verified` (`project` / `verified`)
- **Commit**: `a2209abf479a8eb47cab1289198f39a5fc9bc9bc` | **Performed**: `2026-12-17T02:39:27.214720+00:00`
- **Findings**: raw `0`, confirmed `0`, rejected `0`, needs-evidence `0`

## Executive Summary

The independent V2 agent acting as `architecture-verifier` audited the full diff `ecbc85c..a2209ab`—focusing adversarially on `52fbc64..a2209ab` (cross-platform case-insensitive governance write guards in `write_architecture_brief` and `OSError`/`IsADirectoryError` wrapping across `foundation.py`, `reviews.py`, and `workflows.py`) as well as `calibrated_severity` escalation gating, `stable_finding_key`, `finding.schema.json`, `.architecture/evidence-providers.yaml`, and `benchmarks/ablation/slim-arm-context-manifest.yaml`. All 31 rules (29 assessed, 2 not applicable), all 6 critical flows, and all 13 selected knowledge entries were re-verified directly against commit `a2209abf479a8eb47cab1289198f39a5fc9bc9bc` with zero confirmed defects remaining. The candidate contained zero findings, so there are no confirmed risks or strengths. This review confers no human approval, signature, or release authority.

Independent adversarial probes executed in isolated temporary repositories (93 checks, 0 failures) verified:
- `workflows.write_architecture_brief` case-insensitive and samefile governance protection: refused `.architecture/REVIEWS/injected.md`, `.architecture/EVIDENCE/x.md`, `.architecture/RUNS/x.md`, `.architecture/RULES/x.md`, `.ARCHITECTURE/reviews/y.md`, `.architecture/CONSTRAINTS.MD --force`, `.ARCHITECTURE/constraints.md --force`, `.architecture/CRITICAL-FLOWS.MD --force`, custom profile paths (`docs/CUSTOM-CONSTRAINTS.MD`, `docs/CUSTOM-FLOWS.MD`, `docs/CUSTOM-REVIEWS/injected.md` with `--force`), in-repo directory symlinks (`rev_link`, `arch_link`), `.architecture -> REAL-ARCH` symlink case variants, hardlink aliases to canonical and custom constraints (including `.architecture/brief.md` hardlinked to `constraints.md`), uninitialized-repo mixed-case governance writes, and pure casefold helper parity (`_relative_parts_ci`, `_path_equals_ci`) for case-sensitive filesystems—every case returned CLI exit code 2 with zero traceback and zero target mutation.
- `default_outputs` and symlink boundary: `.architecture/brief.md -> ../README.md` and `.architecture/brief.json -> ../data.json` (plus uppercase and symlink-parent variants, with and without `--force`, and direct `README.md`/`data.json` without `--force`) all exited 2 without mutating target files, while regular `.architecture/brief.md` writes and refreshes without `--force` succeeded.
- `OSError`/`IsADirectoryError` exit-code closure: `.architecture/reviews/nested.yaml/`, `sub-link.yaml -> target_dir`, `dir-verified.yaml/`, and non-UTF-8 `constraints.md` / `gate-policy.yaml` degraded cleanly into `invalid-artifact` unresolved gaps in `brief`; `gate`, `validate-review`, and `fingerprint-artifact` against `dir-verified.yaml/` returned exact CLI exit code 2; `doctor` exited without traceback; `load_yaml(dir)` and `file_sha256(dir)` raised `ArchitectureError`; `.architecture/brief.md/` as a directory and bad parents (`plain_file/out.md`, `link_to_readme/out.md`, parent symlink loops `loop_a/out.md` and `loop_a/sub/out.md`) all returned CLI exit code 2 with zero unhandled traceback.
- Core contracts and redaction: `effective_finding_severity` validates raw severity first before checking `calibrated_severity`; upward `calibrated_severity` escalation fails closed in `gate.py`; `finding.schema.json` remains purely additive; `evidence-providers.yaml` closes `test-results` dependency inputs over `slim-arm/**`, `docs/roadmap.md`, `skills/**`, and manifests; all 110 coverage/critical-flow Git evidence anchors resolve verbatim at `a2209ab`; `validate_repository.py`, `validate-evidence-run --require-passed`, and the 45-test / 43-subtest v1.4 and benchmark suite pass; and both `git diff ecbc85c..a2209ab` and all `r4` governance inputs/evidence contain zero local hostnames or absolute local user/volume path leaks.

The [candidate](2026-12-17-v1-4-prep-r4-project-candidates.yaml) (SHA-256 `91b54b3c45a36993b56420ee38b1ac3ae673a8c84a6016fd29a70e8816d8ce02`), [run profile](inputs/2026-12-17-v1-4-prep-r4-profile.yaml), [facts](inputs/2026-12-17-v1-4-prep-r4-repository-facts.yaml), [selection](inputs/2026-12-17-v1-4-prep-r4-knowledge-selection.yaml), [knowledge context](inputs/2026-12-17-v1-4-prep-r4-knowledge-context.yaml), [decision selection](inputs/2026-12-17-v1-4-prep-r4-decision-knowledge-selection.yaml), [decision context](inputs/2026-12-17-v1-4-prep-r4-decision-knowledge-context.yaml), and [test run](../evidence/test-results-20261217t022701795615z-a2209abf479a.yaml) (SHA-256 `f1325c968f10abeec10c52e9584709ad4c9e6ae9712c6f7525b559e197098f47`) bind the exact `a2209ab` snapshot.

## Confirmed Risks

No confirmed unresolved architecture risks.

<details>
<summary>Machine coverage & provenance (31 rules: 29 assessed, 2 N/A, 0 not assessed)</summary>

| Rule ID | Status | Findings | Evidence count |
| --- | --- | --- | ---: |
| `PROJECT.BOUNDARY.001` | `assessed` | - | 2 |
| `PROJECT.DEPENDENCY.001` | `assessed` | - | 2 |
| `PROJECT.COHESION.001` | `assessed` | - | 2 |
| `PROJECT.FRONTEND.001` | `not_applicable` | - | 0 |
| `PROJECT.DATA.001` | `assessed` | - | 4 |
| `PROJECT.OWNERSHIP.001` | `assessed` | - | 3 |
| `PROJECT.CONTRACT.001` | `assessed` | - | 5 |
| `PROJECT.TRANSACTION.001` | `assessed` | - | 4 |
| `PROJECT.IDEMPOTENCY.001` | `assessed` | - | 3 |
| `PROJECT.RELIABILITY.001` | `assessed` | - | 6 |
| `PROJECT.STATE.001` | `assessed` | - | 3 |
| `PROJECT.SECURITY.001` | `assessed` | - | 5 |
| `PROJECT.PRIVACY.001` | `assessed` | - | 2 |
| `PROJECT.OBSERVABILITY.001` | `assessed` | - | 3 |
| `PROJECT.CONFIG.001` | `assessed` | - | 2 |
| `PROJECT.PERFORMANCE.001` | `assessed` | - | 3 |
| `PROJECT.TEST.001` | `assessed` | - | 4 |
| `PROJECT.DEPLOY.001` | `assessed` | - | 3 |
| `PROJECT.CHANGE.001` | `assessed` | - | 3 |
| `PROJECT.DEBT.001` | `assessed` | - | 2 |
| `PROJECT.DESIGN.001` | `assessed` | - | 2 |
| `PLUGIN.MANIFEST.001` | `assessed` | - | 3 |
| `PLUGIN.AUTHORITY.001` | `assessed` | - | 2 |
| `PLUGIN.ISOLATION.001` | `assessed` | - | 2 |
| `PLUGIN.LIFECYCLE.001` | `assessed` | - | 2 |
| `PLUGIN.SUPPLYCHAIN.001` | `assessed` | - | 2 |
| `TESTPLATFORM.RUN.001` | `assessed` | - | 2 |
| `TESTPLATFORM.ISOLATION.001` | `assessed` | - | 2 |
| `TESTPLATFORM.EVIDENCE.001` | `assessed` | - | 2 |
| `TESTPLATFORM.SCHEDULE.001` | `not_applicable` | - | 0 |
| `TESTPLATFORM.FLAKE.001` | `assessed` | - | 2 |

- Source review file: `2026-12-17-v1-4-prep-r4-project-verified.yaml`
- Profile SHA-256: `46c234494d08ece566600e573eea4b79be31ab692351e7ea2a775e29168a450a`
</details>
