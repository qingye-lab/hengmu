# Accepted Decision: Adopt Hengmu v1.4 synthesized Skills, multi-adapter benchmark provenance, and dual-model evaluation suite

**Status: `accepted` (`ADR-HENGMU-V1-4-SYNTHESIS-2026-12-002`; decided at `2026-12-17T04:48:06.091148+00:00` by `architecture-owner` upon passing independent V2 verification by `architecture-verifier` at `9fec3ef`; supersedes `ADR-HENGMU-V1-4-PREP-2026-12-001`).**

- **Decision YAML**: [`2026-12-17-v1-4-synthesis-r5-architecture-decision.yaml`](2026-12-17-v1-4-synthesis-r5-architecture-decision.yaml) (`ADR-HENGMU-V1-4-SYNTHESIS-2026-12-002`)
- **Verified Source Review**: [`2026-12-17-v1-4-synthesis-r5-project-verified.yaml`](2026-12-17-v1-4-synthesis-r5-project-verified.yaml) (`hengmu-20261217-v1-4-synthesis-r5-project-verified`, SHA-256 `9f716dc17dd3df5b08533757eec70682fa070a4c50f4286ebb34e3abc2cb797f`, 0 confirmed defects across 31 rules, 6 critical flows, and 437 isolated adversarial probes)
- **Verification Report**: [`2026-12-17-v1-4-synthesis-r5-project-report.md`](2026-12-17-v1-4-synthesis-r5-project-report.md)
- **Reviewed Commit**: `9fec3ef630a9600ab0bb3158b14f97d947f7c8d9`
- **Deterministic Test Evidence**: `.architecture/evidence/test-results-20261217t043158316826z-9fec3ef630a9.yaml` (SHA-256 `cee38cf7f62370df4d3d3dc2c424a2531397ee00510227b631862d0012de3f9b`, 303 tests / 196 subtests / 499 JUnit cases passed)
- **Decision Knowledge Selection**: `.architecture/reviews/inputs/2026-12-17-v1-4-synthesis-r5-decision-knowledge-selection.yaml` (SHA-256 `8dfeef0d273fe4bf0185c6bed999d084a7c703b05eb8385441daaf624b55dc02`)

## Summary of Accepted Public-Contract Changes (`a2209ab..9fec3ef`)

1. **Synthesized v1.4 Skills (`skills/{project-architecture-audit,ai-agent-architecture-audit,architecture-finding-verifier,architecture-solution-advisor}/SKILL.md`)**:
   - Reduce Skill body prose by `-37.0%` vs `v1.3.0` (`33,039 -> 20,813` chars) while preserving byte-identical YAML frontmatter (`2,060` chars), all declared reference paths, all CLI commands, progressive disclosure, strict role separation, and zero Ground-Truth leakage.
   - Restore explicit `high` vs `critical` severity calibration, required `case-study.*` Knowledge citation discipline, `AI.TOOL.002` / `AI.RECOVERY.001` checks, and rule non-duplication guidance.
2. **Multi-Adapter & Transitive Sibling Benchmark Provenance (`resources/scripts/hengmu_runtime/benchmark.py`, `scripts/run_behavior_benchmark.py`)**:
   - Extend `validate_benchmark_provenance` with an explicit canonical path allowlist supporting both `codex-benchmark-adapter` (`scripts/codex_benchmark_adapter.py`) and `claude-benchmark-adapter` (`scripts/claude_benchmark_adapter.py`), failing closed on spoofed paths or missing recognized adapters while preserving 100% compatibility with historical runs.
   - Add pure AST-based `_discover_sibling_python_imports(root, initial_paths)` in `scripts/run_behavior_benchmark.py` (commit `9fec3ef`) so imported sibling Python helper modules (such as `scripts/codex_benchmark_adapter.py` imported by `scripts/claude_benchmark_adapter.py`) are deterministically hashed in `provenance.tools` and included in dirty-tree `tracked_paths`.
3. **Dual-Model Telemetry, Realistic Runner & Reconciled Reports (`scripts/codex_benchmark_adapter.py`, `scripts/claude_benchmark_adapter.py`, `scripts/run_realistic_benchmark.py`, `scripts/validate_repository.py`, `benchmarks/reports/1.4.0-dual-model-ablation-and-realistic.md`)**:
   - Add real JSONL/stream-json token and tool-call telemetry, minimal anti-leak `--add-dir` isolation for Claude Code, and a dual-backend realistic multi-file benchmark runner.
   - Register the new benchmark scripts in `scripts/validate_repository.py`, reconcile both Claude baseline cells in the dual-model report (commit `9fec3ef`) to match deterministic `*-score.json` projections across every cell (0 transcription errors), and keep all benchmark scripts, results, and reports excluded from shipped Codex (`351` ZIP entries) and Agent Plugins (`343` ZIP entries = `342` collected runtime files + `plugin.json`) runtime archives (`scripts/package_plugin.py`).

## Verification & Acceptance Summary

- Both prior candidate findings surfaced at `7d6398a` (`HENGMU-R5-CAND-001` and `HENGMU-R5-CAND-002`) were independently verified closed in `9fec3ef`.
- Independent V2 verification (`architecture-verifier`) executed **437 isolated adversarial checks across 9 categories with 0 failures**, verified archived provenance on all 9 preserved `v1.4` adversarial runs and exact re-scoring on all 6 realistic runs, and confirmed **0 remaining defects** across all 31 rules and 6 critical flows.
- Explicitly authorized for acceptance by the user acting as `architecture-owner` on 2026-12-17 upon passing independent V2 verification.
