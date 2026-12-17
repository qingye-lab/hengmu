# Accept Hengmu v1.4 roadmap preparation contracts, hardened brief workflow, and slim-arm ablation manifest

**Accepted by `architecture-owner` on 2026-12-17 per explicit user authorization (supersedes `ADR-HENGMU-V1-3-0-2026-12-002`).** This
[decision](2026-12-17-v1-4-prep-r4-architecture-decision.yaml) (`ADR-HENGMU-V1-4-PREP-2026-12-001`) is bound to the independently verified
[r4 review](2026-12-17-v1-4-prep-r4-project-report.md) (`hengmu-20261217-v1-4-prep-r4-project-verified`, SHA-256 `876f48ad915e1110844c3f9a75fcbee40d4e1785f69177e9324b6f20e1c98077`)
at commit `a2209abf479a8eb47cab1289198f39a5fc9bc9bc`, clean deterministic test evidence
`test-results-20261217t022701795615z-a2209abf479a` (SHA-256 `f1325c968f10abeec10c52e9584709ad4c9e6ae9712c6f7525b559e197098f47`),
and decision knowledge selection `2026-12-17-v1-4-prep-r4-decision-knowledge-selection.yaml` (SHA-256 `27c8da0ad8c63ebfe9173a9e38557846882f37c588dc038797ca371825631e7a`).

## Summary

- **Additive Finding Schema & Tracking (`resources/schemas/finding.schema.json`, `foundation.py`, `gate.py`, `reviews.py`, `fingerprint_artifact.py`)**:
  Add optional `calibrated_severity` while keeping raw `severity` required and historical `finding_fingerprint` digests unchanged;
  validate raw severity first in `effective_finding_severity`; fail closed when upward `calibrated_severity` escalation encounters
  waivers, baselines, or risk acceptances bound only to lower raw severity (preserving same-tier and downward compatibility);
  and expose deterministic cross-commit `stable_finding_key` correlation.
- **Hardened Read-Only Brief Workflow (`workflows.py`, `cli.py`, `architecture_tool.py`)**:
  Ship `architecture_tool.py brief` defaulting to zero-mutation stdout export; enforce root containment across `.architecture/`,
  all six control-plane files, and `reviews_dir` YAML entries; parse `profile.yaml` and `gate-policy.yaml` transactionally with
  fail-closed ADR trust (`authorized_decision_makers = set()`) on corrupt or escaping policies; degrade gracefully on non-UTF-8
  and directory inputs; enforce cross-platform case-insensitive plus `Path.samefile` protection across canonical governance
  directories (`reviews`, `evidence`, `runs`, `rules`), canonical files, and profile-declared paths before `default_outputs`;
  unconditionally refuse symlink and directory output targets; and wrap `OSError`/`IsADirectoryError` into `ArchitectureError`
  (CLI exit code `2`) with atomic temp-file cleanup.
- **Ablation Manifest & Evidence Closure (`benchmarks/ablation/slim-arm-context-manifest.yaml`, `.architecture/evidence-providers.yaml`, `docs/roadmap.md`)**:
  Materialize the three-arm `slim-arm` manifest verbatim from tag `archive/hengmu-slim-compressed-arm`, align `docs/roadmap.md`,
  keep ablation assets excluded from shipped plugin packages, and expand `test-results` `dependency_inputs` to cover all
  test-asserted files.

## Independent Verification Outcome

Independent V2 adversarial verification at `a2209ab` executed 93 isolated probes covering cross-platform case-insensitive
governance write guards, hardlinks, in-repo directory symlinks, `.architecture -> REAL-ARCH` symlink variants, `default_outputs`
symlink boundaries, `OSError`/`IsADirectoryError` directory/non-directory-parent/symlink-loop handling across `brief`, `gate`,
`validate-review`, `fingerprint-artifact`, `doctor`, `load_yaml`, and `file_sha256`, non-UTF-8 graceful degradation, and redaction
boundaries (zero local hostnames or absolute local user/volume path leaks). All 31 rules, 6 critical flows, and 110 Git evidence anchors passed
with zero remaining defects.
