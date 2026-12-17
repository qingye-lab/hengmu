# ADR-HENGMU-V1-4-1-RELEASE-2026-12-005: Release Hengmu 1.4.1 (r8 Windows Test Parity)

- **Status:** `accepted`
- **Supersedes:** `ADR-HENGMU-V1-4-1-RELEASE-2026-12-004`
- **Source Verified Review:** `.architecture/reviews/2026-12-17-v1-4-1-release-r8-project-verified.yaml` (`04873289776410ef2ae173d1fa9eafa1fd77000e6af8ce50c6aa6d3cd534f3c0`)
- **Reviewed Implementation Commit:** `abef5fec81f789c12c92d757b8b2128679cee566`
- **Selector Source Anchor:** `45ee8e3d6d1e4c909654916cfa87e81fd9954550` (`plugin_version: 1.4.1`, 0 drifted inputs)

## Decision

Accept and release **Hengmu `1.4.1`** after adjusting `tests/test_v14_roadmap_and_brief_prep.py` (`abef5fe`) for Win32 lexical `..` folding while keeping runtime code, selector anchor `45ee8e3`, and byte-identical `1.4.1` archives (`a040af37…` / `12655882…`) unchanged. Merge via **Merge Commit**, confirm full 8-lane `main` push CI passes across Linux, macOS, and Windows, and then tag and immutably publish `v1.4.1`.
