# Accepted Decision: Release Hengmu 1.4.0

**Status: `accepted` (`ADR-HENGMU-V1-4-0-RELEASE-2026-12-003`; decided at `2026-12-17T07:21:18.309113+00:00` by `architecture-owner` upon passing three-pass independent cross-model V2 verification by `architecture-verifier` at `d924709`; supersedes `ADR-HENGMU-V1-4-SYNTHESIS-2026-12-002`).**

- **Decision YAML**: [`2026-12-17-v1-4-0-release-r6-architecture-decision.yaml`](2026-12-17-v1-4-0-release-r6-architecture-decision.yaml) (`ADR-HENGMU-V1-4-0-RELEASE-2026-12-003`)
- **Verified Source Review**: [`2026-12-17-v1-4-0-release-r6-project-verified.yaml`](2026-12-17-v1-4-0-release-r6-project-verified.yaml) (`hengmu-20261217-v1-4-0-release-r6-project-verified`, SHA-256 `5581da84096cc2c51925f78306867345ab9c2280e64e1b3af43482434f8203e3`, 0 confirmed defects across 31 rules and 6 critical flows)
- **Verification Report**: [`2026-12-17-v1-4-0-release-r6-project-report.md`](2026-12-17-v1-4-0-release-r6-project-report.md)
- **Reviewed Commit**: `d924709b31ca0adf28b080ef54e672aaf702131c`
- **Deterministic Test Evidence**: `.architecture/evidence/test-results-20261217t071122135236z-d924709b31ca.yaml` (SHA-256 `7b6d728aeb1f4c20772feca587671793388c07412e33896f3562ff1c9ba37369`, 316 tests / 208 subtests / 524 JUnit cases passed)
- **Decision Knowledge Selection**: `.architecture/reviews/inputs/2026-12-17-v1-4-0-release-r6-decision-knowledge-selection.yaml` (SHA-256 `83e6fa66e8e1324c5072be2aa01153783c3b2c6e15042b0ee4cbb75f824e5dd3`)

## Summary of Accepted v1.4.0 Release Scope

1. **Merged `main` baseline & backward-compatible v1.4 contracts**: integrates PR #53 (`4968ce0`) via merge commit with `stable_finding_key`, optional `calibrated_severity` fail-closed escalation gating, read-only `architecture_tool.py brief` export, `-37.0%` synthesized Skills, dual-model 180+18 trial benchmark evidence, and canonical multi-adapter provenance.
2. **Cross-platform Python 3.11–3.14 & Windows hardening (`a97d061`..`d924709`)**: fixes `ruff` formatting, Windows CRLF drift (`tests/test_p0_trust_kernel.py`), Windows directory symlinks (`tests/test_v14_roadmap_and_brief_prep.py`), Python 3.11/3.12 symlink-loop `RuntimeError` handling across `foundation.py`, `control_plane.py`, `gate.py`, `reviews.py`, and `workflows.py`, exception ordering (`except ArchitectureError` ahead of `(OSError, RuntimeError)`), and unresolvable `~user` path expansion.
3. **Aligned 1.4.0 identity & package compatibility**: aligns `.codex-plugin/plugin.json`, `plugin.json`, `TOOL_VERSION`, `resources/selector-source.json` (anchored to `a97d061`, 0 drifted inputs), `CHANGELOG.md`, `docs/roadmap.md`, `README*`, and reproducible 1.4.0 archives (`51daca32...` / `25286ca6...`) verified with isolated Codex CLI 0.178.0 installation in `docs/compatibility-evidence/2026-12-17-hengmu-1.4.0.md`.

## Verification & Release Path

- Three-pass independent cross-model V2 verification (`claude-sonnet-5-5`) closed all surfaced defects across Python 3.11–3.14, confirming 0 code defects, 86% runtime branch coverage, 95% PR changed-line coverage vs `origin/main`, and exact archive SHA-256 parity.
- Merge PR into `main` using a **Merge Commit** (never squash/rebase), push annotated tag `v1.4.0` to run the 8-lane hosted CI matrix and prepare the exact six-asset draft with GitHub provenance and SPDX attestations, and publish immutably via `scripts/publish_release.py publish`.
