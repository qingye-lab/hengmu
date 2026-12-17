# Hengmu roadmap

This is the repository's canonical forward plan. Architecture Decisions in
[docs/decisions/](decisions/) record why durable choices were accepted,
[CHANGELOG.md](../CHANGELOG.md) records shipped behavior, and GitHub Issues may
track execution only when they link back to this file.

## Baseline (`v1.3.0`)

Through `v1.0.x`–`v1.2.1`, Hengmu established its local-first trust kernel,
strict Python 3.11–3.14 quality gates (68% runtime branch coverage, 90%
changed-line coverage, strict mypy, Ruff, exact hashed dependency locks, SPDX
2.3 SBOMs, and GitHub attestations), and the 211-entry ten-pack Markdown
Knowledge tree (`content_version` `2.1.0`).

`v1.3.0` (merged to `main` in PR #53 on 2026-12-16 and consolidated into
`v1.4.0` prior to tag publication) consolidated the runtime and dogfood
baseline that all subsequent work builds on:

- **Modular 11-module runtime**: split implementation into
  `resources/scripts/hengmu_runtime/` (`__init__`, `benchmark`, `cli`,
  `control_plane`, `decisions`, `foundation`, `gate`, `providers`, `reviews`,
  `selector_provenance`, `workflows`) behind the compatibility facade
  `resources/scripts/architecture_tool.py`, preserving all CLI paths, exit
  codes (`0`/`1`/`2`), and readable historical schemas.
- **Hardened evidence verification**: rejects inconsistent candidate identities,
  incomplete workflow Rule Packs, circular verification chains, failing or
  malformed structured provider outputs, offset-naive review timestamps, and
  unsafe `git cat-file --batch` framing; `seal-review` writes atomically and
  refuses to overwrite committed or existing destinations.
- **Full dogfood self-audit**: verifies Hengmu's own repository across all 31
  rules in 3 Rule Packs (`project-core`, `plugin-platform`,
  `test-automation-platform`) and all 6 declared critical flows, backed by
  content-addressed YAML/schema caching, batched Git blob reads, and
  deduplicated CI quality lanes.
- **Multi-file realistic benchmark and selector provenance**: adds a
  repository-only cross-file benchmark (`benchmarks/realistic/suite.yaml`) and
  opt-in Git input verification against `resources/selector-source.json`.
- **Dual-format portable builds and daily ergonomics**: reproduces native
  `codex` and portable `agent-plugins` ZIPs with SHA-256 checksums, SPDX 2.3
  SBOMs, and extracted smoke tests, alongside `doctor`, `init-design-brief`,
  `seal-review`, `render-report`, and `summarize-selection`.

## Product boundary with Rootloom

Hengmu and Rootloom operate as decoupled, complementary tools with one explicit
file-level handoff contract:

- **Hengmu owns durable post-merge governance**: architecture invariants,
  hard constraints, critical flows, accepted Architecture Decisions, expiring
  exceptions (waivers, baselines, risk acceptances), independent verification,
  and deterministic quality gates that must continue to hold *after* changes
  merge across commits.
- **Rootloom owns single-change execution**: task-level planning, diff-scoped
  implementation, and per-change code review inside active coding sessions.
- **Handoff relies strictly on `.architecture/brief.md`**: Hengmu exports a
  compact, read-only constraint brief via `architecture_tool.py brief` so
  Rootloom or any coding agent can read durable architectural boundaries with
  zero CLI runtime coupling. Neither tool embeds the other's orchestration loop.

## Phased forward plan

Each phase below has an independent acceptance gate. Later phases remain gated
on empirical evidence from earlier phases rather than calendar dates.

### `v1.4.0` — Behavioral Assurance & Finding Closure

Status: shipped as `v1.4.1` (`2026-12-17`; tag `v1.4.0` was blocked by hosted
Windows CI prior to GitHub Release publication and superseded by `v1.4.1`).

Delivered:

- **Three-arm dual-model ablation & realistic evidence**: executed the paired
  evaluation declared in
  [benchmarks/ablation/slim-arm-context-manifest.yaml](../benchmarks/ablation/slim-arm-context-manifest.yaml)
  comparing bare model (`base`), the preserved compressed Skill arm pinned at
  tag `archive/hengmu-slim-compressed-arm` (`compressed`), and synthesized
  `v1.4` `full` across `gpt-6.3-astra` and `claude-sonnet-5-5` (180 adversarial
  trials + 18 realistic multi-file trials; see
  [1.4.0 dual-model report](../benchmarks/reports/1.4.0-dual-model-ablation-and-realistic.md)
  and [docs/evaluation.md](evaluation.md)), recording zero false positives and
  zero over-design on the healthy fixtures alongside explicit remaining recall
  and severity-calibration gaps.
- **Data-driven Skill synthesis**: cut body prose across the four benchmarked
  Skills by 37.0% vs `v1.3.0` (`33,039 -> 20,813` chars) while preserving
  byte-identical routing frontmatter, reference contracts, role separation,
  severity calibration, and required `case-study.*` Knowledge citation
  discipline.
- **Backward-compatible cross-commit Finding tracking**: preserved all existing
  `v1.x` `finding_fingerprint` digests, historical reviews, waivers, baselines,
  and risk acceptances bit-for-bit while adding a pure deterministic
  `stable_finding_key` (excluding `severity`, `commit`, and `blob_sha`),
  optional `calibrated_severity` gating with fail-closed escalation checks,
  and `review-diff` cross-commit correlation.
- **Read-only constraint brief foundation**: shipped `architecture_tool.py brief`
  (Markdown and JSON output with atomic write guards) ahead of `v1.5.0`
  `.architecture/brief.md` standardization.

Remaining carry-over into `v1.5.0+`:

- automated remediation-status back-links across reviews and further pruning of
  unbenchmarked Knowledge prose guided by follow-up empirical runs.

### `v1.5.0` — Frictionless Governance & Brief Handoff

Status: planned; gated on `v1.4.0` evidence.

Goals:

- **Zero-pollution read-only review default**: make exploratory and casual
  audits non-mutating by default so running an audit never writes unexpected
  files into a repository unless Governed/Enforced persistence is explicitly
  requested (evolving [docs/governance-modes.md](governance-modes.md) cleanly).
- **Active vs. archive governance separation**: separate active control-plane
  artifacts from immutable historical review/evidence archives while preserving
  `validate-history-anchors` integrity and full historical auditability.
- **`.architecture/brief.md` constraint brief handoff**: standardize read-only
  brief generation (`architecture_tool.py brief --project <dir>`) exporting
  `schema_version`, `repository_head`, `latest_review_commit`, `freshness`,
  `active_decisions`, `hard_constraints`, `critical_flows`,
  `active_exceptions`, and `unresolved_gaps` with zero silent constraint loss
  and explicit `unknown`/`missing` evidence labeling for Rootloom and any
  coding agent.

Independent acceptance gate:

- verified zero-side-effect default inspection path on uninitialized
  repositories;
- backward-compatible active/archive resolution for existing `.architecture/`
  trees;
- end-to-end validation of `.architecture/brief.md` consumption without CLI
  dependency on the consumer side.

### `v1.6.0` — Executable Architecture Contracts Pilot

Status: planned; gated on `v1.5.0`.

Goals:

- **Decision ↔ Contract ↔ Checker binding**: connect accepted Architecture
  Decisions to declarative contract bindings backed by **existing external
  checkers** (for example `import-linter`, `dependency-cruiser`, or `semgrep`)
  invoked through Hengmu's non-shell Evidence Provider contract. Hengmu will
  **not** build or maintain a custom general-purpose multi-language parser.
- **Three high-determinism pilot rule categories**:
  1. module dependency direction and layer boundaries;
  2. controlled egress across external/trust boundaries (network, storage,
     secrets, and tool execution exits);
  3. public contract compatibility (exported schemas, CLI/API contracts, and
     versioned interfaces).

Independent acceptance gate:

- deterministic contract-to-checker execution verified on real repositories for
  all three pilot categories;
- structured provider output validation remains fail-closed with zero custom
  language parser sprawl.

### `v2.0.0` (Conditional Trigger) — Breaking Schema & Contract Major

Status: conditional; not scheduled speculatively.

Trigger conditions (all must hold):

- executable architecture contracts from `v1.6.0` have operated stably in at
  least two real projects; and
- schema or contract evolution genuinely requires an incompatible breaking
  change that cannot be expressed as a compatible `1.x` addition (see
  [docs/compatibility.md](compatibility.md)).

Required deliverables if triggered: automated migration tooling, explicit
coexistence period for `1.x` history, and documented artifact-level rollback.

### `v2.1.0` (Conditional Trigger) — Trusted Incremental Reuse

Status: conditional; gated on shadow-mode proof.

Hengmu currently enforces a strict safety boundary in
`resources/scripts/hengmu_runtime/reviews.py` (`plan_review_execution`): prior
verified assessments are context-only and never pass a current review without
explicit reassessment. Incremental reuse of prior rule or critical-flow
assessments may be enabled **only after** shadow-mode execution compared
against full reviews demonstrates **zero missed critical or high-severity
findings** across representative change sets.

## Long-horizon conditional pool (not near-term goals)

The following items are explicitly deferred outside near-term milestones and
require concrete external demand plus an accepted Architecture Decision before
implementation:

- **`v2.2` Multi-agent collaboration**: Hengmu supplies durable constraint
  briefs and deterministic verification/gate primitives only; multi-agent
  scheduling and orchestration remain the responsibility of the host client or
  an external Agent Orchestration Runtime (AOR).
- **`v2.3` Production outcome attribution**: deferred; near-term Decisions
  record expected benefits and revisit conditions only as structured ADR fields
  rather than introducing runtime telemetry pipelines.
- **`v2.4` Cross-repository portfolio intelligence**: conditional on sustained
  multi-repository governance usage beyond current `.architecture-portfolio/`
  snapshot aggregation.
- **`v3.0` Open protocol / MCP server**: conditional strictly on demonstrated
  real external ecosystem consumers that cannot be served by local files and
  the portable CLI.

## Local-first guardrails

Unless superseded by a new accepted Architecture Decision, Hengmu keeps the
following outside its product boundary (consistent with
[docs/assurance-model.md](assurance-model.md)):

- hosted dashboards, mandatory network access, telemetry streams, or
  multi-tenant SaaS control planes;
- automatic mutation of audited product code;
- autonomous approval of risk acceptances, waivers, or release gates;
- unverified model output acting as a deterministic build gate.
