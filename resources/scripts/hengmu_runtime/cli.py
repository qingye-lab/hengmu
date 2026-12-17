"""Command-line interface parser and dispatcher for architecture_tool."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from build_project_profile import ProfileBuildError, build_profile
from inspect_repository import InspectionError, inspect_repository
from knowledge_model import KnowledgeError
from select_knowledge import (
    SelectionError,
    knowledge_context,
    parse_kind_budget,
    select_knowledge,
)

from hengmu_runtime.benchmark import score_benchmark
from hengmu_runtime.control_plane import (
    init_portfolio,
    init_project,
    prepare_project_audit,
    validate_portfolio,
    validate_project,
    validate_risk_acceptances,
)
from hengmu_runtime.decisions import (
    decision_knowledge_snapshot,
    validate_decision,
    validate_design_brief,
    validate_plan,
)
from hengmu_runtime.foundation import (
    TOOL_VERSION,
    ArchitectureError,
    _facade_fn,
    _load_yaml,
    _validate_file,
    canonical_sha256,
    file_sha256,
    finding_fingerprint,
    require_within_root,
    stable_finding_key,
    write_yaml,
)
from hengmu_runtime.gate import (
    gate_greenfield,
    gate_portfolio,
    gate_project,
    gate_result_to_sarif,
    print_gate_result,
)
from hengmu_runtime.providers import (
    evidence_provider_status,
    run_evidence_provider,
    validate_evidence_run,
)
from hengmu_runtime.reviews import (
    plan_review_execution,
    review_bindings,
    review_diff,
    seal_review,
    validate_governance_run,
    validate_history_anchors,
    validate_review,
    verify_review_evidence,
    verify_review_signature,
)
from hengmu_runtime.selector_provenance import (
    validate_knowledge,
    validate_knowledge_context_artifact,
    validate_knowledge_selection_artifact,
)
from hengmu_runtime.workflows import (
    build_architecture_brief,
    doctor_project,
    init_design_brief,
    render_architecture_brief_markdown,
    render_review_report,
    summarize_knowledge_selection,
    write_architecture_brief,
)


def append_repeatable(parser: argparse.ArgumentParser, flag: str, dest: str) -> None:
    parser.add_argument(flag, dest=dest, action="append", default=[])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Manage architecture profiles, reviews, and quality gates."
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {TOOL_VERSION}",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    prepare_project = subparsers.add_parser(
        "prepare-project-audit",
        help=(
            "Create a facts-derived .architecture control plane when missing, "
            "or validate and reuse the existing one."
        ),
    )
    prepare_project.add_argument("--repo", default=".")
    prepare_project.add_argument("--name")
    prepare_project.add_argument("--id", dest="project_id")

    project = subparsers.add_parser(
        "init-project",
        help="Create .architecture configuration without overwriting existing files.",
    )
    project.add_argument("--repo", default=".")
    project.add_argument("--name")
    project.add_argument("--id", dest="project_id")
    project.add_argument(
        "--lifecycle",
        choices=["experimental", "active", "maintenance", "retiring"],
        default="active",
    )
    project.add_argument(
        "--criticality",
        choices=["low", "medium", "high", "mission-critical"],
        default="medium",
    )
    project.add_argument(
        "--data-classification",
        choices=["public", "internal", "confidential", "restricted", "mixed"],
        default="internal",
    )
    append_repeatable(project, "--type", "types")
    append_repeatable(project, "--owner", "owners")
    append_repeatable(project, "--quality", "qualities")
    append_repeatable(project, "--review", "reviews")
    append_repeatable(project, "--rule-pack", "rule_packs")

    inspect_parser = subparsers.add_parser(
        "inspect-repository",
        help="Write deterministic repository facts without architecture judgments.",
    )
    inspect_parser.add_argument("--repo", default=".")
    inspect_parser.add_argument("--output", required=True)
    append_repeatable(inspect_parser, "--scope", "scopes")
    inspect_parser.add_argument("--force", action="store_true")

    build_profile_parser = subparsers.add_parser(
        "build-profile",
        help="Build a sourced project profile from repository facts.",
    )
    build_profile_parser.add_argument("--facts", required=True)
    build_profile_parser.add_argument("--declared")
    build_profile_parser.add_argument("--output", required=True)
    build_profile_parser.add_argument("--force", action="store_true")

    select_parser = subparsers.add_parser(
        "select-knowledge",
        help="Select a bounded, explainable set of Markdown knowledge entries.",
    )
    select_parser.add_argument("--facts", required=True)
    select_parser.add_argument("--profile")
    select_parser.add_argument("--task", required=True)
    select_parser.add_argument("--skill", required=True)
    select_parser.add_argument("--max-entries", type=int, default=24)
    select_parser.add_argument(
        "--kind-budget",
        action="append",
        default=[],
        type=parse_kind_budget,
        metavar="KIND=LIMIT",
    )
    select_parser.add_argument("--maintainer", action="store_true")
    append_repeatable(select_parser, "--include", "includes")
    append_repeatable(select_parser, "--exclude", "excludes")
    append_repeatable(
        select_parser,
        "--decision-intent",
        "decision_intents",
    )
    select_parser.add_argument("--output", required=True)
    select_parser.add_argument(
        "--context-output",
        help="Also write the compact model-facing selected-Knowledge sidecar.",
    )
    select_parser.add_argument(
        "--allow-stale-knowledge",
        action="store_true",
        help=(
            "Warn instead of failing when selected knowledge entries exceed "
            "review_after_days in an aged installed plugin snapshot."
        ),
    )
    select_parser.add_argument(
        "--verify-source-anchor",
        action="store_true",
        help=(
            "Fail closed unless every Selector implementation input matches "
            "the anchored commit in resources/selector-source.json."
        ),
    )
    select_parser.add_argument("--force", action="store_true")

    portfolio = subparsers.add_parser(
        "init-portfolio",
        help="Create .architecture-portfolio configuration.",
    )
    portfolio.add_argument("--root", default=".")
    portfolio.add_argument("--name")
    portfolio.add_argument("--id", dest="portfolio_id")
    portfolio.add_argument("--review-horizon-months", type=int, default=12)
    append_repeatable(portfolio, "--owner", "owners")

    validate_project_parser = subparsers.add_parser(
        "validate-project",
        help="Validate project configuration and review artifacts.",
    )
    validate_project_parser.add_argument("root", nargs="?", default=".")

    validate_portfolio_parser = subparsers.add_parser(
        "validate-portfolio",
        help="Validate portfolio configuration and review artifacts.",
    )
    validate_portfolio_parser.add_argument("root", nargs="?", default=".")

    validate_review_parser = subparsers.add_parser(
        "validate-review",
        help="Validate one candidate or verified review.",
    )
    validate_review_parser.add_argument("path")
    validate_review_parser.add_argument("--project")
    validate_review_parser.add_argument(
        "--historical",
        action="store_true",
        help=(
            "Validate an existing historical chain without allowing it to create "
            "new trusted downstream artifacts."
        ),
    )
    validate_review_parser.add_argument(
        "--allow-stale-knowledge",
        action="store_true",
        help=(
            "Permit bundled knowledge entries past review_after_days when "
            "validating against an aged installed plugin snapshot."
        ),
    )

    validate_selection_parser = subparsers.add_parser(
        "validate-knowledge-selection",
        help="Validate one selected-knowledge artifact and optional source bindings.",
    )
    validate_selection_parser.add_argument("path")
    validate_selection_parser.add_argument("--facts")
    validate_selection_parser.add_argument("--profile")
    validate_selection_parser.add_argument(
        "--read-only",
        action="store_true",
        help=(
            "Permit an unresolvable historical Runtime lock for inspection only; "
            "never use this mode for a trusted Review, Decision, or Gate."
        ),
    )
    validate_selection_parser.add_argument(
        "--require-current-runtime",
        action="store_true",
        help="Require deterministic replay by the current Selector Runtime.",
    )
    validate_selection_parser.add_argument(
        "--allow-stale-knowledge",
        action="store_true",
        help=(
            "Permit bundled knowledge entries past review_after_days when "
            "validating against an aged installed plugin snapshot."
        ),
    )

    validate_context_parser = subparsers.add_parser(
        "validate-knowledge-context",
        help="Validate a compact context as the exact projection of its Selection.",
    )
    validate_context_parser.add_argument("path")
    validate_context_parser.add_argument("--selection", required=True)
    validate_context_parser.add_argument("--facts")
    validate_context_parser.add_argument("--profile")
    validate_context_parser.add_argument(
        "--historical",
        action="store_true",
        help="Permit a Git-verified archived Selection for historical inspection.",
    )
    validate_context_parser.add_argument(
        "--allow-stale-knowledge",
        action="store_true",
        help=(
            "Permit bundled knowledge entries past review_after_days when "
            "validating against an aged installed plugin snapshot."
        ),
    )

    validate_governance_run_parser = subparsers.add_parser(
        "validate-governance-run",
        help=(
            "Validate an informational high-risk governance run record; "
            "it is not gate evidence."
        ),
    )
    validate_governance_run_parser.add_argument("path")
    validate_governance_run_parser.add_argument(
        "--project",
        help="Repository root used only to check declared paths stay contained.",
    )

    coverage_parser = subparsers.add_parser(
        "validate-coverage",
        help="Validate trusted Rule Pack, critical-flow, and knowledge coverage.",
    )
    coverage_parser.add_argument("--project", required=True)
    coverage_parser.add_argument("--review", required=True)
    coverage_parser.add_argument("--allow-candidates", action="store_true")
    coverage_parser.add_argument("--historical", action="store_true")
    coverage_parser.add_argument(
        "--allow-stale-knowledge",
        action="store_true",
        help="Permit expired selected entries for offline coverage inspection.",
    )

    fingerprint_parser = subparsers.add_parser(
        "fingerprint-artifact",
        help="Print canonical, file, and Finding fingerprints.",
    )
    fingerprint_parser.add_argument("path")
    fingerprint_parser.add_argument("--subject-id")

    validate_plan_parser = subparsers.add_parser(
        "validate-plan",
        help="Validate one remediation plan.",
    )
    validate_plan_parser.add_argument("path")
    plan_source = validate_plan_parser.add_mutually_exclusive_group()
    plan_source.add_argument("--review")
    plan_source.add_argument("--design-brief")
    validate_plan_parser.add_argument("--decision")
    validate_plan_parser.add_argument(
        "--project",
        help="Repository root used to resolve completion evidence.",
    )
    validate_plan_parser.add_argument("--historical", action="store_true")

    validate_design_brief_parser = subparsers.add_parser(
        "validate-design-brief",
        help="Validate one Greenfield architecture design brief.",
    )
    validate_design_brief_parser.add_argument("path")
    validate_design_brief_parser.add_argument(
        "--project",
        help="Repository root used to verify approval authority and evidence.",
    )
    validate_design_brief_parser.add_argument("--historical", action="store_true")

    validate_decision_parser = subparsers.add_parser(
        "validate-decision",
        help="Validate a remediation or Greenfield architecture decision.",
    )
    validate_decision_parser.add_argument("path")
    decision_source = validate_decision_parser.add_mutually_exclusive_group()
    decision_source.add_argument("--review")
    decision_source.add_argument("--design-brief")
    validate_decision_parser.add_argument(
        "--project",
        help="Repository root used to validate Profile quality attributes.",
    )
    validate_decision_parser.add_argument("--require-accepted", action="store_true")
    validate_decision_parser.add_argument("--historical", action="store_true")

    history_parser = subparsers.add_parser(
        "validate-history-anchors",
        help="Require selector-source and reviewed implementation commits in HEAD.",
    )
    history_parser.add_argument("root", nargs="?", default=".")
    history_parser.add_argument("--review")
    history_parser.add_argument(
        "--verify-selector-inputs",
        action="store_true",
        help=(
            "Fail closed when current Selector implementation inputs drift "
            "from the anchored commit in resources/selector-source.json."
        ),
    )

    validate_acceptance_parser = subparsers.add_parser(
        "validate-risk-acceptances",
        help="Validate a risk-acceptance registry.",
    )
    validate_acceptance_parser.add_argument("path")

    subparsers.add_parser(
        "validate-knowledge",
        help="Validate bundled knowledge, rules, providers, and freshness.",
    )

    provider_status_parser = subparsers.add_parser(
        "evidence-providers",
        help="List configured evidence providers, detection, and readiness.",
    )
    provider_status_parser.add_argument("--project", default=".")

    provider_run_parser = subparsers.add_parser(
        "run-evidence-provider",
        help="Run one enabled provider without a shell and bind its outputs.",
    )
    provider_run_parser.add_argument("--project", default=".")
    provider_run_parser.add_argument("--provider", required=True)
    provider_run_parser.add_argument("--output", type=Path)

    validate_provider_run_parser = subparsers.add_parser(
        "validate-evidence-run",
        help="Validate a provider run and its captured output hashes.",
    )
    validate_provider_run_parser.add_argument("path")
    validate_provider_run_parser.add_argument("--project", default=".")
    validate_provider_run_parser.add_argument(
        "--require-passed",
        action="store_true",
    )

    signature_parser = subparsers.add_parser(
        "verify-review-signature",
        help="Verify a trusted review's detached SSH signature against policy.",
    )
    signature_parser.add_argument("--project", default=".")
    signature_parser.add_argument("--review", required=True)

    verify_evidence_parser = subparsers.add_parser(
        "verify-evidence",
        help=(
            "Resolve review evidence against Git objects "
            "(confirmed, and candidates on candidate reviews)."
        ),
    )
    verify_evidence_parser.add_argument("--repo", required=True)
    verify_evidence_parser.add_argument("--review", required=True)
    verify_evidence_parser.add_argument(
        "--include-candidates",
        action="store_true",
        help="Also verify candidate findings regardless of review verification_state.",
    )

    bindings_parser = subparsers.add_parser(
        "review-bindings",
        help="Print hashes and identities needed to bind a verified review.",
    )
    bindings_parser.add_argument("--project", required=True)
    bindings_parser.add_argument("--candidate", required=True)

    seal_parser = subparsers.add_parser(
        "seal-review",
        help=(
            "Deterministically compute hashes, Git blob SHAs, fingerprints, "
            "and summary counts for a review, validating before writing."
        ),
    )
    seal_parser.add_argument("--project", required=True)
    seal_parser.add_argument("--review", required=True)
    seal_target = seal_parser.add_mutually_exclusive_group(required=True)
    seal_target.add_argument("--output", help="Write sealed review to this path.")
    seal_target.add_argument(
        "--in-place",
        action="store_true",
        help="Atomically overwrite the input review after validation passes.",
    )
    seal_parser.add_argument("--historical", action="store_true")
    seal_parser.add_argument(
        "--allow-stale-knowledge",
        action="store_true",
        help=(
            "Permit bundled knowledge entries past review_after_days when "
            "sealing against an aged installed plugin snapshot."
        ),
    )

    execution_plan_parser = subparsers.add_parser(
        "plan-review-execution",
        help=(
            "Build a deterministic review execution payload bound to a verified "
            "prior review and explicit change scope."
        ),
    )
    execution_plan_parser.add_argument("--project", required=True)
    execution_plan_parser.add_argument("--review", required=True)
    execution_plan_parser.add_argument("--base-commit", required=True)
    execution_plan_parser.add_argument("--scope", action="append", required=True)

    diff_parser = subparsers.add_parser(
        "review-diff",
        help="Compare findings and rule coverage between two valid reviews.",
    )
    diff_parser.add_argument("--before", required=True)
    diff_parser.add_argument("--after", required=True)
    diff_parser.add_argument(
        "--project",
        help="Strictly validate both reviews against this project.",
    )

    decision_bindings_parser = subparsers.add_parser(
        "decision-bindings",
        help="Print source-context and knowledge hashes for an architecture decision.",
    )
    decision_bindings_parser.add_argument("--project", required=True)
    binding_source = decision_bindings_parser.add_mutually_exclusive_group(
        required=True
    )
    binding_source.add_argument("--review")
    binding_source.add_argument("--design-brief")
    decision_bindings_parser.add_argument(
        "--knowledge-selection",
        help=(
            "Selection artifact for a 1.2 decision; defaults to the source "
            "review's selection."
        ),
    )

    benchmark_parser = subparsers.add_parser(
        "benchmark-score",
        help="Score a behavior benchmark run against ground truth.",
    )
    benchmark_parser.add_argument("--ground-truth", required=True)
    benchmark_parser.add_argument("--run", required=True)
    benchmark_parser.add_argument(
        "--runtime-verification",
        choices=["strict", "archived"],
        default="strict",
        help=(
            "Require current-host runtime identity, or verify immutable archived "
            "run/log bytes while reporting current-host mismatches."
        ),
    )
    benchmark_parser.add_argument(
        "--artifact-commit",
        help="Git commit that immutably contains the run and execution log.",
    )
    benchmark_parser.add_argument(
        "--output",
        type=Path,
        help="Also write the score as deterministic UTF-8 JSON.",
    )

    gate = subparsers.add_parser(
        "gate",
        help="Evaluate a verified review against deterministic policy.",
    )
    gate_target = gate.add_mutually_exclusive_group()
    gate_target.add_argument("--project")
    gate_target.add_argument("--portfolio")
    gate_source = gate.add_mutually_exclusive_group()
    gate_source.add_argument("--review")
    gate_source.add_argument(
        "--decision",
        help="Gate a Greenfield Design Brief -> Decision -> Plan chain.",
    )
    gate.add_argument(
        "--base-commit",
        help="Classify the change from this ancestor to HEAD.",
    )
    gate.add_argument(
        "--stage",
        choices=["all", "contract", "finding", "change", "release"],
        default="all",
    )
    gate.add_argument("--json", action="store_true", dest="json_output")
    gate.add_argument(
        "--sarif-output",
        type=Path,
        help="Write GitHub-compatible SARIF 2.1.0 results to this path.",
    )

    doctor_parser = subparsers.add_parser(
        "doctor",
        help="Run a read-only health check on a repository's governance setup.",
    )
    doctor_parser.add_argument("--project", default=".")

    brief_init_parser = subparsers.add_parser(
        "init-design-brief",
        help="Scaffold a schema-valid draft Greenfield Design Brief 1.1.",
    )
    brief_init_parser.add_argument("--project", default=".")
    brief_init_parser.add_argument("--id", dest="brief_id", required=True)
    brief_init_parser.add_argument("--objective", required=True)
    brief_init_parser.add_argument(
        "--mode",
        dest="design_mode",
        choices=["open", "constrained"],
        default="open",
    )
    append_repeatable(brief_init_parser, "--author", "authors")
    brief_init_parser.add_argument("--output", type=Path)
    brief_init_parser.add_argument("--force", action="store_true")

    report_parser = subparsers.add_parser(
        "render-report",
        help="Render a concise human-first Markdown report with folded provenance.",
    )
    report_parser.add_argument("--review", required=True)
    report_parser.add_argument("--output", type=Path)
    report_parser.add_argument("--force", action="store_true")

    selection_summary_parser = subparsers.add_parser(
        "summarize-selection",
        help="Print a lossless reason-grouped summary of a Knowledge Selection lock.",
    )
    selection_summary_parser.add_argument("--selection", required=True)

    brief_parser = subparsers.add_parser(
        "brief",
        help=(
            "Export a compact, read-only architectural constraint brief from "
            ".architecture/ for humans and coding agents."
        ),
    )
    brief_parser.add_argument("--project", default=".")
    brief_parser.add_argument(
        "--output",
        type=Path,
        help="Write the brief to this path instead of stdout.",
    )
    brief_parser.add_argument(
        "--format",
        dest="output_format",
        choices=["markdown", "json"],
        default="markdown",
        help="Output format (default: markdown).",
    )
    brief_parser.add_argument(
        "--force",
        action="store_true",
        help="Allow overwriting an existing non-default output file.",
    )
    return parser


def run(args: argparse.Namespace) -> int:
    if args.command == "prepare-project-audit":
        target, initialized = prepare_project_audit(args)
        action = "Initialized" if initialized else "Validated existing"
        print(f"{action} project architecture configuration: {target}")
        return 0
    if args.command == "init-project":
        target = init_project(args)
        print(f"Initialized project architecture configuration: {target}")
        return 0
    if args.command == "init-portfolio":
        if not 1 <= args.review_horizon_months <= 60:
            raise ArchitectureError("--review-horizon-months must be between 1 and 60")
        target = init_portfolio(args)
        print(f"Initialized portfolio architecture configuration: {target}")
        return 0
    if args.command == "inspect-repository":
        output = Path(args.output).expanduser().resolve()
        if output.exists() and not args.force:
            raise ArchitectureError(
                f"Refusing to overwrite existing output without --force: {output}"
            )
        payload = inspect_repository(
            Path(args.repo),
            scope_values=args.scopes or None,
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        write_yaml(output, payload)
        print(f"Repository facts written: {output}")
        return 0
    if args.command == "build-profile":
        output = Path(args.output).expanduser().resolve()
        if output.exists() and not args.force:
            raise ArchitectureError(
                f"Refusing to overwrite existing output without --force: {output}"
            )
        payload = build_profile(
            Path(args.facts),
            declared_path=Path(args.declared) if args.declared else None,
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        write_yaml(output, payload)
        print(f"Project profile written: {output}")
        return 0
    if args.command == "select-knowledge":
        output = Path(args.output).expanduser().resolve()
        if output.exists() and not args.force:
            raise ArchitectureError(
                f"Refusing to overwrite existing output without --force: {output}"
            )
        context_output = (
            Path(args.context_output).expanduser().resolve()
            if args.context_output
            else None
        )
        if context_output is not None and context_output.exists() and not args.force:
            raise ArchitectureError(
                "Refusing to overwrite existing context output without --force: "
                f"{context_output}"
            )
        kind_budgets: dict[str, int] = {}
        for kind, limit in args.kind_budget:
            if kind in kind_budgets:
                raise ArchitectureError(f"Duplicate knowledge kind budget: {kind}")
            kind_budgets[kind] = limit
        payload = select_knowledge(
            Path(args.facts),
            profile_path=Path(args.profile) if args.profile else None,
            task=args.task,
            skill=args.skill,
            maximum_entries=args.max_entries,
            includes=args.includes,
            excludes=args.excludes,
            kind_budgets=kind_budgets,
            maintainer_mode=args.maintainer,
            decision_intents=args.decision_intents,
            allow_stale=bool(getattr(args, "allow_stale_knowledge", False)),
            verify_source_anchor=bool(getattr(args, "verify_source_anchor", False)),
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        write_yaml(output, payload)
        if context_output is not None:
            context_output.parent.mkdir(parents=True, exist_ok=True)
            write_yaml(
                context_output,
                knowledge_context(
                    payload,
                    selection_lock_sha256=file_sha256(output),
                ),
            )
        print(
            f"Knowledge selection written: {output} "
            f"({payload['budget']['selected_entries']} entries)"
        )
        if context_output is not None:
            print(f"Knowledge context written: {context_output}")
        return 0
    if args.command == "validate-project":
        validated = validate_project(Path(args.root))
        print(f"Project architecture configuration is valid ({len(validated)} files).")
        return 0
    if args.command == "validate-portfolio":
        validated = validate_portfolio(Path(args.root))
        print(
            f"Portfolio architecture configuration is valid ({len(validated)} files)."
        )
        return 0
    if args.command == "validate-review":
        allow_stale = getattr(args, "allow_stale_knowledge", False)
        if args.project:
            project_root = Path(args.project).resolve()
            profile = _validate_file(
                project_root / ".architecture" / "profile.yaml",
                "project-profile.schema.json",
            )
            if allow_stale:
                _facade_fn("validate_review", validate_review)(
                    Path(args.path).resolve(),
                    rule_pack_ids=profile["project"]["rule_packs"],
                    strict_trust=True,
                    repository_root=project_root,
                    require_current_selection=not args.historical,
                    allow_stale_knowledge=True,
                )
            else:
                _facade_fn("validate_review", validate_review)(
                    Path(args.path).resolve(),
                    rule_pack_ids=profile["project"]["rule_packs"],
                    strict_trust=True,
                    repository_root=project_root,
                    require_current_selection=not args.historical,
                )
        elif allow_stale:
            _facade_fn("validate_review", validate_review)(
                Path(args.path).resolve(),
                allow_stale_knowledge=True,
            )
        else:
            _facade_fn("validate_review", validate_review)(Path(args.path).resolve())
        print("Architecture review is valid.")
        return 0
    if args.command == "validate-knowledge-selection":
        if args.read_only and args.require_current_runtime:
            raise ArchitectureError(
                "--read-only and --require-current-runtime are mutually exclusive"
            )
        if getattr(args, "allow_stale_knowledge", False):
            _facade_fn(
                "validate_knowledge_selection_artifact",
                validate_knowledge_selection_artifact,
            )(
                Path(args.path).resolve(),
                facts_path=Path(args.facts).resolve() if args.facts else None,
                profile_path=Path(args.profile).resolve() if args.profile else None,
                require_trusted_runtime=not args.read_only,
                require_current_runtime=args.require_current_runtime,
                allow_stale_knowledge=True,
            )
        else:
            _facade_fn(
                "validate_knowledge_selection_artifact",
                validate_knowledge_selection_artifact,
            )(
                Path(args.path).resolve(),
                facts_path=Path(args.facts).resolve() if args.facts else None,
                profile_path=Path(args.profile).resolve() if args.profile else None,
                require_trusted_runtime=not args.read_only,
                require_current_runtime=args.require_current_runtime,
            )
        print("Knowledge selection is valid.")
        return 0
    if args.command == "validate-knowledge-context":
        if getattr(args, "allow_stale_knowledge", False):
            validate_knowledge_context_artifact(
                Path(args.path).resolve(),
                Path(args.selection).resolve(),
                facts_path=Path(args.facts).resolve() if args.facts else None,
                profile_path=Path(args.profile).resolve() if args.profile else None,
                require_current_runtime=not args.historical,
                allow_stale_knowledge=True,
            )
        else:
            validate_knowledge_context_artifact(
                Path(args.path).resolve(),
                Path(args.selection).resolve(),
                facts_path=Path(args.facts).resolve() if args.facts else None,
                profile_path=Path(args.profile).resolve() if args.profile else None,
                require_current_runtime=not args.historical,
            )
        print("Knowledge context is valid and exactly matches its Selection.")
        return 0
    if args.command == "validate-governance-run":
        validate_governance_run(
            Path(args.path).resolve(),
            project_root=(Path(args.project).resolve() if args.project else None),
        )
        print("Informational governance run is valid.")
        return 0
    if args.command == "validate-coverage":
        project_root = Path(args.project).resolve()
        profile = _validate_file(
            project_root / ".architecture" / "profile.yaml",
            "project-profile.schema.json",
        )
        review_path = Path(args.review)
        if not review_path.is_absolute():
            review_path = project_root / review_path
        review = _facade_fn("validate_review", validate_review)(
            review_path.resolve(),
            rule_pack_ids=profile["project"]["rule_packs"],
            strict_trust=True,
            repository_root=project_root,
            require_current_selection=not args.historical,
            allow_stale_knowledge=args.allow_stale_knowledge,
        )
        if (
            not args.allow_candidates
            and review["review"]["verification_state"] != "verified"
        ):
            raise ArchitectureError(
                f"{review_path} is a candidate review; verified coverage is required"
            )
        if not review.get("coverage_complete"):
            raise ArchitectureError(f"{review_path} declares incomplete coverage")
        print(
            "Architecture coverage is valid "
            f"({len(review['coverage'])} rules, "
            f"{len(review.get('critical_flow_coverage', []))} critical flows, "
            f"{len(review.get('selected_knowledge', []))} knowledge entries)."
        )
        return 0
    if args.command == "fingerprint-artifact":
        artifact_path = Path(args.path).resolve()
        payload = _load_yaml(artifact_path)
        result: dict[str, Any] = {
            "path": str(artifact_path),
            "file_sha256": file_sha256(artifact_path),
            "canonical_sha256": canonical_sha256(payload),
        }
        if "review" in payload:
            subject = payload["review"]["subject"]["id"]
            result["kind"] = "review"
            result["artifact_id"] = payload["review"]["id"]
            result["findings"] = [
                {
                    "id": finding["id"],
                    "fingerprint": finding_fingerprint(subject, finding),
                    "evidence_fingerprint": canonical_sha256(finding["evidence"]),
                    "stable_key": stable_finding_key(finding),
                }
                for finding in payload["findings"]
            ]
        elif "decision" in payload:
            result["kind"] = "architecture-decision"
            result["artifact_id"] = payload["decision"]["id"]
        elif "plan" in payload:
            result["kind"] = "remediation-plan"
            result["artifact_id"] = payload["plan"]["id"]
        elif "id" in payload and "rule_id" in payload:
            if not args.subject_id:
                raise ArchitectureError("A standalone Finding requires --subject-id")
            result["kind"] = "finding"
            result["artifact_id"] = payload["id"]
            result["finding_fingerprint"] = finding_fingerprint(
                args.subject_id,
                payload,
            )
            result["evidence_fingerprint"] = canonical_sha256(payload["evidence"])
            result["stable_key"] = stable_finding_key(payload)
        else:
            result["kind"] = "generic-artifact"
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if args.command == "validate-plan":
        plan_path = Path(args.path).resolve()
        if args.project is None and not args.historical:
            plan_payload = _load_yaml(plan_path)
            if (
                plan_payload.get("schema_version") == "1.3"
                and plan_payload.get("plan", {}).get("plan_kind")
                == "greenfield-implementation"
            ):
                raise ArchitectureError(
                    "Current Greenfield Plan 1.3 validation requires --project "
                    "to verify project-relative source and Knowledge bindings"
                )
        _facade_fn("validate_plan", validate_plan)(
            plan_path,
            review_path=Path(args.review).resolve() if args.review else None,
            decision_path=Path(args.decision).resolve() if args.decision else None,
            design_brief_path=(
                Path(args.design_brief).resolve() if args.design_brief else None
            ),
            repository_root=(Path(args.project).resolve() if args.project else None),
            allow_unverifiable_historical=args.historical,
            require_current_selection=not args.historical,
        )
        print("Architecture remediation plan is valid.")
        return 0
    if args.command == "validate-design-brief":
        _facade_fn("validate_design_brief", validate_design_brief)(
            Path(args.path).resolve(),
            repository_root=(Path(args.project).resolve() if args.project else None),
            allow_unverifiable_historical=args.historical,
        )
        print("Architecture design brief is valid.")
        return 0
    if args.command == "validate-decision":
        decision_path = Path(args.path).resolve()
        if args.project is None and not args.historical:
            decision_payload = _load_yaml(decision_path)
            if decision_payload.get("schema_version") == "1.4":
                raise ArchitectureError(
                    "Current Decision 1.4 validation requires --project to verify "
                    "project-relative Design Brief and Knowledge bindings"
                )
        _facade_fn("validate_decision", validate_decision)(
            decision_path,
            review_path=Path(args.review).resolve() if args.review else None,
            design_brief_path=(
                Path(args.design_brief).resolve() if args.design_brief else None
            ),
            require_accepted=args.require_accepted,
            repository_root=(Path(args.project).resolve() if args.project else None),
            allow_unverifiable_historical=args.historical,
            require_current_selection=not args.historical,
        )
        print("Architecture decision is valid.")
        return 0
    if args.command == "validate-history-anchors":
        result = validate_history_anchors(
            Path(args.root),
            Path(args.review) if args.review else None,
            verify_selector_inputs=bool(getattr(args, "verify_selector_inputs", False)),
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if args.command == "validate-risk-acceptances":
        validate_risk_acceptances(Path(args.path).resolve())
        print("Architecture risk acceptances are valid.")
        return 0
    if args.command == "validate-knowledge":
        result = validate_knowledge()
        print(
            "Architecture knowledge is valid "
            f"({result['catalogs']} catalogs, {result['entries']} entries, "
            f"{result['rule_packs']} rule packs, {result['providers']} providers)."
        )
        return 0
    if args.command == "evidence-providers":
        provider_status = _facade_fn(
            "evidence_provider_status", evidence_provider_status
        )(Path(args.project))
        print(json.dumps(provider_status, indent=2, ensure_ascii=False))
        return 0
    if args.command == "run-evidence-provider":
        artifact_path, artifact = run_evidence_provider(
            Path(args.project),
            args.provider,
            output_path=args.output,
        )
        print(
            json.dumps(
                {
                    "artifact": str(artifact_path),
                    "run_id": artifact["run"]["id"],
                    "status": artifact["result"]["status"],
                    "exit_code": artifact["result"]["exit_code"],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0 if artifact["result"]["status"] == "passed" else 1
    if args.command == "validate-evidence-run":
        validate_evidence_run(
            Path(args.path),
            Path(args.project),
            require_passed=args.require_passed,
        )
        print("Evidence provider run is valid.")
        return 0
    if args.command == "verify-review-signature":
        project_root = Path(args.project).resolve()
        review_path = Path(args.review)
        if not review_path.is_absolute():
            review_path = project_root / review_path
        profile = _validate_file(
            project_root / ".architecture" / "profile.yaml",
            "project-profile.schema.json",
        )
        review = _facade_fn("validate_review", validate_review)(
            review_path,
            rule_pack_ids=profile["project"]["rule_packs"],
            strict_trust=True,
            repository_root=project_root,
        )
        policy = _validate_file(
            project_root / ".architecture" / "gate-policy.yaml",
            "gate-policy.schema.json",
        )
        if "artifact_signatures" not in policy:
            raise ArchitectureError(
                "Project policy has no artifact_signatures configuration"
            )
        verify_review_signature(
            review_path,
            review,
            project_root,
            policy["artifact_signatures"],
        )
        print("Review SSH signature is valid.")
        return 0
    if args.command == "verify-evidence":
        evidence_review = _facade_fn("validate_review", validate_review)(
            Path(args.review).resolve()
        )
        if getattr(args, "include_candidates", False):
            evidence_result = _facade_fn(
                "verify_review_evidence", verify_review_evidence
            )(
                evidence_review,
                Path(args.repo),
                include_candidates=True,
            )
        else:
            evidence_result = _facade_fn(
                "verify_review_evidence", verify_review_evidence
            )(evidence_review, Path(args.repo))
        print(json.dumps(evidence_result, indent=2, ensure_ascii=False))
        return 0
    if args.command == "review-bindings":
        result = review_bindings(
            Path(args.project),
            Path(args.candidate),
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if args.command == "seal-review":
        sealed = seal_review(
            Path(args.project),
            Path(args.review),
            output_path=Path(args.output) if args.output else None,
            in_place=args.in_place,
            historical=args.historical,
            allow_stale_knowledge=args.allow_stale_knowledge,
        )
        destination = args.review if args.in_place else args.output
        print(
            f"Sealed and validated review ({sealed['review']['verification_state']}): "
            f"{Path(destination).resolve()}"
        )
        return 0
    if args.command == "plan-review-execution":
        result = plan_review_execution(
            Path(args.project),
            Path(args.review),
            base_commit=args.base_commit,
            scope=args.scope,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if args.command == "review-diff":
        result = review_diff(
            Path(args.before),
            Path(args.after),
            project_root=Path(args.project) if args.project else None,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if args.command == "decision-bindings":
        project_root = Path(args.project).resolve()
        profile = _validate_file(
            project_root / ".architecture" / "profile.yaml",
            "project-profile.schema.json",
        )
        decision_review: dict[str, Any] | None = None
        design_brief_path: Path | None = None
        decision_review_path: Path | None = None
        if args.review:
            decision_review_path = Path(args.review)
            if not decision_review_path.is_absolute():
                decision_review_path = project_root / decision_review_path
            decision_review_path = require_within_root(
                project_root,
                decision_review_path,
                "decision source review",
            )
            decision_review = _facade_fn("validate_review", validate_review)(
                decision_review_path,
                rule_pack_ids=profile["project"]["rule_packs"],
                strict_trust=True,
                repository_root=project_root,
                require_current_selection=True,
            )
        else:
            design_brief_path = Path(args.design_brief)
            if not design_brief_path.is_absolute():
                design_brief_path = project_root / design_brief_path
            design_brief_path = require_within_root(
                project_root,
                design_brief_path,
                "decision source design brief",
            )
            brief = _facade_fn("validate_design_brief", validate_design_brief)(
                design_brief_path,
                repository_root=project_root,
            )
            if brief["brief"]["status"] != "approved":
                raise ArchitectureError(
                    "Greenfield decision bindings require an approved Design Brief"
                )
        if args.knowledge_selection:
            selection_path: Path | None = Path(args.knowledge_selection)
        elif decision_review is not None and decision_review["schema_version"] == "1.2":
            selection_path = Path(decision_review["knowledge_selection"]["path"])
        else:
            selection_path = None
        if design_brief_path is not None and selection_path is None:
            raise ArchitectureError(
                "Greenfield decision bindings require --knowledge-selection"
            )
        if selection_path is not None:
            if not selection_path.is_absolute():
                selection_path = project_root / selection_path
            selection_path = require_within_root(
                project_root,
                selection_path,
                "decision knowledge selection",
            )
            facts_binding = profile["project"].get("repository_facts")
            selection_facts_path = (
                require_within_root(
                    project_root,
                    project_root / facts_binding["path"],
                    "profile.project.repository_facts.path",
                )
                if facts_binding is not None
                else None
            )
            selection = _facade_fn(
                "validate_knowledge_selection_artifact",
                validate_knowledge_selection_artifact,
            )(
                selection_path,
                facts_path=selection_facts_path,
                profile_path=project_root / ".architecture" / "profile.yaml",
                require_current_runtime=True,
            )
            binding_result = {
                "schema_version": (
                    "1.4"
                    if design_brief_path is not None
                    and brief["schema_version"] == "1.1"
                    else "1.3"
                    if design_brief_path is not None
                    else "1.2"
                ),
                "knowledge_selection_path": selection_path.relative_to(
                    project_root
                ).as_posix(),
                "knowledge_selection_sha256": file_sha256(selection_path),
                "knowledge_snapshot": [
                    {
                        "id": item["id"],
                        "version": item["version"],
                        "sha256": item["sha256"],
                    }
                    for item in selection["selection"]
                ],
            }
            if design_brief_path is not None:
                binding_result.update(
                    {
                        "decision_kind": "greenfield",
                        **(
                            {"architecture_intent": "target-architecture"}
                            if brief["schema_version"] == "1.1"
                            else {}
                        ),
                        "source_context": design_brief_path.relative_to(
                            project_root
                        ).as_posix(),
                        "source_context_sha256": file_sha256(design_brief_path),
                    }
                )
            else:
                if decision_review is None or decision_review_path is None:
                    raise ArchitectureError("Missing decision source review")
                binding_result.update(
                    {
                        "source_review": decision_review["review"]["id"],
                        "source_review_sha256": file_sha256(decision_review_path),
                    }
                )
        else:
            if decision_review is None or decision_review_path is None:
                raise ArchitectureError("Missing decision source review")
            binding_result = {
                "schema_version": "1.1",
                "source_review": decision_review["review"]["id"],
                "source_review_sha256": file_sha256(decision_review_path),
                "knowledge_snapshot": decision_knowledge_snapshot(),
            }
        print(
            json.dumps(
                binding_result,
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0
    if args.command == "benchmark-score":
        result = score_benchmark(
            Path(args.ground_truth).resolve(),
            Path(args.run).resolve(),
            runtime_verification=args.runtime_verification,
            artifact_commit=args.artifact_commit,
        )
        rendered = json.dumps(result, indent=2, ensure_ascii=False)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(f"{rendered}\n", encoding="utf-8")
        print(rendered)
        return 0
    if args.command == "gate":
        gate_review_path = Path(args.review) if args.review else None
        if args.decision and args.portfolio:
            raise ArchitectureError("--decision cannot be combined with --portfolio")
        if args.portfolio:
            result = gate_portfolio(
                Path(args.portfolio),
                gate_review_path,
                mode=args.stage,
                base_commit=args.base_commit,
            )
        elif args.decision:
            result = gate_greenfield(
                Path(args.project or "."),
                Path(args.decision),
                mode=args.stage,
                base_commit=args.base_commit,
            )
        else:
            result = gate_project(
                Path(args.project or "."),
                gate_review_path,
                mode=args.stage,
                base_commit=args.base_commit,
            )
        if args.json_output:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print_gate_result(result)
        if args.sarif_output:
            sarif_path = args.sarif_output.expanduser().resolve()
            sarif_path.parent.mkdir(parents=True, exist_ok=True)
            sarif_path.write_text(
                json.dumps(
                    gate_result_to_sarif(result),
                    indent=2,
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
        return 0 if result["status"] == "pass" else 1
    if args.command == "doctor":
        health = doctor_project(Path(args.project))
        print(json.dumps(health, indent=2, ensure_ascii=False))
        return 0 if health["healthy"] else 1
    if args.command == "init-design-brief":
        created = init_design_brief(
            Path(args.project),
            brief_id=args.brief_id,
            objective=args.objective,
            design_mode=args.design_mode,
            authors=args.authors or None,
            output_path=args.output,
            force=args.force,
        )
        print(f"Draft Design Brief written: {created}")
        return 0
    if args.command == "render-report":
        markdown = render_review_report(
            Path(args.review),
            output_path=args.output,
            force=args.force,
        )
        if args.output is None:
            print(markdown, end="")
        else:
            print(f"Review report written: {args.output.expanduser().resolve()}")
        return 0
    if args.command == "summarize-selection":
        summary_payload = summarize_knowledge_selection(Path(args.selection))
        print(json.dumps(summary_payload, indent=2, ensure_ascii=False))
        return 0
    if args.command == "brief":
        project_root = Path(args.project)
        brief_payload = build_architecture_brief(project_root)
        if args.output_format == "json":
            rendered = json.dumps(brief_payload, indent=2, ensure_ascii=False) + "\n"
        else:
            rendered = render_architecture_brief_markdown(brief_payload)
        if args.output is None:
            print(rendered, end="")
        else:
            written = write_architecture_brief(
                project_root,
                args.output,
                rendered,
                output_format=args.output_format,
                force=args.force,
            )
            print(f"Architecture brief written: {written}")
        return 0
    raise ArchitectureError(f"Unknown command: {args.command}")


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return run(args)
    except (
        ArchitectureError,
        InspectionError,
        KnowledgeError,
        ProfileBuildError,
        SelectionError,
    ) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
