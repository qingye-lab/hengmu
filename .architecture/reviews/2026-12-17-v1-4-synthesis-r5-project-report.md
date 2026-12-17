# Architecture Review Report: Hengmu

- **Review ID**: `hengmu-20261217-v1-4-synthesis-r5-project-verified` (`project` / `verified`)
- **Commit**: `9fec3ef630a9600ab0bb3158b14f97d947f7c8d9` | **Performed**: `2026-12-17T04:46:40.854340+00:00`
- **Findings**: raw `0`, confirmed `0`, rejected `0`, needs-evidence `0`

## Executive Summary

The independent V2 agent acting as `architecture-verifier` skeptically audited the full diff `a2209ab..9fec3ef` across commits `5fcf41e`, `0679d15`, `1ff7afe`, `7cb5cef`, `829a14a`, `7d6398a`, and `9fec3ef`—including the four v1.4 synthesized `SKILL.md` files, `scripts/codex_benchmark_adapter.py`, `scripts/claude_benchmark_adapter.py`, `scripts/run_realistic_benchmark.py`, `scripts/run_behavior_benchmark.py` (`_discover_sibling_python_imports`), `resources/scripts/hengmu_runtime/benchmark.py`, `scripts/validate_repository.py`, `benchmarks/reports/1.4.0-dual-model-ablation-and-realistic.md`, `benchmarks/reports/1.4.0-gpt-6.3-astra-slim-arm-ablation.md`, and all 15 preserved v1.4 benchmark runs (9 adversarial + 6 realistic). All 31 rules (29 assessed, 2 not applicable), all 6 critical flows, and all 10 selected knowledge entries were independently re-verified directly against commit `9fec3ef630a9600ab0bb3158b14f97d947f7c8d9` with zero confirmed defects remaining. The candidate contained zero findings, so there are no confirmed risks or strengths. This review confers no human approval, signature, or release authority.

Independent adversarial probes executed in isolated temporary environments (437 checks across 9 categories, 0 failures) verified:
- `scripts/codex_benchmark_adapter.py` (23 checks): empty/malformed/non-dict JSONL inputs, multi-turn token accumulation, boolean/negative/float/NaN/Inf rejection, `tool_call` vs `command_execution`/`mcp_tool_call`/`web_search`/`file_change` deduplication, zero `cost_usd: 0` fabrication, schema rejection of `line_start: 0` and model-spoofed `usage`, `within` and `evidence_errors` symlink/absolute/`..` escape rejection, and subprocess error handling.
- `scripts/claude_benchmark_adapter.py` (115 checks): minimal `--add-dir` anti-leak isolation across all 24 treatments in both ablation manifests (never admitting repository root, `benchmarks/`, `benchmarks/realistic/`, or any ancestor of `ground-truth.yaml` or `suite.yaml`), non-mutating `$schema`/`$id` stripping for Claude CLI while keeping full Draft 2020-12 local validation, strict `--restricted`/`--strict-mcp-config`/`--no-session-persistence`/`Read,Glob,Grep`/`--` flags, `stream-json` parsing (`structured_output` + `result` fallback, cache-inclusive `input_tokens`, `StructuredOutput` exclusion and tool-ID deduplication, `is_error: true` and malformed-stream failure), and end-to-end bounded correction retry with merged usage and fail-closed termination.
- `scripts/run_realistic_benchmark.py` (31 checks): zero prompt leakage of `suite.yaml`, `expected_instances`, `benign_traps`, `forbidden_recommendations`, or ground-truth identifiers across all 3 realistic cases x 3 conditions, suite/fixture symlink and path containment, `score_realistic_benchmark.resolve_evidence` verbatim/symlink/bool/whitespace enforcement, and exact deterministic re-scoring plus clean `7cb5cef` provenance across all 6 preserved realistic runs.
- `scripts/run_behavior_benchmark.py` (5 checks): `_discover_sibling_python_imports` cycle safety (self, 2-cycle, 3-cycle), strict rejection of out-of-repo sibling symlinks, pure static AST non-execution safety (side-effect module never executed), graceful handling of broken symlinks / directories / binary / syntax-error `.py` files, and isolated Git clone proof that editing only imported `scripts/codex_benchmark_adapter.py` flips Claude provenance `source.dirty` from `false` to `true`.
- `resources/scripts/hengmu_runtime/benchmark.py` (14 checks): allowlisted canonical path enforcement for `codex-benchmark-adapter` and `claude-benchmark-adapter`, fail-closed rejection of spoofed paths (alone or mixed with a valid adapter), missing recognized adapters, and duplicate tool IDs, plus archived provenance validation (`--runtime-verification archived --artifact-commit HEAD`) and exact metric equality on all 9 preserved v1.4 adversarial runs.
- Synthesized `SKILL.md` files (13 checks): byte-identical YAML frontmatter (`2,060` chars) vs `a2209ab`, exact `-37.0%` body reduction (`33,039 -> 20,813` chars), zero Ground-Truth/fixture/realistic-suite leaks, every declared relative reference path resolving cleanly, all workflow CLI commands and strict role separation intact.
- Dual-model & slim-arm reports, privacy, and packaging (236 checks): 100% exact cell-by-cell agreement across all 3 tables in `1.4.0-dual-model-ablation-and-realistic.md` (plus the slim-arm baseline table) against authoritative `*-score.json` and realistic `.json` projections (0 transcription errors), zero PII/hostname/home-path/secret leaks across all reports, realistic JSONs, scripts, and skills, and `scripts/package_plugin.py` smoke packaging verifying `351` Codex ZIP entries and `343` Agent Plugins ZIP entries (`342` collected runtime files + `plugin.json`) with zero `benchmarks/` or `scripts/` leaks.

Static and repository gates (`validate_repository.py`, `ruff check .`, `mypy --strict` across 39 source files, and `validate-evidence-run --require-passed` on `test-results-20261217t043158316826z-9fec3ef630a9.yaml` with 303 tests / 196 subtests / 499 JUnit cases) all exited 0. The [candidate](2026-12-17-v1-4-synthesis-r5-project-candidates.yaml) (SHA-256 `66f168ee70c388075bc0586e6b324b3608c3281950e22a0438c7d1758ad6f790`), [run profile](inputs/2026-12-17-v1-4-synthesis-r5-profile.yaml), [facts](inputs/2026-12-17-v1-4-synthesis-r5-repository-facts.yaml), [selection](inputs/2026-12-17-v1-4-synthesis-r5-knowledge-selection.yaml), [knowledge context](inputs/2026-12-17-v1-4-synthesis-r5-knowledge-context.yaml), [decision selection](inputs/2026-12-17-v1-4-synthesis-r5-decision-knowledge-selection.yaml), [decision context](inputs/2026-12-17-v1-4-synthesis-r5-decision-knowledge-context.yaml), and [test run](../evidence/test-results-20261217t043158316826z-9fec3ef630a9.yaml) (SHA-256 `cee38cf7f62370df4d3d3dc2c424a2531397ee00510227b631862d0012de3f9b`) bind the exact `9fec3ef` snapshot.

## Confirmed Risks

No confirmed unresolved architecture risks.

<details>
<summary>Machine coverage & provenance (31 rules: 29 assessed, 2 N/A, 0 not assessed)</summary>

| Rule ID | Status | Findings | Evidence count |
| --- | --- | --- | ---: |
| `PROJECT.BOUNDARY.001` | `assessed` | - | 3 |
| `PROJECT.DEPENDENCY.001` | `assessed` | - | 3 |
| `PROJECT.COHESION.001` | `assessed` | - | 3 |
| `PROJECT.FRONTEND.001` | `not_applicable` | - | 0 |
| `PROJECT.DATA.001` | `assessed` | - | 3 |
| `PROJECT.OWNERSHIP.001` | `assessed` | - | 3 |
| `PROJECT.CONTRACT.001` | `assessed` | - | 4 |
| `PROJECT.TRANSACTION.001` | `assessed` | - | 2 |
| `PROJECT.IDEMPOTENCY.001` | `assessed` | - | 2 |
| `PROJECT.RELIABILITY.001` | `assessed` | - | 4 |
| `PROJECT.STATE.001` | `assessed` | - | 2 |
| `PROJECT.SECURITY.001` | `assessed` | - | 4 |
| `PROJECT.PRIVACY.001` | `assessed` | - | 2 |
| `PROJECT.OBSERVABILITY.001` | `assessed` | - | 3 |
| `PROJECT.CONFIG.001` | `assessed` | - | 2 |
| `PROJECT.PERFORMANCE.001` | `assessed` | - | 2 |
| `PROJECT.TEST.001` | `assessed` | - | 4 |
| `PROJECT.DEPLOY.001` | `assessed` | - | 2 |
| `PROJECT.CHANGE.001` | `assessed` | - | 2 |
| `PROJECT.DEBT.001` | `assessed` | - | 2 |
| `PROJECT.DESIGN.001` | `assessed` | - | 2 |
| `PLUGIN.MANIFEST.001` | `assessed` | - | 2 |
| `PLUGIN.AUTHORITY.001` | `assessed` | - | 2 |
| `PLUGIN.ISOLATION.001` | `assessed` | - | 2 |
| `PLUGIN.LIFECYCLE.001` | `assessed` | - | 2 |
| `PLUGIN.SUPPLYCHAIN.001` | `assessed` | - | 2 |
| `TESTPLATFORM.RUN.001` | `assessed` | - | 2 |
| `TESTPLATFORM.ISOLATION.001` | `assessed` | - | 3 |
| `TESTPLATFORM.EVIDENCE.001` | `assessed` | - | 4 |
| `TESTPLATFORM.SCHEDULE.001` | `not_applicable` | - | 0 |
| `TESTPLATFORM.FLAKE.001` | `assessed` | - | 3 |

- Source review file: `2026-12-17-v1-4-synthesis-r5-project-verified.yaml`
- Profile SHA-256: `3cee6b9b572c43a8589d219157c24f88708c70358ecc9e529634a0deb89edb3a`
</details>
