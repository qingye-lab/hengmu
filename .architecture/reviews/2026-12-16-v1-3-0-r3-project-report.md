# Architecture Review Report: Hengmu

- **Review ID**: `hengmu-20261216-v1-3-0-r3-project-verified` (`project` / `verified`)
- **Commit**: `e711ee241f69d5367f3a33e574a48c5afc896afd` | **Performed**: `2026-12-16T16:32:42.827605+00:00`
- **Findings**: raw `0`, confirmed `0`, rejected `0`, needs-evidence `0`

## Executive Summary

The independent V2 agent acting as `architecture-verifier` audited the full diff `c029bbf..e711ee2` across runtime hot-path optimizations and CI workflow deduplication. In an initial adversarial pass on `e2d7801`, the verifier reproduced two blocking defects: (1) an uncaught `TypeError` in `gate.completed_required_reviews` when sorting mixed offset-aware and offset-naive `performed_at` values prior to schema validation, and (2) `foundation.git_blobs_bytes` batch header misparsing (`len(parts) < 3`), uncaught `ValueError` on non-integer tokens, and `\n` query injection into `git cat-file --batch`. Both defects were fixed in `e711ee2` and verified resolved by re-running the full adversarial probe suite. No confirmed defect remains in the inspected code or workflows. The candidate contained zero findings, so there are no confirmed risks or strengths. This review confers no human approval, signature, or release authority.

Independent probes against `e711ee2` verified:
- `foundation.py` (`SAFE_YAML_LOADER`, `_YAML_PARSE_CACHE`, `_VALIDATED_FILE_CACHE`): deep-copy mutation safety, content-hash invalidation on forced same-mtime overwrites, rejection without caching for invalid YAML/non-mappings/non-string keys/invalid schemas, facade patch bypass, and exact `CSafeLoader` == `SafeLoader` parity across all repository YAML files.
- `foundation.py` (`git_blobs_bytes`): empty blobs, binary payloads (`\x00`/`\n`/`\r\n`/non-UTF-8), spaces and Unicode filenames, duplicate-path deduplication and order preservation, SHA-256 64-char OID support, and fail-closed `ArchitectureError` on all 11 adversarial paths (including `x blob 5`, `x blob notint`, control characters `\n`/`\r`/`\x00`, trees, missing files), 5 adversarial commits, and 10 malformed/truncated stdout framing payloads.
- `gate.py` (`completed_required_reviews`): newest-first UTC ordering across timezones (`Z`, `+00:00`, `+08:00`), safe skipping of offset-naive, date-only, unquoted YAML date, future, expired, invalid-offset, empty, and non-string timestamps, fallback to the next newest candidate when validation fails, and fail-closed `ArchitectureError` without `TypeError` in unpatched runs.
- `selector_provenance.py`: tampered `result_sha256` rejected before archived-lock short-circuit, schema 1.4 `require_current_runtime=True` short-circuits `verify_archived_selector_runtime`, schema 1.4 `require_trusted_runtime=True, require_current_runtime=False` still verifies archived Git provenance, and legacy 1.3 locks preserve fail-closed errors.
- `control_plane.py` (`validate_project` single-pass `validate_decision`): greenfield, remediation, duplicate decision IDs, missing `source_review`, missing `source_context`, and relative/absolute `source_context` path escapes (`../outside.yaml`, `/etc/passwd`) all fail closed.
- `.github/workflows/{ci,release,knowledge-freshness}.yml` and `pyproject.toml`: all actions are 40-char SHA-pinned (plus local `./.github/workflows/release.yml`), `quality-gate` remains fail-closed, PR and 8-lane push/tag matrices retain all deduplicated static/validation/gate/audit checks and cross-OS archive smoke tests, and `coverage.xml` covers both `resources/scripts/*` (21 files) and `scripts/*` (16 files) while omitting `tests/*` and `benchmarks/*`.

The [candidate](2026-12-16-v1-3-0-r3-project-candidates.yaml), [run profile](inputs/2026-12-16-v1-3-0-r3-profile.yaml), [facts](inputs/2026-12-16-v1-3-0-r3-repository-facts.yaml), [selection](inputs/2026-12-16-v1-3-0-r3-knowledge-selection.yaml), and [test run](../evidence/test-results-20261216t162859311229z-e711ee241f69.yaml) bind the exact `e711ee2` snapshot. All 17 selected knowledge entries replayed deterministically with the current runtime. All 31 rules across the three Rule Packs (29 assessed, 2 not applicable) and all 6 critical flows are covered, and all 109 Git evidence references resolved to valid blobs and line ranges at `e711ee2`.

## Confirmed Risks

No confirmed unresolved architecture risks.

<details>
<summary>Machine coverage & provenance (31 rules: 29 assessed, 2 N/A, 0 not assessed)</summary>

| Rule ID | Status | Findings | Evidence count |
| --- | --- | --- | ---: |
| `PROJECT.BOUNDARY.001` | `assessed` | - | 2 |
| `PROJECT.DEPENDENCY.001` | `assessed` | - | 2 |
| `PROJECT.COHESION.001` | `assessed` | - | 3 |
| `PROJECT.FRONTEND.001` | `not_applicable` | - | 0 |
| `PROJECT.DATA.001` | `assessed` | - | 2 |
| `PROJECT.OWNERSHIP.001` | `assessed` | - | 2 |
| `PROJECT.CONTRACT.001` | `assessed` | - | 3 |
| `PROJECT.TRANSACTION.001` | `assessed` | - | 2 |
| `PROJECT.IDEMPOTENCY.001` | `assessed` | - | 2 |
| `PROJECT.RELIABILITY.001` | `assessed` | - | 2 |
| `PROJECT.STATE.001` | `assessed` | - | 2 |
| `PROJECT.SECURITY.001` | `assessed` | - | 3 |
| `PROJECT.PRIVACY.001` | `assessed` | - | 2 |
| `PROJECT.OBSERVABILITY.001` | `assessed` | - | 2 |
| `PROJECT.CONFIG.001` | `assessed` | - | 3 |
| `PROJECT.PERFORMANCE.001` | `assessed` | - | 5 |
| `PROJECT.TEST.001` | `assessed` | - | 4 |
| `PROJECT.DEPLOY.001` | `assessed` | - | 5 |
| `PROJECT.CHANGE.001` | `assessed` | - | 3 |
| `PROJECT.DEBT.001` | `assessed` | - | 2 |
| `PROJECT.DESIGN.001` | `assessed` | - | 2 |
| `PLUGIN.MANIFEST.001` | `assessed` | - | 3 |
| `PLUGIN.AUTHORITY.001` | `assessed` | - | 2 |
| `PLUGIN.ISOLATION.001` | `assessed` | - | 2 |
| `PLUGIN.LIFECYCLE.001` | `assessed` | - | 3 |
| `PLUGIN.SUPPLYCHAIN.001` | `assessed` | - | 2 |
| `TESTPLATFORM.RUN.001` | `assessed` | - | 2 |
| `TESTPLATFORM.ISOLATION.001` | `assessed` | - | 2 |
| `TESTPLATFORM.EVIDENCE.001` | `assessed` | - | 3 |
| `TESTPLATFORM.SCHEDULE.001` | `not_applicable` | - | 0 |
| `TESTPLATFORM.FLAKE.001` | `assessed` | - | 3 |

- Source review file: `2026-12-16-v1-3-0-r3-project-verified.yaml`
- Profile SHA-256: `165434b11ffac10514f5380279a519b6db95300c89c685a0ad06b71d3e1f97b8`
</details>
