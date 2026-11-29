# Hengmu dependency and workflow maintenance (2026-11)

- Reviewed commit: `152a201c6257089568f11b87a6f37b640a909fbc`; base: `b887dad` (main).
- Scope: repository, with focus on three SHA-pinned GitHub Action upgrades (Setup Python v7.1.0, Dependency Review v5.0.1, Deploy Pages v5.0.1), the PyYAML 6.0.4 runtime floor, development tool upgrades, both regenerated hashed lock files and the matching CHANGELOG entries.
- Verification: V2, independent Claude Code subagent (`claude-code-independent-subagent:general-purpose`, model `claude-sonnet-5-5`), identity `architecture-verifier`. The auditor was a separate agent acting as `architecture-auditor`. This is not human verification.
- Run: `hengmu-deps-maintenance-20261129-independent-verifier`, completed at `2026-11-29T05:20:24.824813+00:00`.
- Candidate: `.architecture/reviews/2026-11-29-deps-maintenance-project-candidates.yaml`.
- Candidate SHA-256: `e16c3fcb35bd83811f61e3361bb8e8e2453b46f1facbfefc8bc1b48a018c53c7`.
- Profile: `.architecture/reviews/inputs/2026-11-29-deps-maintenance-profile.yaml`.
- Canonical result: `.architecture/reviews/2026-11-29-deps-maintenance-project-verified.yaml`.
- Decision: `.architecture/reviews/2026-11-29-deps-maintenance-architecture-decision.yaml` (keep-current).

## Result

No unresolved supported defect was found. Raw findings 0; confirmed 0; rejected 0; needs-evidence 0.

The change replaces three action pins with newer patch or minor releases, each still pinned by full commit SHA that resolves to the upstream release tag. The runtime floor becomes PyYAML 6.0.4, matching the shipped `requirements-runtime.lock`. Development pins move (pytest 9.2.0, Ruff 0.17.6, mypy 2.4.1, diff-cover 11.0.4, refreshed typing stubs), and both locks were regenerated with pip-compile on Python 3.13. No public Skill, artifact schema, runtime script, Rule Pack, Evidence Provider, Knowledge entry or packaging logic changes.

## Coverage and critical flows

All 31 loaded rules occur once: 28 assessed and three not applicable (no frontend/backend business authority, no multi-system transactions, no distributed scheduler). All six critical flows are assessed.

## Evidence and limits

- The clean Provider `test-results-20261129t051557925803z-152a201c6257` passed 228 tests with 145 subtests and recorded a clean tree before and after. It ran with `LC_ALL=C` because one pre-existing test parses English Git error text; under the default Chinese local Git locale that test fails. The test and runtime are not changed here.
- Locks were checked for complete hashes, declared floors equal to locked versions, and dry-run hashed installability on Python 3.11, 3.13 and 3.14. Python 3.12 was not verified locally; it relies on the retained `typing-extensions` entry and hosted CI.
- The runtime lock keeps a hand-retained `typing-extensions==4.16.0` entry that `referencing` needs on Python 3.12 and that plain pip-compile on Python 3.13 would drop; regeneration needs the same manual step.
- Local `pip-audit` of the runtime lock reported no known vulnerabilities and the license audit passed.
- Verification is V2 by an independent agent; it is not human V3-V5 or independent GitHub approval. No model-behavior result is claimed.
- Hosted CI results for the final commit remain pending.
