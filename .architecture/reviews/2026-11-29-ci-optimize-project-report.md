# Hengmu CI matrix, trigger and timeout optimization (2026-11)

- Reviewed commit: `f841348787b5f51a410109926d6d96ef0367c8a5`; base: `1c1c1f5` (main).
- Scope: repository, with focus on the event-aware quality matrix planned by `scripts/ci_plan.py`, push triggers narrowed to `main` and `v*` tags, job timeouts across the CI, Pages, release and Knowledge-freshness workflows, and the matching tests, CHANGELOG and compatibility documentation.
- Verification: V2, independent Claude Code subagent (`claude-code-independent-subagent:general-purpose`, model `claude-sonnet-5-5`), identity `architecture-verifier`. The auditor was a separate agent acting as `architecture-auditor`. This is not human verification.
- Run: `hengmu-ci-optimize-20261129-independent-verifier`, completed at `2026-11-29T06:22:46.976431+00:00`.
- Candidate: `.architecture/reviews/2026-11-29-ci-optimize-project-candidates.yaml`.
- Candidate SHA-256: `1e4c57711457d24d37c52a17b1b59339b1659f3d259dbf55d4432598d379e3cd`.
- Profile: `.architecture/reviews/inputs/2026-11-29-ci-optimize-profile.yaml`.
- Canonical result: `.architecture/reviews/2026-11-29-ci-optimize-project-verified.yaml`.
- Decision: `.architecture/reviews/2026-11-29-ci-optimize-architecture-decision.yaml` (keep-current).

## Result

No unresolved supported defect was found. Raw findings 0; confirmed 0; rejected 0; needs-evidence 0.

Pull requests run the Ubuntu Python 3.11, 3.13 and 3.14 lanes, which keep every lane-specific step (history anchors, coverage, changed-line coverage, mypy, change gate on 3.13 and pip-audit on 3.14). Pushes to `main`, `v*` tags and every other event run the complete eight-lane matrix. When the plan job fails or the quality matrix is skipped, the unchanged summary `Quality gate` fails, so a tagged release draft still requires the complete matrix. The original docs-only matrix skip was removed because validation consumes Markdown files. Every action remains pinned by full commit SHA and workflow permissions are not widened. No public Skill, artifact schema, runtime script, Rule Pack, Evidence Provider, Knowledge entry or packaging logic changes.

## Coverage and critical flows

All 31 loaded rules occur once: 28 assessed and three not applicable (no frontend/backend business authority, no multi-system transactions, no distributed scheduler). All six critical flows are assessed.

## Evidence and limits

- The clean Provider `test-results-20261129t061435528689z-f841348787b5` passed 229 tests with 145 subtests and recorded a clean tree before and after. It ran with `LC_ALL=C` because one pre-existing test parses English Git error text.
- Hosted behavior (fromJSON expansion, skipped-job handling, timeout enforcement, tag triggering) was inferred from workflow text, not observed.
- Timeout values were not calibrated against measured hosted durations; the Windows lanes are the most likely to approach the 30-minute limit.
- macOS, Windows and Ubuntu Python 3.12 regressions surface only after merge to `main` or on a tag push.
- `tests/test_ci_gate.py` has no direct quality=failure or quality=skipped table case; fail-closed behavior rests on the unchanged gate evaluator and workflow structure assertions.
- Verification is V2 by an independent agent; it is not human V3-V5 or independent GitHub approval. No model-behavior result is claimed.
- Hosted CI results for the final commit remain pending.
