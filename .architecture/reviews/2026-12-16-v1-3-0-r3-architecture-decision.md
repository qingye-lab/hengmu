# Accept Hengmu 1.3.0 runtime hot-path optimizations and streamlined CI

**Accepted by `architecture-owner` (supersedes `ADR-HENGMU-V1-3-0-2026-12-001`).** This
[decision](2026-12-16-v1-3-0-r3-architecture-decision.yaml) is bound to the independently verified
[third review](2026-12-16-v1-3-0-r3-project-report.md) at commit `e711ee241f69d5367f3a33e574a48c5afc896afd`
and clean deterministic test evidence `test-results-20261216t162859311229z-e711ee241f69`.

## Summary

- Retain the public CLI, nine Skills, offline enforcement, and eight-lane push/tag matrix.
- Optimize `hengmu_runtime/` hot paths via `CSafeLoader`, content-addressed deepcopy YAML/schema
  caching, hardened `git cat-file --batch` blob reads, single-pass decision validation,
  timezone-enforced newest-first required-review selection, and immediate rejection of archived
  Selector locks when current-runtime replay is required.
- Deduplicate OS-independent static, validation, gate, license, and SBOM steps onto the
  authoritative Ubuntu Python 3.13 lane, move fast static checks ahead of coverage tests, pin
  lockfile pip caches, and exclude `tests/*` and `benchmarks/*` from coverage tracing while
  preserving `source = ["."]` root-relative paths and standalone `release.yml` verification.

## Independent Verification Outcome

The independent verifier blocked the initial optimization commit (`e2d7801`) after reproducing
two genuine boundary defects (mixed naive/aware `performed_at` `TypeError` in
`completed_required_reviews` and batch header/framing/newline validation gaps in
`git_blobs_bytes`). Both were fixed at `e711ee2`, covered by regression tests, and confirmed
with zero remaining defects across all 31 rules and 6 critical flows.
