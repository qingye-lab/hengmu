# ADR-HENGMU-V1-4-1-RELEASE-2026-12-004: Release Hengmu 1.4.1

- **Status:** `accepted`
- **Supersedes:** `ADR-HENGMU-V1-4-0-RELEASE-2026-12-003`
- **Source Verified Review:** `.architecture/reviews/2026-12-17-v1-4-1-release-r7-project-verified.yaml` (`8aa51cde228f51aa670fc6135d4a60fd7c8921c61decaffdd9a59f9dc8d64340`)
- **Reviewed Implementation Commit:** `7f9f92931b740f237ea31996bd6898139719b02a`
- **Selector Source Anchor:** `45ee8e3d6d1e4c909654916cfa87e81fd9954550` (`plugin_version: 1.4.1`, 0 drifted inputs)

## Decision

Accept and release **Hengmu `1.4.1`** as the clean patch release superseding unpublished tag `v1.4.0` (which failed hosted Windows CI prior to release publication and is protected from deletion by repository ruleset `GH013`):

1. Add `_configured_display_rel` in `resources/scripts/hengmu_runtime/workflows.py` to preserve configured repo-relative POSIX artifact subjects (`constraints.md`, `critical-flows.md`, `risk-acceptances.yaml`, `reviews/`) on Windows Python 3.14 symlink loops while verifying `resolve_path(normalized) == resolved_path` so symlink-before-`..` paths still attribute the true resolved file.
2. Normalize Windows path separators in `tests/test_realistic_benchmark.py` and add directory symlink-loop (`target_is_directory=True`), partner-subject, and symlink-before-`..` regression tests in `tests/test_v14_roadmap_and_brief_prep.py`.
3. Align all manifests, `TOOL_VERSION`, templates, selector anchor, docs, and deterministic archives (`hengmu-1.4.1.zip` `a040af37…` / 351 files; `hengmu-1.4.1-agent-plugins.zip` `12655882…` / 343 files) at `1.4.1`.
4. Merge via **Merge Commit**, wait for the full 8-lane `main` push CI matrix (including Windows 3.11/3.14 and macOS 3.11/3.14) to pass, and only then tag and immutably publish `v1.4.1`.
