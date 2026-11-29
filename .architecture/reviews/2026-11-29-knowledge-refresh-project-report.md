# Hengmu Knowledge freshness re-review (2026-11)

- Reviewed commit: `8001103f4445f55f966762e8d1eaad7512283b9c`; base: `0d37c53` (main).
- Scope: repository, with focus on the 71 expired Knowledge entries, replaced sources, the Selector Runtime re-anchor and deterministic test evaluation dates.
- Verification: V2, independent Claude Code subagent (`claude-code-independent-subagent:general-purpose`, model `claude-sonnet-5-5`), identity `architecture-verifier`. The auditor was a separate agent acting as `architecture-auditor`.
- Run: `hengmu-knowledge-refresh-20261129-independent-verifier`, completed at `2026-11-29T03:30:38.880925+00:00`.
- Candidate: `.architecture/reviews/2026-11-29-knowledge-refresh-project-candidates.yaml`.
- Candidate SHA-256: `0cb3b1f98afec4a0f3aa580500ab82fdeaaa0a1f4477fe9c78aaeccafa648700`.
- Profile: `.architecture/reviews/inputs/2026-11-29-knowledge-refresh-profile.yaml`.
- Canonical result: `.architecture/reviews/2026-11-29-knowledge-refresh-project-verified.yaml`.
- Decision: `.architecture/reviews/2026-11-29-knowledge-refresh-architecture-decision.yaml` (keep-current).

## Result

No unresolved supported defect was found. Raw findings 0; confirmed 0; rejected 0; needs-evidence 0.

The change re-reviews the 71 Markdown entries and the two legacy catalog freshness anchors whose review window expired on 2026-11-29. Each entry records the new review date only after its cited sources were inspected; moved or redirect-only sources were replaced, and domain overviews now cite domain-specific primary sources instead of the shared AI agent guide. No `review_after_days` value increased, and the freshness check in `resources/scripts/knowledge_model.py` is unchanged.

Tests that validate the real Knowledge tree now evaluate it at the newest recorded review date (`tests/knowledge_dates.py`) instead of a pinned calendar date. The historical-decision test still requires a stale Knowledge hash refusal; its assertion now matches any entry id rather than one fixed entry.

## Coverage and critical flows

All 31 loaded rules occur once: 28 assessed and three not applicable (no frontend/backend business authority, no multi-system transactions, no distributed scheduler). All six critical flows are assessed with no change to public Skills, schemas, runtime scripts, Rule Packs, Evidence Providers or packaging.

## Evidence and limits

- The clean Provider `test-results-20261129t032259914141z-8001103f4445` passed 228 tests with 145 subtests and recorded a clean tree before and after. It ran with `LC_ALL=C` because one pre-existing test parses English Git error text; under the default Chinese local Git locale that test fails. The test and runtime are not changed here.
- The verifier recomputed all artifact hashes, checked 29 distinct evidence anchors against Git blobs and line ranges, and fetched 18 of the 40 newly added source URLs. The eCFR section was confirmed through the eCFR versioner API because the page blocks automated readers. The other 22 new URLs were not fetched by the verifier.
- Verification is V2 by an independent agent; it is not human V3-V5 or independent GitHub approval. No model-behavior result is claimed.
- The shortest (45-day) windows expire again on 2027-01-14.
- Hosted CI results for the final commit remain pending.
