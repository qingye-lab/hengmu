# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.4.1] - 2026-12-17

### Fixed

- Preserve configured repo-relative POSIX artifact subjects (`constraints.md`,
  `critical-flows.md`, `risk-acceptances.yaml`, `reviews/`) in
  `build_architecture_brief` when the lexical path resolves to the same target
  as `resolve_from_root` (including Windows Python 3.14 symlink loops where
  `Path.resolve()` stops on an in-root loop partner), while falling back to the
  resolved path when `..` follows a symlink so both `unresolved_gaps[*].subject`
  and `hard_constraints[*].source` report the true artifact path.
- Normalize Windows path separators in
  `tests/test_realistic_benchmark.py::test_prompts_enforce_condition_inputs_and_never_leak_ground_truth`
  and pass `target_is_directory=True` for directory symlink loops in
  `tests/test_v14_roadmap_and_brief_prep.py` for Linux, macOS, and Windows CI
  parity across Python 3.11–3.14.

## [1.4.0] - 2026-12-17

Release status: tagged on `main` (`80185d4`) and blocked by hosted Windows CI
prior to GitHub Release publication; superseded by `1.4.1`.

### Added

- Add backward-compatible cross-commit Finding tracking (`stable_finding_key`)
  and optional `calibrated_severity` support in `finding.schema.json`,
  `fingerprint-artifact`, `review-diff`, `review-bindings`, `render-report`,
  and layered quality gates while preserving all existing `v1.x`
  `finding_fingerprint` digests and historical exceptions bit-for-bit.
  Escalating `calibrated_severity` refuses to inherit waivers, baselines, or
  risk acceptances bound to a lower raw severity.
- Add read-only `architecture_tool.py brief --project <dir>` (Markdown and JSON
  output, optional atomic `--output` export with fail-closed symlink,
  case-insensitive canonical-governance, and `--force` guards) exporting
  project metadata, HEAD/review freshness, active decisions, hard constraints,
  critical flows, active exceptions, and explicit `unknown`/`missing` gaps.
- Add three-arm slim-arm ablation manifest
  (`benchmarks/ablation/slim-arm-context-manifest.yaml` referencing
  `archive/hengmu-slim-compressed-arm`), Codex JSONL telemetry, a read-only
  anti-leak Claude Code benchmark adapter (`scripts/claude_benchmark_adapter.py`),
  a dual-backend realistic multi-file benchmark runner
  (`scripts/run_realistic_benchmark.py`), transitive sibling-import provenance
  hashing in `scripts/run_behavior_benchmark.py`, and dual-model behavioral
  evidence (`gpt-6.3-astra` & `claude-sonnet-5-5`: 180 adversarial trials and
  18 realistic multi-file trials).

### Changed

- Synthesize the four benchmarked public Skills (`project-architecture-audit`,
  `ai-agent-architecture-audit`, `architecture-finding-verifier`,
  `architecture-solution-advisor`), cutting Skill body prose by 37.0% vs
  `1.3.0` (`33,039 -> 20,813` chars) while preserving byte-identical YAML
  frontmatter, all reference paths, CLI contracts, progressive disclosure,
  strict role separation, explicit `high` vs `critical` severity calibration,
  and required `case-study.*` Knowledge citation discipline.
- Extend `validate_benchmark_provenance` with a fail-closed canonical adapter
  path allowlist supporting both `codex-benchmark-adapter` and
  `claude-benchmark-adapter` without breaking historical runs.
- Update `docs/roadmap.md` to define the decoupled `.architecture/brief.md`
  handoff boundary and phased post-`1.4.0` acceptance gates.

### Fixed

- Harden `require_within_root`, `resolve_from_root`, `validate_project`,
  `gate_project`, `find_latest_review`, `build_architecture_brief`, and
  `write_architecture_brief` against escaping symlinks, non-regular files,
  mixed-case canonical governance overwrites, non-UTF-8 inputs, unresolvable
  `~user` paths, and symlink-loop path resolution (`OSError`/`RuntimeError`
  across Python 3.11–3.14) so read-only `brief` degrades gracefully (exit code
  `0`) and failing write or validation invocations exit cleanly with CLI exit
  code `2` instead of uncaught tracebacks.
- Fix Windows CRLF/LF line-ending drift in `tests/test_p0_trust_kernel.py` and
  directory symlink handling (`target_is_directory=True`) in
  `tests/test_v14_roadmap_and_brief_prep.py` for cross-platform CI stability.

## [1.3.0] - 2026-12-16

Release status: merged to `main` (PR #53) and consolidated into `1.4.0` prior
to GitHub Release tag publication.

### Added

- Add `doctor`, `init-design-brief`, `seal-review`, `render-report` and
  `summarize-selection` to diagnose a project, prepare artifacts and inspect
  review results without changing the verification authority.
- Add opt-in Git input checks for the Selector, including the Knowledge tree,
  and a repository-only benchmark for cross-file findings and evidence quality.

### Fixed

- Reject inconsistent candidate identities, incomplete workflow Rule Packs,
  circular verification chains and failing or malformed structured evidence.
  Sealing a new review refuses an existing destination.
- Align Swift platform detection between profiling and selection. Improve
  Chinese task matching and apply freshness checks to selected entries while
  retaining the full catalog check for maintenance and release.

### Changed

- Split the implementation into `resources/scripts/hengmu_runtime/` behind
  the existing CLI. Keep the entire directory with the launcher on upgrade.
  The repository's critical, security and public-contract path rules now cover
  both; downstream policies tracking the launcher should add the same glob.
  No schema or historical review rewrite is required.
- Speed up project validation, archived provenance reads and architecture gates
  using `CSafeLoader`, content-addressed YAML/schema caching, batched
  `git cat-file --batch` blob reads, single-pass decision validation, newest-first
  required-review selection and fast-fail current-runtime enforcement.
- Deduplicate OS-independent static, validation, gate and SBOM steps across CI
  matrix lanes while retaining the eight-lane push/tag matrix, cross-OS archive
  smoke tests, pinned lockfile pip caches, fail-fast static ordering and
  test-excluded branch coverage collection.

- Re-review the 71 knowledge entries whose review window expired on
  2026-11-29 against their cited sources and record the new review date.
  Replace moved or redirect-only source URLs (LangGraph, OpenAI agent evals,
  Kafka, Astro, Vue, Linkerd, Elasticsearch, Durable Functions, Google
  Workflows, TimescaleDB, Azure data store models), bind OpenTelemetry GenAI to
  semantic conventions release v0.1.0 and A2A to wire 1.0 with patch v1.0.1,
  and give each domain overview its own domain-specific primary sources
  instead of the shared AI agent guide.
- Tests that validate the real knowledge tree evaluate it at the newest
  recorded review date instead of a pinned calendar date, so a routine
  knowledge review no longer requires editing test fixtures.
- GitHub workflows now use the pinned releases of Setup Python 7.1.0,
  Dependency Review 5.0.1, and Deploy Pages 5.0.1.
- Runtime dependency bounds now require PyYAML 6.0.4. The development lock now
  uses pytest 9.2.0, Ruff 0.17.6, mypy 2.4.1, diff-cover 11.0.4, and refreshed
  PyYAML and JSON Schema typing stubs; both hashed locks were regenerated.
- CI now selects its quality matrix in a `Plan quality matrix` job: pull
  requests run the Ubuntu Python 3.11, 3.13, and 3.14 lanes, while pushes to
  `main`, `v*` tags, and other events keep the complete eight-lane matrix that
  release drafts require. Push-triggered CI runs only for `main` and `v*`
  tags. Every CI, Pages, release, and knowledge-freshness job now has a
  `timeout-minutes` limit; the tag-draft job inherits the limit of the reusable
  release workflow.

## [1.2.1] - 2026-09-08

### Fixed

- Local changed-line coverage now checks staged, unstaged, and untracked Python
  source on request, and coverage reports include namespace-package scripts.
  Missing coverage records and uncovered new files continue to fail closed.
- Decode Git path output as UTF-8 so Chinese and other Unicode filenames are
  preserved on Windows regardless of the local text encoding.

### Changed

- Knowledge validation uses the available safe C YAML loader with a safe Python
  fallback, tokenizes golden entries once, and skips exact similarity work only
  when its upper bound is below the unchanged rejection threshold.
- Remove unused internal helpers and type declarations, and document focused
  local validation without changing the hosted quality or governance gates.


## [1.2.0] - 2026-08-29

Release status: published at 2026-08-29T10:42:41Z.

### Added

- Versioned, freshness-bound Knowledge for MCP, A2A, Agent Skills,
  OpenTelemetry GenAI semantic conventions, agent evaluation design, and a
  secure agent-tool runtime reference architecture.
- Deterministic positive, negative, cross-protocol, advisor-policy, context
  budget, and freshness-boundary selection coverage for the six entries.

### Changed

- The ten-pack Markdown Knowledge tree contains 211 validated entries at
  content version 2.1.0. This release claims Knowledge and deterministic
  selection coverage improvements only; it does not claim improved model
  behavior.

## [1.1.3] - 2026-08-29

Release status: published immutable at 2026-08-29T06:19:03Z. The exact six
assets, provenance and SPDX attestations, hosted gates, and current-host smoke
were verified.

### Fixed

- The separately authorized publication phase now fails before any GitHub
  administration or Release read when the installed GitHub CLI is missing,
  malformed, prerelease, or older than the patched 2.93.0 minimum.

## [1.1.2] - 2026-08-29

Release status: published immutable at 2026-08-29T02:49:40Z. v1.1.1 remains
tagged but unpublished, and its exact six-asset draft is retained without
mutation.

### Fixed

- Authenticated Release lookup now keeps the published-by-tag fast path and,
  only after its documented 404 response for drafts, completely paginates the
  repository Release list, requires one exact tag match, and reads the matched
  numeric Release ID before accepting draft, immutable, or asset state.
- Malformed pagination, duplicate exact tags, identity mismatches, and GitHub
  authentication or API failures now fail closed instead of treating the
  existing draft as absent.

## [1.1.1] - 2026-08-28

Release status: tagged but unpublished. The tag workflow prepared and retained
the exact six-asset draft, but its post-upload lookup used the published-only
`/releases/tags/{tag}` endpoint, which returns 404 for authenticated drafts.

### Fixed

- Tag pushes now evaluate the reusable release job after the successful stable
  `Quality gate`, even when the pull-request-only dependency review is skipped.
  The release guard still rejects cancelled workflows, non-success gate
  results, branch pushes, and tags outside the `v*` namespace.

## [1.1.0] - 2026-08-27

Release status: tagged but unpublished. The tag workflow completed its quality
gate, but GitHub skipped the downstream reusable release job before it could
prepare a draft Release.

### Added

- Strict mypy and branch-aware coverage quality gates for source and maintainer
  scripts, including direct CLI-wrapper and changed-line regression tests.
- CPython 3.14 hosted coverage and a stable event-aware CI `Quality gate` across
  eight supported endpoint and intermediate lanes.
- A resumable draft-first GitHub Release publisher that accepts exactly two
  ZIPs, two checksums, and two SPDX 2.3 SBOMs and verifies published assets with
  bounded retries.

### Changed

- The documented portable runtime boundary now covers CPython 3.11–3.14.
- Tagged publication depends on the stable summary gate, uses Python 3.14, and
  treats an existing published Release as read-only.

### Fixed

- Legacy Review migration no longer deletes a pre-existing user-owned temporary
  validation artifact when a migration is refused.

## [1.0.4] - 2026-08-10

### Changed

- Release provenance, Codex package SBOM, and Agent Plugins package SBOM
  attestations now use the verified `actions/attest` 4.2.2 commit pin.

## [1.0.3] - 2026-08-09

### Added

- Extracted Knowledge Selection smoke tests for both the native Codex archive
  and the portable Agent Plugins archive.
- Per-run facts, Profile, Knowledge Selection, and compact-context paths for
  AI-agent, mobile, and solution-decision workflows.
- A canonical repository roadmap and a time-bound host compatibility evidence
  report for release validation.
- Two-model, three-trial-per-case 1.0.3 behavior evidence with strict source,
  runtime, execution-log, and fixture provenance.

### Changed

- Tag publication now runs only after the complete Linux, macOS, and Windows
  quality matrix succeeds for the same workflow and commit.
- Remediation routing cases now require an accepted Architecture Decision and
  preserve the separate authority for solution selection.
- The full Solution Advisor benchmark treatment now supplies the declared
  decision styles, guides, and case studies required by its decision corpus.

### Fixed

- ZIP smoke validation now checks original entry names before Windows path
  normalization and rejects Windows drive-relative or drive-absolute entries.
- Specialized audits now bootstrap missing project governance only when
  persistence is allowed and preserve read-only requests without mutation.

## [1.0.2] - 2026-08-08

### Added

- Versioned installation and invocation instructions for Codex and ChatGPT
  desktop, Cursor, VS Code and GitHub Copilot, and Kiro in both English and
  Simplified Chinese READMEs.

### Changed

- The compatibility boundary now distinguishes full Agent Plugins installation
  from Kiro's complete Agent Skills and shared-resources projection, and names
  the host-specific controls that remain outside Hengmu's portable core.

## [1.0.1] - 2026-08-08

### Added

- A host-compatibility matrix and accepted cross-host equivalence decision that
  distinguish portable workflow outcomes from client-specific lifecycle and
  permission controls.
- An extracted Agent Plugins archive smoke test that runs the primary audit
  path through deterministic Knowledge Selection in CI and release builds.

### Changed

- The Agent Plugins discovery manifest is now checked in at repository root,
  host-neutral, and identity-aligned with the native Codex manifest.

### Fixed

- Portable archives now retain the native manifest as inert provenance data,
  preventing Knowledge Selection from failing after extraction while
  preserving existing selector hashes and artifact contracts.

## [1.0.0] - 2026-08-06

### Added

- Constrained Greenfield design through the existing
  `architecture-solution-advisor`: Brief 1.1 records required, preferred, and
  prohibited constraints, and Decision 1.4 records their assessments and the
  complete target architecture.
- Greenfield target planning in Plan 1.3, bound directly to the accepted Brief
  and Decision with no fabricated Findings, mapped to runtime/deployment units,
  data ownership, interfaces, trust boundaries, critical flows, operations, and
  constraints.
- Routing and evaluation coverage for open/constrained design, specification,
  constraint conflicts, Chinese equivalents, target-architecture completeness,
  and Greenfield plan source validity.
- Compatibility and migration guidance for the one coordinated 1.0 artifact
  release, plus an accepted constrained-target architecture ADR.

### Changed

- Public positioning now presents Hengmu as an evidence-bound architecture
  design, decision, and governance system with two first-class entry paths:
  current-state assessment and open/constrained target design. The README,
  website, plugin metadata, workflow metadata, banners, governance diagrams,
  and editorial figures use the same model.
- The stable `hengmu` router routes design, specify, constrain, and their Chinese
  equivalents to the existing Solution Advisor. The public surface remains one
  router plus eight focused workflow Skills.
- Required constraints are challenged before becoming hard requirements;
  preferred constraints may lose with a recorded trade-off; prohibited options
  are hard-eliminated. Constraint inputs never substitute for proof.
- Technology-evolution remains a narrow evidence lens. Version pins require
  current official or repository evidence and are never supplied from memory.

### Compatibility

- Brief 1.0, Decision artifacts through 1.3, and Plan artifacts through 1.2
  remain readable. Brief 1.1, Decision 1.4, and Plan 1.3 ship together as the
  current 1.0 open/constrained target-design contract.

### Other work included in 1.0.0

#### Added

- A stable `$hengmu` entry point that shows the full capability menu, accepts
  natural-language goals, and routes to one of eight focused workflow Skills
  without requiring users to remember their public names.
- An idempotent `prepare-project-audit` command that creates a facts-derived
  `.architecture/` control plane when missing, validates existing governance,
  and refuses to overwrite partial user-owned state.
- Localized 青野/Hengmu icons and banners, an original 青野 editorial
  character, three paired English/Chinese article illustrations including the
  target-design hero, and paired Mermaid/Excalidraw/SVG/PNG governance flows.
- A full Simplified Chinese README that mirrors the English quick start,
  trust model, workflows, development commands, and project policies.
- Consumption-time `validate-knowledge-context` checks for the Selection lock,
  result hash, and exact ordered selected-entry projection.
- CI and release ancestry checks for the Selector source and latest reviewed
  implementation commits.

#### Changed

- The public surface now distinguishes one discoverability-only entry Skill
  from eight directly invocable workflow contracts; audit, verification,
  decision, planning, and gate authority remain separate.
- Dependabot now groups all Python version updates into one PR and caps routine
  Python and GitHub Actions update queues at two and one open PR respectively.
- GitHub workflows now use the pinned Node 24 releases of Checkout 7.0.1,
  Setup Python 7.0.0, and Dependency Review 5.0.0.
- `project-architecture-audit` now treats missing governance as a bootstrap
  condition and persists audits by default; Advisory mode requires an
  explicitly read-only request.
- The project, repository, installable plugin ID, release archive prefix, SBOM,
  and public tooling identity are now **Hengmu**. Pre-rename self-review
  artifacts retain their recorded identity as immutable internal evidence.
- The development lock now requires `pytest` 9.1.1 or newer within the 9.x
  series, removing the vulnerable 8.4.2 test-runner dependency.
- Runtime dependency bounds now require JSON Schema 4.26.0 and PyYAML 6.0.3,
  matching the verified lock files already used by installation and CI.
- Git-verified archived Selection locks remain historically readable but can no
  longer create new trusted Review, Decision, Plan, coverage, or Gate chains;
  current deterministic replay is required.

#### Fixed

- Profile construction now resolves facts stored at any depth under
  `.architecture/` from the repository root and records portable relative
  bindings instead of treating a per-run `reviews/inputs/` directory as the
  project.

## [0.4.2] - 2026-07-29

### Added

- Repository-facts schema `1.1` roles, role-aware Profile/Knowledge routing,
  and regression coverage so tests, examples, documentation, generated code,
  vendor trees, and benchmark fixtures cannot infer product architecture.
- Knowledge-selection schema `1.4` kind/maturity bindings, per-kind budgets,
  a source-anchored complete Selector Runtime Input Manifest, distinct project
  and plugin commits, current-runtime replay, safe archived Git-blob
  verification, and rejection of unverifiable locks from trusted chains.
- Compact model-facing Knowledge context sidecars that omit the full exclusion
  ledger while binding its machine-facing selection lock by SHA-256.
- Decision-intent namespaces for data-authority and plugin-runtime topology,
  preventing ambiguous `local-first` wording from loading unrelated client
  state guidance.
- A schema `1.5` Base/Full/Compressed behavior-benchmark treatment manifest,
  compact Skill assets, corpus-level declared-context proxy, and condition/
  manifest-bound execution provenance.
- Optional informational governance-run manifests and validation for high-risk
  Governed/Enforced trajectory records. They are deliberately excluded from
  the trusted Gate evidence chain.
- Advisory, Governed, and Enforced operating-mode guidance, plus a 0.4.2
  migration guide.
- A failure-driven Knowledge curation policy: new Golden knowledge must trace
  to a concrete decision-quality gap and add a representative regression.

### Changed

- The Solution Advisor Skill now keeps behavioral rules in its lean entry point
  and moves artifact-command detail into a focused reference.
- Gate policy schema `1.2` declares `product_mode`; its label cannot weaken or
  bypass deterministic Gate outcomes.
- Benchmark scoring reports tool-call telemetry when an invoked surface emits
  it, and distinguishes missing field-level usage telemetry from zero.

### Fixed

- Historical Knowledge selections are no longer re-evaluated with a future
  Selector or Knowledge tree; exact deterministic replay occurs only when the
  recorded creation runtime still matches.
- Python dependency inspection now parses normalized PEP 508 package names and
  applies exact aliases, avoiding `nextcloud-client`, `agentscope`, and
  `pgvector` substring false positives.

## [0.4.0] - 2026-07-29

### Added

- Twenty-one curated golden knowledge entries with named options, concrete
  operating mechanisms, failure and exit semantics, claim-to-source mappings,
  and maintainer curation provenance.
- A Greenfield Design Brief contract, template, validator, decision bindings,
  and Architecture Decision schema `1.3` path that does not manufacture a
  source review.
- Solution-decision benchmark observations and scoring for recommendation
  accuracy, over-design, trade-off coverage, knowledge citation validity,
  rejected-option explanations, migration actionability, and stability.
- A read-only Codex benchmark adapter with machine Rule IDs, canonical
  decision vocabulary, structured-output validation, and one bounded
  evidence-only correction that never receives ground truth.
- Benchmark schema `1.4` provenance that binds source, environment,
  dependencies, configuration, plugin manifest and Skill version, fixtures,
  runner and adapter bytes, reconstructible command templates, exact trial
  commands, external runtime fingerprints, and hash-verified execution logs.
- A Git-bound archived benchmark verification mode for cross-platform
  reviewers; strict current-runtime replay remains the default.
- Severity- and stage-aware verification policy: critical V3, high V2,
  medium/low V1, and V4 for risk acceptance and release.

### Changed

- Generated knowledge now defaults to draft and cannot become active without a
  non-generated curation record.
- Knowledge selection uses canonical domain IDs, includes `plugin-platform`,
  labels required/recommended/optional context, performs bounded one-hop
  relation expansion, and downweights generic reference-architecture matches.
- Knowledge validation rejects golden entries that are template-similar,
  omit named option trade-offs, or leave claims without authoritative sources.
- Backend API and web frontend domain guidance now cites relevant HTTP,
  OpenAPI, WCAG, and web-performance sources.
- Adversarial fixture paths and prose are outcome-neutral, with a regression
  test preventing expected decisions from leaking into model-visible inputs.
- Benchmark scores distinguish absent usage telemetry from actual zero
  token/cost consumption.
- Base-commit gates now require re-review only when a classified critical or
  security path changed after the reviewed commit; later governance-only
  records no longer create an impossible review/HEAD self-reference.
- An accepted `keep-current` decision with explicit migration slices,
  rollback, validation, and exact affected-path coverage now satisfies
  compatible migration governance without manufacturing a remediation plan
  for a non-risk Finding.

### Security

- Greenfield decisions bind the exact Design Brief and knowledge-selection
  bytes; remediation decisions retain verified-review provenance.
- Persistent risk acceptance and release evidence can no longer rely on the
  same global V1 verification floor as low-risk findings.

## [0.3.2] - 2026-07-29

### Fixed

- Made the benchmark command-rendering assertion compare against the native
  path representation so the cross-platform safety test passes on Windows
  without weakening its argument-boundary guarantee.

## [0.3.1] - 2026-07-29

### Fixed

- Added the Windows-only `colorama` dependency to the exact development lock
  so hash-enforced CI installation works on every supported runner.
- Bound SBOM generation, attestation, and release upload to one exact artifact
  path instead of passing an unexpanded glob to `actions/attest`.

## [0.3.0] - 2026-07-29

### Added

- Deterministic repository-facts inspection, provisional Profile construction,
  task-scoped knowledge selection, coverage validation, artifact
  fingerprinting, and safe legacy Review migration commands.
- Review, Finding, Architecture Decision, and Remediation Plan schema `1.2`
  bindings for facts, selected knowledge, critical flows, evidence
  fingerprints, finding fingerprints, assumptions, and migration slices.
- Ten Markdown/frontmatter Knowledge Packs containing 205 validated entries:
  foundations, domains, decision guides, architecture styles, patterns,
  technology profiles, reference architectures, migration guides,
  anti-patterns, and case studies.
- Knowledge manifest and entry schemas, relationship validation, source
  policy, freshness windows, stale-entry rejection, and explicit selection
  reasons and exclusions.
- Dedicated routing, knowledge-selection, decision-quality, false-positive,
  and artifact-validity evaluation corpora.
- Target-architecture, knowledge-authoring, 0.3 migration, and implementation
  documentation plus an accepted decision for the workflow/knowledge/script
  separation.

### Changed

- The public surface now contains exactly eight workflow Skills. Knowledge
  curation moved to `maintainer/skills/` because it is a release-maintenance
  role rather than an end-user architecture workflow.
- New project initialization records deterministic repository facts and keeps
  detected, declared, and inferred Profile inputs separate.
- New audits and decisions use schema `1.2`; schema `1.0` and `1.1` remain
  readable and trusted `1.1` artifacts retain their 0.2 compatibility path.
- Architecture knowledge is selected per repository, task, and Skill instead
  of loading every bundled catalog into context.
- Plugin and portable CLI version are now `0.3.0`.

### Security

- Legacy verified Reviews are migrated only as candidates. Migration cannot
  synthesize independent verification, critical-flow coverage, or current
  trust.
- Fact, Profile, selection, knowledge-entry, Finding, Review, Decision, Plan,
  and completion-evidence hashes are checked at their owning boundaries.

## [0.2.0] - 2026-07-28

### Added

- Architecture Solution Advisor and Architecture Knowledge Curator Skills.
- Eight machine-readable quality, style, pattern, technology, reference
  architecture, migration, domain, and decision-guide catalogs with 128
  sourced entries.
- Architecture Decision, Risk Acceptance, Rule Pack, Knowledge, Evidence
  Provider, and Benchmark schemas.
- Verified-review provenance bindings, verification levels, Finding
  fingerprints, Git evidence resolution, repository path containment, and
  machine-complete Rule Pack coverage.
- Contract, Finding, Change, and Release gate stages with exact, ancestor, and
  diff-aware freshness.
- Nineteen bundled core/domain Rule Packs plus validated repository-local
  organization Rule Packs.
- Eleven executable Evidence Provider adapters with shell-free invocation,
  executable/config/output hashing, timeout, safe environment propagation, and
  JSON/SARIF/JUnit structural validation.
- Role separation, human V3–V5 assurance requirements, deterministic evidence
  for V4–V5, and detached SSH review signatures at V5.
- Knowledge-bound three-option architecture decisions, hashed plan completion
  evidence, required-review enforcement, base-commit change classification,
  and review diffing.
- Ten adversarial architecture fixtures, repeated-trial stability, duration
  and optional usage metrics, deterministic benchmark scoring, and a
  caller-supplied forward-test harness.
- Fingerprint-bound baselines and waivers plus separately authorized,
  expiring risk acceptance.
- Fully hashed runtime/development locks, cross-platform checksum verification,
  license allow/deny audit, license-complete SPDX SBOM generation, dependency
  audit, SARIF output, and GitHub provenance/SBOM release attestations.

### Changed

- Trusted enforcement now requires artifact schema `1.1`; schema `1.0`
  remains readable for migration.
- Remediation planning consumes an accepted architecture decision instead of
  selecting technology and target architecture itself.
- CI now covers Python 3.11 and 3.13 on Ubuntu, macOS, and Windows.
- Plugin and portable CLI version are now `0.2.0`.

## [0.1.0] - 2026-07-28

### Added

- Seven focused architecture-governance Skills for project, AI-agent, mobile,
  portfolio, verification, remediation-planning, and quality-gate workflows.
- Versioned review, finding, profile, portfolio, remediation, baseline, and
  policy schemas.
- A portable CLI for initialization, validation, and deterministic policy
  evaluation.
- Repository validation, activation eval corpus, deterministic plugin
  packaging, CI, release automation, and open-source governance documents.
- A dogfooded project architecture profile with explicit constraints and
  critical flows.
