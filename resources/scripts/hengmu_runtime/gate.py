"""Layered deterministic architecture quality gates and SARIF export."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from hengmu_runtime.control_plane import (
    validate_baseline,
    validate_risk_acceptances,
)
from hengmu_runtime.decisions import (
    validate_decision,
    validate_design_brief,
    validate_plan,
)
from hengmu_runtime.foundation import (
    SEVERITY_ORDER,
    TOOL_VERSION,
    TRUSTED_POLICY_VERSIONS,
    VERIFICATION_LEVEL_ORDER,
    ArchitectureError,
    _facade_fn,
    _load_yaml,
    _validate_data,
    _validate_file,
    active_until,
    current_git_commit,
    effective_finding_severity,
    ensure_unique_entries,
    git_changed_paths,
    git_is_ancestor,
    git_is_clean,
    git_output,
    highest_verification_level,
    matching_paths,
    parse_date,
    repository_identities_match,
    require_within_root,
    resolve_from_root,
    resolve_path,
    validate_profile_review_requirements,
)
from hengmu_runtime.providers import validate_evidence_run
from hengmu_runtime.reviews import (
    _path_in_scope,
    evidence_path,
    find_latest_review,
    validate_review,
    verify_review_evidence,
    verify_review_signature,
)


def related_governance_artifacts(
    config_root: Path,
    review_path: Path,
    review: dict[str, Any],
) -> tuple[
    list[tuple[Path, dict[str, Any]]],
    list[tuple[Path, dict[str, Any]]],
]:
    decisions: list[tuple[Path, dict[str, Any]]] = []
    decision_paths: dict[str, Path] = {}
    plan_candidates: list[Path] = []
    for artifact in sorted((config_root / "reviews").glob("*.yaml")):
        payload = _load_yaml(artifact)
        if "decision" in payload:
            _validate_data(payload, "architecture-decision.schema.json", artifact)
            decision_id = payload["decision"]["id"]
            if decision_id in decision_paths:
                raise ArchitectureError(
                    f"Duplicate architecture decision ID {decision_id} in "
                    f"{decision_paths[decision_id]} and {artifact}"
                )
            decision_paths[decision_id] = artifact
            decision_kind = payload["decision"].get("decision_kind", "remediation")
            if (
                decision_kind != "greenfield"
                and payload["decision"]["source_review"] == review["review"]["id"]
            ):
                decisions.append(
                    (
                        artifact,
                        _facade_fn("validate_decision", validate_decision)(
                            artifact,
                            review_path=review_path,
                            repository_root=(
                                config_root.parent
                                if config_root.name == ".architecture"
                                else None
                            ),
                        ),
                    )
                )
        elif (
            "plan" in payload
            and payload["plan"].get("plan_kind") != "greenfield-implementation"
            and payload["plan"].get("source_review") == review["review"]["id"]
        ):
            plan_candidates.append(artifact)
    plans: list[tuple[Path, dict[str, Any]]] = []
    for artifact in plan_candidates:
        payload = _load_yaml(artifact)
        decision_path = decision_paths.get(payload["plan"].get("source_decision", ""))
        if (
            payload.get("schema_version") == "1.3"
            and payload["plan"].get("plan_kind") == "greenfield-implementation"
        ):
            if decision_path is None:
                raise ArchitectureError(
                    f"{artifact} references a missing Greenfield source decision"
                )
            decision_payload = _load_yaml(decision_path)
            if decision_payload["decision"].get("decision_kind") != "greenfield":
                raise ArchitectureError(
                    f"{artifact} schema 1.3 requires a Greenfield source decision"
                )
            brief_path = require_within_root(
                config_root.parent,
                config_root.parent / decision_payload["decision"]["source_context"],
                "plan source design brief",
            )
            plans.append(
                (
                    artifact,
                    _facade_fn("validate_plan", validate_plan)(
                        artifact,
                        decision_path=decision_path,
                        design_brief_path=brief_path,
                        repository_root=config_root.parent,
                    ),
                )
            )
        else:
            plans.append(
                (
                    artifact,
                    _facade_fn("validate_plan", validate_plan)(
                        artifact,
                        review_path=review_path,
                        decision_path=decision_path,
                        repository_root=config_root.parent,
                    ),
                )
            )
    return decisions, plans


def completed_required_reviews(
    root: Path,
    config_root: Path,
    profile: dict[str, Any],
    *,
    head: str,
    freshness_strategy: str,
    evaluation_date: date,
    max_review_age_days: int,
) -> dict[str, str]:
    requirements = validate_profile_review_requirements(
        profile,
        root / ".architecture" / "profile.yaml",
    )
    verified_records: list[tuple[Path, dict[str, Any]]] = []
    for path in sorted((config_root / "reviews").glob("*.yaml")):
        payload = _load_yaml(path)
        review_meta = payload.get("review")
        if (
            isinstance(review_meta, dict)
            and review_meta.get("verification_state") == "verified"
        ):
            verified_records.append((path, review_meta))

    validate_review_fn = _facade_fn("validate_review", validate_review)
    completed: dict[str, str] = {}
    for requirement in requirements:
        required_packs = set(requirement["rule_packs"])
        prefiltered: list[tuple[datetime, str, Path]] = []
        for path, review_meta in verified_records:
            if review_meta.get("workflow") != requirement["id"]:
                continue
            if review_meta.get("kind") != requirement["kind"]:
                continue
            raw_packs = review_meta.get("rule_packs")
            if not isinstance(raw_packs, list) or any(
                not isinstance(item, dict) or not isinstance(item.get("id"), str)
                for item in raw_packs
            ):
                continue
            if {item["id"] for item in raw_packs} != required_packs:
                continue
            commit = review_meta.get("commit")
            if freshness_strategy == "exact-commit" and commit != head:
                continue
            if freshness_strategy in {"ancestor", "diff-aware"} and not isinstance(
                commit, str
            ):
                continue
            raw_performed_at = review_meta.get("performed_at")
            review_id = review_meta.get("id")
            if not isinstance(raw_performed_at, str) or not isinstance(review_id, str):
                continue
            try:
                performed_at = datetime.fromisoformat(
                    raw_performed_at.replace("Z", "+00:00")
                )
            except ValueError:
                continue
            if performed_at.tzinfo is None:
                continue
            age = (evaluation_date - performed_at.date()).days
            if age < 0 or age > max_review_age_days:
                continue
            prefiltered.append((performed_at, review_id, path))

        # Check newest candidates first; the first fully valid review is the max.
        prefiltered.sort(
            key=lambda item: (item[0], item[1], item[2].name),
            reverse=True,
        )
        selected_path: Path | None = None
        for _, _, path in prefiltered:
            try:
                review = validate_review_fn(
                    path,
                    rule_pack_ids=profile["project"]["rule_packs"],
                    strict_trust=True,
                    repository_root=root,
                    require_current_selection=True,
                )
            except ArchitectureError:
                # Historical artifacts remain inspectable project records, but an
                # invalid or unverifiable record cannot satisfy the current Gate.
                # Continue searching so one stale record cannot poison a newer,
                # independently trusted Review for the same workflow.
                continue
            commit = review["review"].get("commit")
            if freshness_strategy in {"ancestor", "diff-aware"} and (
                not commit or not git_is_ancestor(root, commit, head)
            ):
                continue
            if freshness_strategy == "diff-aware" and commit and commit != head:
                changed_paths = git_changed_paths(root, commit, head)
                if any(
                    not _path_in_scope(path_item, review["review"]["scope_manifest"])
                    for path_item in changed_paths
                ):
                    continue
                evidence_paths = {
                    evidence_path(item)
                    for finding in review["findings"]
                    for item in finding["evidence"]
                    if evidence_path(item) is not None
                }
                if changed_paths & evidence_paths:
                    continue
            selected_path = path
            break
        if selected_path is None:
            raise ArchitectureError(
                f"Required review {requirement['id']} has no trusted "
                "artifact satisfying its kind, rule packs, and freshness"
            )
        completed[requirement["id"]] = str(selected_path)
    return completed


def gate_from_config(
    root: Path,
    config_root: Path,
    review_path: Path | None,
    today: date | None = None,
    commit_root: Path | None = None,
    mode: str = "all",
    base_commit: str | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    policy_path = config_root / "gate-policy.yaml"
    baseline_path = config_root / "baseline.yaml"
    policy = _validate_file(policy_path, "gate-policy.schema.json")
    baseline = validate_baseline(baseline_path)
    if policy["schema_version"] not in TRUSTED_POLICY_VERSIONS:
        raise ArchitectureError(
            f"{policy_path} uses legacy schema; migrate policy to 1.1 or 1.2 "
            "before gating"
        )
    required_policy_fields = (
        "risk_acceptances_file",
        "roles",
        "role_separation",
        "stages",
        "release_requirements",
        "change_requirements",
    )
    missing_policy = [field for field in required_policy_fields if field not in policy]
    if missing_policy:
        raise ArchitectureError(
            f"{policy_path} trusted policy is missing: " + ", ".join(missing_policy)
        )
    if "accepted-risk" not in policy["block"]["statuses"]:
        raise ArchitectureError(
            f"{policy_path} must include accepted-risk in block.statuses"
        )
    for separation in policy["role_separation"]["separate"]:
        left = separation["left"]
        right = separation["right"]
        if left == right:
            raise ArchitectureError(
                f"{policy_path} role separation cannot compare {left} with itself"
            )
        overlap = sorted(set(policy["roles"][left]) & set(policy["roles"][right]))
        if overlap:
            raise ArchitectureError(
                f"{policy_path} requires separate {left} and {right} identities, "
                "but overlaps: " + ", ".join(overlap)
            )
    risk_acceptance_path = resolve_from_root(
        root,
        policy["risk_acceptances_file"],
    )
    risk_registry = validate_risk_acceptances(risk_acceptance_path)
    ensure_unique_entries(
        policy["waivers"],
        "finding_id",
        policy_path,
    )
    if review_path is None:
        review_path = find_latest_review(config_root / "reviews")
    elif not review_path.is_absolute():
        review_path = root / review_path
    review_path = require_within_root(root, review_path, "gate review")
    rule_pack_ids: list[str] | None = None
    profile: dict[str, Any] | None = None
    if commit_root is not None:
        profile = _validate_file(
            root / ".architecture" / "profile.yaml",
            "project-profile.schema.json",
        )
        rule_pack_ids = profile["project"]["rule_packs"]
        validate_profile_review_requirements(
            profile,
            root / ".architecture" / "profile.yaml",
        )
        expected_identity = profile["project"]["id"]
    else:
        rule_pack_ids = ["portfolio-core"]
        registry = _validate_file(
            root / ".architecture-portfolio" / "portfolio.yaml",
            "portfolio.schema.json",
        )
        expected_identity = registry["portfolio"]["id"]
    review = _facade_fn("validate_review", validate_review)(
        review_path,
        rule_pack_ids=rule_pack_ids,
        strict_trust=True,
        repository_root=root,
        require_current_selection=commit_root is not None,
    )
    if not repository_identities_match(
        review["review"]["repository_identity"],
        expected_identity,
    ):
        raise ArchitectureError(
            f"{review_path} repository_identity does not match configured subject"
        )
    if profile is not None:
        requirement_by_id = {
            requirement["id"]: requirement
            for requirement in profile["project"]["review_requirements"]
        }
        workflow = review["review"]["workflow"]
        requirement = requirement_by_id.get(workflow)
        if requirement is None:
            raise ArchitectureError(
                f"{review_path} workflow {workflow} is not required by the project"
            )
        declared_pack_ids = {item["id"] for item in review["review"]["rule_packs"]}
        if review["review"]["kind"] != requirement["kind"] or declared_pack_ids != set(
            requirement["rule_packs"]
        ):
            raise ArchitectureError(
                f"{review_path} kind and Rule Packs do not match workflow {workflow}"
            )

    if review["review"]["verification_state"] != "verified":
        raise ArchitectureError(f"Gate requires a verified review: {review_path}")

    evaluation_date = today or datetime.now(UTC).date()
    block = policy["block"]
    policy_failures: list[str] = []
    warnings: list[str] = []
    completed_reviews: dict[str, str] = {}
    stages = policy["stages"]
    stage_order = ("contract", "finding", "change", "release")
    if mode == "all":
        selected_stages = {stage for stage in stage_order if stages.get(stage, False)}
    else:
        if not stages.get(mode, False):
            raise ArchitectureError(
                f"{policy_path} has disabled requested gate stage {mode}"
            )
        selected_stages = set(stage_order[: stage_order.index(mode) + 1])
        disabled_dependencies = sorted(
            stage for stage in selected_stages if not stages.get(stage, False)
        )
        if disabled_dependencies:
            raise ArchitectureError(
                f"{policy_path} disables prerequisite stages: "
                + ", ".join(disabled_dependencies)
            )

    if review["review"]["kind"] not in policy["review_kinds"]:
        policy_failures.append(
            f"Review kind {review['review']['kind']} is not allowed by policy"
        )
    unauthorized_auditors = sorted(
        {identity for finding in review["findings"] for identity in finding["found_by"]}
        - set(policy["roles"]["auditors"])
    )
    if unauthorized_auditors:
        policy_failures.append(
            "Review findings include unauthorized auditors: "
            + ", ".join(unauthorized_auditors)
        )

    if commit_root is not None and profile is not None:
        try:
            completed_reviews = completed_required_reviews(
                root,
                config_root,
                profile,
                head=current_git_commit(commit_root),
                freshness_strategy=block.get(
                    "freshness_strategy",
                    "exact-commit",
                ),
                evaluation_date=evaluation_date,
                max_review_age_days=block["max_review_age_days"],
            )
        except ArchitectureError as exc:
            policy_failures.append(str(exc))

    tiered_levels = block.get("verification_levels", {})
    configured_levels = [
        block.get("minimum_verification_level", "V0"),
        tiered_levels.get("accepted_risk", "V0"),
        tiered_levels.get("release", "V0"),
        *tiered_levels.get("by_severity", {}).values(),
    ]
    signature_required = "V5" in configured_levels or any(
        finding["verification"].get("level") == "V5"
        for finding in review["findings"]
        if finding["verification"]["status"] == "confirmed"
    )
    signature_declared = "signature" in review["review"]
    if signature_required or signature_declared:
        signature_policy = policy.get("artifact_signatures")
        if signature_policy is None:
            policy_failures.append(
                "Review signature is required or declared but policy has no "
                "artifact_signatures configuration"
            )
        else:
            signature_identity = review["review"].get("signature", {}).get("identity")
            if signature_identity not in policy["roles"]["verifiers"]:
                policy_failures.append(
                    f"Review signature identity {signature_identity!r} is not "
                    "an authorized verifier"
                )
            else:
                try:
                    verify_review_signature(
                        review_path,
                        review,
                        root,
                        signature_policy,
                    )
                except ArchitectureError as exc:
                    policy_failures.append(str(exc))

    evidence_resolution: list[dict[str, str]] = []
    changed_paths: set[str] = set()
    base_changed_paths: set[str] = set()
    change_impacts: dict[str, list[str]] = {
        "critical": [],
        "public_contract": [],
        "migration": [],
        "security": [],
    }
    reviewed_commit = review["review"].get("commit")
    strategy = block.get(
        "freshness_strategy",
        "exact-commit" if block["require_current_commit"] else "time-window",
    )
    if "change" in selected_stages:
        performed_at = datetime.fromisoformat(
            review["review"]["performed_at"].replace("Z", "+00:00")
        )
        review_age = (evaluation_date - performed_at.date()).days
        if review_age < 0:
            policy_failures.append(
                f"Review date {performed_at.date().isoformat()} is in the future"
            )
        elif review_age > block["max_review_age_days"]:
            policy_failures.append(
                f"Review is {review_age} days old; maximum is "
                f"{block['max_review_age_days']}"
            )

        head: str | None = None
        if commit_root is None:
            if strategy != "time-window":
                policy_failures.append(
                    f"Freshness strategy {strategy} requires a single "
                    "project repository"
                )
        elif strategy == "time-window":
            head = current_git_commit(commit_root)
        elif reviewed_commit:
            head = current_git_commit(commit_root)
            if strategy == "exact-commit" and head != reviewed_commit:
                policy_failures.append(
                    f"Review commit {reviewed_commit} does not match HEAD {head}"
                )
            elif strategy in {"ancestor", "diff-aware"}:
                if not git_is_ancestor(commit_root, reviewed_commit, head):
                    policy_failures.append(
                        f"Review commit {reviewed_commit} is not an ancestor "
                        f"of HEAD {head}"
                    )
                elif strategy == "diff-aware" and head != reviewed_commit:
                    changed_paths = git_changed_paths(
                        commit_root,
                        reviewed_commit,
                        head,
                    )
                    unscoped_changed_paths = sorted(
                        path
                        for path in changed_paths
                        if not _path_in_scope(
                            path,
                            review["review"]["scope_manifest"],
                        )
                    )
                    if unscoped_changed_paths:
                        policy_failures.append(
                            "Paths changed outside the selected review scope: "
                            + ", ".join(unscoped_changed_paths)
                        )
                    bound_paths = {
                        path
                        for finding in review["findings"]
                        for item in finding["evidence"]
                        if (path := evidence_path(item))
                    }
                    stale_paths = sorted(changed_paths & bound_paths)
                    if stale_paths:
                        policy_failures.append(
                            "Evidence changed since review: " + ", ".join(stale_paths)
                        )
                    elif changed_paths and not unscoped_changed_paths:
                        warnings.append(
                            f"{len(changed_paths)} non-evidence path(s) changed "
                            "since review"
                        )
        elif strategy != "time-window":
            policy_failures.append(
                f"Freshness strategy {strategy} requires review.commit"
            )
        if commit_root is not None:
            if block.get("require_clean_tree") and not git_is_clean(commit_root):
                policy_failures.append("Current repository working tree is not clean")
            if review["review"].get("dirty_tree"):
                policy_failures.append("Review was produced from a dirty working tree")
            if block.get("require_evidence_resolution"):
                try:
                    evidence_resolution = _facade_fn(
                        "verify_review_evidence", verify_review_evidence
                    )(review, commit_root)
                except ArchitectureError as exc:
                    policy_failures.append(str(exc))

        if base_commit is not None:
            if commit_root is None:
                policy_failures.append(
                    "--base-commit requires a single project repository"
                )
            else:
                head = head or current_git_commit(commit_root)
                try:
                    git_output(
                        commit_root,
                        "cat-file",
                        "-e",
                        f"{base_commit}^{{commit}}",
                    )
                    if not git_is_ancestor(commit_root, base_commit, head):
                        policy_failures.append(
                            f"Base commit {base_commit} is not an ancestor of "
                            f"HEAD {head}"
                        )
                    else:
                        base_changed_paths = git_changed_paths(
                            commit_root,
                            base_commit,
                            head,
                        )
                except ArchitectureError as exc:
                    policy_failures.append(str(exc))

        change_policy = policy["change_requirements"]
        classification_source = (
            base_changed_paths if base_commit is not None else changed_paths
        )
        change_impacts = {
            "critical": matching_paths(
                classification_source,
                change_policy["critical_paths"],
            ),
            "public_contract": matching_paths(
                classification_source,
                change_policy["public_contract_paths"],
            ),
            "migration": matching_paths(
                classification_source,
                change_policy["migration_paths"],
            ),
            "security": matching_paths(
                classification_source,
                change_policy["security_paths"],
            ),
        }
        freshness_sensitive = sorted(
            set(change_impacts["critical"]) | set(change_impacts["security"])
        )
        if (
            freshness_sensitive
            and change_policy["require_fresh_review_on_critical_change"]
            and commit_root is not None
        ):
            if not reviewed_commit:
                policy_failures.append(
                    "Critical or security-sensitive changes require review.commit"
                )
            elif not git_is_ancestor(
                commit_root,
                reviewed_commit,
                head or current_git_commit(commit_root),
            ):
                policy_failures.append(
                    f"Review commit {reviewed_commit} is not an ancestor of HEAD"
                )
            else:
                sensitive_review_delta = git_changed_paths(
                    commit_root,
                    reviewed_commit,
                    head or current_git_commit(commit_root),
                )
                stale_freshness_sensitive = sorted(
                    path
                    for path in freshness_sensitive
                    if path in sensitive_review_delta
                )
                if stale_freshness_sensitive:
                    policy_failures.append(
                        "Critical or security-sensitive paths changed after the "
                        "selected review: " + ", ".join(stale_freshness_sensitive)
                    )

    decisions: list[tuple[Path, dict[str, Any]]] = []
    plans: list[tuple[Path, dict[str, Any]]] = []
    if "change" in selected_stages or "release" in selected_stages:
        try:
            decisions, plans = related_governance_artifacts(
                config_root,
                review_path,
                review,
            )
        except ArchitectureError as exc:
            policy_failures.append(str(exc))
    accepted_decisions = [
        (path, decision)
        for path, decision in decisions
        if decision["decision"]["status"] == "accepted"
        and set(decision["decision"]["decision_makers"]).issubset(
            set(policy["roles"]["decision_makers"])
        )
    ]
    active_plans = [
        (path, plan)
        for path, plan in plans
        if plan["plan"]["status"] in {"accepted", "in-progress", "complete"}
    ]
    compatible_migration_decisions = [
        (path, decision)
        for path, decision in accepted_decisions
        if decision["selected_option"] == "keep-current"
        and decision.get("migration")
        and set(change_impacts["migration"]).issubset(
            set(decision["migration"].get("affected_paths", []))
        )
        and decision["migration"].get("slices")
        and decision["migration"].get("validation")
        and decision["migration"].get("rollback")
    ]
    if "change" in selected_stages:
        change_policy = policy["change_requirements"]
        if (
            change_impacts["public_contract"]
            and change_policy["require_decision_on_public_contract_change"]
            and not accepted_decisions
        ):
            policy_failures.append(
                "Public contract changes require an accepted, authorized "
                "decision for the selected review: "
                + ", ".join(change_impacts["public_contract"])
            )
        if (
            change_impacts["migration"]
            and change_policy["require_plan_on_migration_change"]
            and not active_plans
            and not compatible_migration_decisions
        ):
            policy_failures.append(
                "Migration changes require an accepted compatible-migration "
                "decision or an active remediation plan for the selected review: "
                + ", ".join(change_impacts["migration"])
            )

    active_baseline: dict[str, dict[str, Any]] = {}
    expired_baseline: list[str] = []
    pending_baseline: list[str] = []
    for entry in baseline["findings"]:
        recorded_on = parse_date(
            entry["recorded_on"],
            f"{baseline_path}:{entry['id']}.recorded_on",
        )
        if recorded_on > evaluation_date:
            pending_baseline.append(entry["id"])
        elif active_until(
            entry.get("expires_on"),
            evaluation_date,
        ):
            active_baseline[entry["id"]] = entry
        else:
            expired_baseline.append(entry["id"])

    active_waivers: dict[str, dict[str, Any]] = {}
    expired_waivers: list[str] = []
    for entry in policy["waivers"]:
        if active_until(entry["expires_on"], evaluation_date):
            active_waivers[entry["finding_id"]] = entry
        else:
            expired_waivers.append(entry["finding_id"])

    active_acceptances: dict[str, dict[str, Any]] = {}
    expired_acceptances: list[str] = []
    pending_acceptances: list[str] = []
    for entry in risk_registry["acceptances"]:
        accepted_on = datetime.fromisoformat(
            entry["accepted_at"].replace("Z", "+00:00")
        ).date()
        if accepted_on > evaluation_date:
            pending_acceptances.append(entry["finding_id"])
        elif active_until(entry["expires_on"], evaluation_date):
            active_acceptances[entry["finding_id"]] = entry
        else:
            expired_acceptances.append(entry["finding_id"])

    blocking: list[dict[str, Any]] = []
    baselined: list[str] = []
    waived: list[str] = []
    unverified: list[str] = []
    accepted_risks: list[str] = []

    for finding in review["findings"] if "finding" in selected_stages else []:
        if finding["kind"] != "risk":
            continue
        raw_severity = finding["severity"]
        effective_severity = effective_finding_severity(finding)
        severity_escalated = (
            SEVERITY_ORDER[effective_severity] > SEVERITY_ORDER[raw_severity]
        )
        if effective_severity not in block["severities"]:
            continue
        if finding["status"] not in block["statuses"]:
            continue
        if finding["confidence"] < block["minimum_confidence"]:
            continue

        finding_id = finding["id"]
        if finding["verification"]["status"] != "confirmed":
            unverified.append(finding_id)
            if block["unverified_behavior"] == "fail":
                blocking.append(
                    {
                        "id": finding_id,
                        "severity": effective_severity,
                        "title": finding["title"],
                        "reason": "unverified finding matches blocking thresholds",
                    }
                )
            elif block["unverified_behavior"] == "warn":
                warnings.append(
                    f"Unverified finding {finding_id} matches blocking thresholds"
                )
            continue

        verification_level = finding["verification"].get("level", "V0")
        required_levels = [
            block.get("minimum_verification_level", "V0"),
            block.get("verification_levels", {})
            .get("by_severity", {})
            .get(effective_severity, "V0"),
        ]
        if finding["status"] == "accepted-risk":
            required_levels.append(
                block.get("verification_levels", {}).get(
                    "accepted_risk",
                    "V0",
                )
            )
        if "release" in selected_stages:
            required_levels.append(
                block.get("verification_levels", {}).get("release", "V0")
            )
        required_level = highest_verification_level(*required_levels)
        if (
            VERIFICATION_LEVEL_ORDER[verification_level]
            < VERIFICATION_LEVEL_ORDER[required_level]
        ):
            blocking.append(
                {
                    "id": finding_id,
                    "severity": effective_severity,
                    "title": finding["title"],
                    "reason": (
                        f"verification level {verification_level} is below "
                        f"required {required_level}"
                    ),
                }
            )
            continue
        verifier_identity = finding["verification"]["verifier"]["identity"]
        if verifier_identity not in policy["roles"]["verifiers"]:
            blocking.append(
                {
                    "id": finding_id,
                    "severity": effective_severity,
                    "title": finding["title"],
                    "reason": f"verifier {verifier_identity!r} is not authorized",
                }
            )
            continue

        fingerprint = finding["fingerprint"]
        if finding["status"] == "accepted-risk":
            acceptance = active_acceptances.get(finding_id)
            acceptance_matched = (
                acceptance is not None
                and acceptance["finding_fingerprint"] == fingerprint
                and acceptance["accepted_by"] in policy["roles"]["risk_acceptors"]
                and acceptance["approved_by"] in policy["roles"]["policy_owners"]
            )
            if acceptance_matched and not severity_escalated:
                accepted_risks.append(finding_id)
                continue
            reason = (
                (
                    f"calibrated_severity escalation ({raw_severity} -> "
                    f"{effective_severity}) cannot inherit risk acceptance bound "
                    f"to lower raw severity {raw_severity}"
                )
                if acceptance_matched and severity_escalated
                else "accepted-risk has no matching authorized acceptance"
            )
            blocking.append(
                {
                    "id": finding_id,
                    "severity": effective_severity,
                    "title": finding["title"],
                    "reason": reason,
                }
            )
            continue

        baseline_matched = (
            finding_id in active_baseline
            and active_baseline[finding_id].get("finding_fingerprint") == fingerprint
        )
        waiver_matched = (
            finding_id in active_waivers
            and active_waivers[finding_id].get("finding_fingerprint") == fingerprint
            and active_waivers[finding_id].get("approved_by")
            in policy["roles"]["policy_owners"]
        )
        if baseline_matched and not severity_escalated:
            baselined.append(finding_id)
        elif waiver_matched and not severity_escalated:
            waived.append(finding_id)
        else:
            reason = (
                (
                    f"calibrated_severity escalation ({raw_severity} -> "
                    f"{effective_severity}) cannot inherit exception bound to "
                    f"lower raw severity {raw_severity}"
                )
                if severity_escalated and (baseline_matched or waiver_matched)
                else "confirmed finding matches blocking thresholds"
            )
            blocking.append(
                {
                    "id": finding_id,
                    "severity": effective_severity,
                    "title": finding["title"],
                    "reason": reason,
                }
            )

    if "release" in selected_stages:
        requirements = policy["release_requirements"]
        required_kinds = set(requirements.get("required_review_kinds", []))
        if profile is not None:
            completed_kinds = {
                requirement["kind"]
                for requirement in profile["project"]["review_requirements"]
                if requirement["id"] in completed_reviews
            }
        else:
            completed_kinds = {review["review"]["kind"]}
        missing_kinds = sorted(required_kinds - completed_kinds)
        if missing_kinds:
            policy_failures.append(
                "Release gate is missing trusted review kinds: "
                + ", ".join(missing_kinds)
            )
        if (
            requirements.get("require_no_dirty_tree")
            and commit_root is not None
            and not git_is_clean(commit_root)
        ):
            policy_failures.append("Release gate requires a clean working tree")
        required_types = set(requirements.get("required_evidence_types", []))
        observed_types = {
            item["type"]
            for finding in review["findings"]
            if finding["verification"]["status"] == "confirmed"
            for item in finding["evidence"]
        }
        if review["evidence_sources"]:
            observed_types.add("source")
        if review.get("tool_evidence"):
            observed_types.add("tool")
            for reference in review["tool_evidence"]:
                run_path = require_within_root(
                    root,
                    root / reference["run_path"],
                    "release tool evidence",
                )
                evidence_run = validate_evidence_run(
                    run_path,
                    root,
                    require_passed=True,
                )
                observed_types.add(evidence_run["run"]["evidence_type"])
        missing_types = sorted(required_types - observed_types)
        if missing_types:
            policy_failures.append(
                "Release gate is missing evidence types: " + ", ".join(missing_types)
            )
        observed_providers = {
            item["provider_id"] for item in review.get("tool_evidence", [])
        }
        missing_providers = sorted(
            set(requirements.get("required_provider_ids", [])) - observed_providers
        )
        if missing_providers:
            policy_failures.append(
                "Release gate is missing passed provider runs: "
                + ", ".join(missing_providers)
            )
        if requirements.get("require_accepted_decisions"):
            if not accepted_decisions:
                policy_failures.append(
                    "Release gate requires an accepted decision for this review"
                )
            if any(
                not set(decision["decision"]["decision_makers"]).issubset(
                    set(policy["roles"]["decision_makers"])
                )
                for _, decision in decisions
                if decision["decision"]["status"] == "accepted"
            ):
                policy_failures.append(
                    "Accepted decision includes an unauthorized decision maker"
                )
        if requirements.get("require_completed_plans"):
            for _, decision in accepted_decisions:
                if (
                    decision["selected_option"] == "keep-current"
                    and decision["decision"].get("decision_kind", "remediation")
                    != "greenfield"
                ):
                    continue
                matching = [
                    plan
                    for _, plan in plans
                    if plan["plan"].get("source_decision") == decision["decision"]["id"]
                    and plan["plan"]["status"] == "complete"
                ]
                if (
                    decision["decision"].get("decision_kind", "remediation")
                    == "greenfield"
                ):
                    matching = [
                        plan for plan in matching if plan.get("schema_version") == "1.3"
                    ]
                    if not matching:
                        policy_failures.append(
                            "Accepted Greenfield decision "
                            f"{decision['decision']['id']} "
                            "requires a complete greenfield implementation plan"
                        )
                    continue
                covered = {
                    finding_id
                    for plan in matching
                    for item in plan["items"]
                    for finding_id in item["finding_ids"]
                }
                missing_findings = sorted(
                    set(decision["problem"]["finding_ids"]) - covered
                )
                if not matching or missing_findings:
                    detail = (
                        " (missing findings: " + ", ".join(missing_findings) + ")"
                        if missing_findings
                        else ""
                    )
                    policy_failures.append(
                        f"Accepted decision {decision['decision']['id']} "
                        f"requires a complete remediation plan{detail}"
                    )

    blocking.sort(key=lambda item: (-SEVERITY_ORDER[item["severity"]], item["id"]))
    passed = not blocking and not policy_failures
    return {
        "status": "pass" if passed else "fail",
        "review": str(review_path),
        "review_id": review["review"]["id"],
        "evaluated_on": evaluation_date.isoformat(),
        "blocking": blocking,
        "policy_failures": policy_failures,
        "baselined": sorted(baselined),
        "waived": sorted(waived),
        "accepted_risks": sorted(accepted_risks),
        "unverified": sorted(unverified),
        "expired_baseline": sorted(expired_baseline),
        "pending_baseline": sorted(pending_baseline),
        "expired_waivers": sorted(expired_waivers),
        "expired_acceptances": sorted(expired_acceptances),
        "pending_acceptances": sorted(pending_acceptances),
        "evidence_resolution": evidence_resolution,
        "changed_paths": sorted(changed_paths),
        "base_changed_paths": sorted(base_changed_paths),
        "change_impacts": change_impacts,
        "required_reviews": completed_reviews,
        "stages": sorted(selected_stages),
        "warnings": warnings,
    }


def gate_project(
    project_root: Path,
    review_path: Path | None,
    today: date | None = None,
    mode: str = "all",
    base_commit: str | None = None,
) -> dict[str, Any]:
    project_root = resolve_path(project_root, "project root")
    return gate_from_config(
        project_root,
        project_root / ".architecture",
        review_path,
        today,
        commit_root=project_root,
        mode=mode,
        base_commit=base_commit,
    )


def gate_greenfield(
    project_root: Path,
    decision_path: Path,
    *,
    today: date | None = None,
    mode: str = "all",
    base_commit: str | None = None,
) -> dict[str, Any]:
    """Gate one Brief -> Greenfield Decision -> implementation Plan chain."""
    root = project_root.resolve()
    config_root = root / ".architecture"
    policy_path = config_root / "gate-policy.yaml"
    policy = _validate_file(policy_path, "gate-policy.schema.json")
    validate_baseline(config_root / "baseline.yaml")
    if policy["schema_version"] not in TRUSTED_POLICY_VERSIONS:
        raise ArchitectureError(f"{policy_path} uses a legacy Gate policy")
    required_policy_fields = (
        "risk_acceptances_file",
        "roles",
        "role_separation",
        "stages",
        "release_requirements",
        "change_requirements",
    )
    missing_policy = [field for field in required_policy_fields if field not in policy]
    if missing_policy:
        raise ArchitectureError(
            f"{policy_path} trusted policy is missing: " + ", ".join(missing_policy)
        )
    if "accepted-risk" not in policy["block"]["statuses"]:
        raise ArchitectureError(
            f"{policy_path} must include accepted-risk in block.statuses"
        )
    validate_risk_acceptances(resolve_from_root(root, policy["risk_acceptances_file"]))
    ensure_unique_entries(policy["waivers"], "finding_id", policy_path)
    profile_path = config_root / "profile.yaml"
    profile = _validate_file(profile_path, "project-profile.schema.json")
    validate_profile_review_requirements(profile, profile_path)
    for separation in policy["role_separation"]["separate"]:
        left = separation["left"]
        right = separation["right"]
        if left == right:
            raise ArchitectureError(
                f"{policy_path} role separation cannot compare {left} with itself"
            )
        overlap = sorted(set(policy["roles"][left]) & set(policy["roles"][right]))
        if overlap:
            raise ArchitectureError(
                f"{policy_path} requires separate {left} and {right} identities, "
                "but overlaps: " + ", ".join(overlap)
            )
    stage_order = ("contract", "finding", "change", "release")
    stages = policy["stages"]
    if mode == "all":
        selected_stages = {stage for stage in stage_order if stages.get(stage, False)}
    else:
        if not stages.get(mode, False):
            raise ArchitectureError(
                f"{policy_path} has disabled requested gate stage {mode}"
            )
        selected_stages = set(stage_order[: stage_order.index(mode) + 1])
        disabled = sorted(
            stage for stage in selected_stages if not stages.get(stage, False)
        )
        if disabled:
            raise ArchitectureError(
                f"{policy_path} disables prerequisite stages: " + ", ".join(disabled)
            )

    candidate = decision_path if decision_path.is_absolute() else root / decision_path
    selected_decision_path = require_within_root(root, candidate, "gate decision")
    payload = _validate_file(
        selected_decision_path,
        "architecture-decision.schema.json",
    )
    if payload["decision"].get("decision_kind") != "greenfield":
        raise ArchitectureError("--decision Gate requires a Greenfield Decision")
    brief_path = require_within_root(
        root,
        root / payload["decision"]["source_context"],
        "gate Design Brief",
    )
    require_accepted = bool({"change", "release"} & selected_stages)
    decision = _facade_fn("validate_decision", validate_decision)(
        selected_decision_path,
        design_brief_path=brief_path,
        require_accepted=require_accepted,
        repository_root=root,
        require_current_selection=True,
    )
    _facade_fn("validate_design_brief", validate_design_brief)(
        brief_path, repository_root=root
    )

    policy_failures: list[str] = []
    warnings: list[str] = []
    if decision["decision"]["status"] == "accepted":
        unauthorized = sorted(
            set(decision["decision"]["decision_makers"])
            - set(policy["roles"]["decision_makers"])
        )
        if unauthorized:
            policy_failures.append(
                "Accepted Greenfield decision includes unauthorized decision "
                "makers: " + ", ".join(unauthorized)
            )

    plans: list[tuple[Path, dict[str, Any]]] = []
    for artifact in sorted((config_root / "reviews").glob("*.yaml")):
        plan_payload = _load_yaml(artifact)
        if "plan" not in plan_payload:
            continue
        if (
            plan_payload["plan"].get("plan_kind") != "greenfield-implementation"
            or plan_payload["plan"].get("source_decision") != decision["decision"]["id"]
        ):
            continue
        plans.append(
            (
                artifact,
                _facade_fn("validate_plan", validate_plan)(
                    artifact,
                    decision_path=selected_decision_path,
                    design_brief_path=brief_path,
                    repository_root=root,
                    require_current_selection=True,
                ),
            )
        )
    active_plans = [
        plan
        for _, plan in plans
        if plan["plan"]["status"] in {"accepted", "in-progress", "complete"}
    ]
    if "change" in selected_stages and not active_plans:
        policy_failures.append(
            "Accepted Greenfield decision requires an accepted, in-progress, or "
            "complete implementation plan"
        )
    evaluation_date = today or datetime.now(UTC).date()
    changed_paths: set[str] = set()
    base_changed_paths: set[str] = set()
    change_impacts: dict[str, list[str]] = {
        "critical": [],
        "public_contract": [],
        "migration": [],
        "security": [],
    }
    completed_reviews: dict[str, str] = {}

    if "change" in selected_stages:
        block = policy["block"]
        if block.get("require_clean_tree"):
            try:
                if not git_is_clean(root):
                    policy_failures.append(
                        "Current repository working tree is not clean"
                    )
            except ArchitectureError as exc:
                policy_failures.append(str(exc))
        selection_path = require_within_root(
            root,
            root / decision["decision"]["knowledge_selection_path"],
            "Greenfield Gate knowledge selection",
        )
        selection = _validate_file(selection_path, "knowledge-selection.schema.json")
        source_commit = base_commit or selection["inputs"].get(
            "project_commit",
            selection["inputs"].get("source_commit"),
        )
        if source_commit and source_commit != "unknown":
            try:
                head = current_git_commit(root)
                git_output(root, "cat-file", "-e", f"{source_commit}^{{commit}}")
                if not git_is_ancestor(root, source_commit, head):
                    policy_failures.append(
                        f"Greenfield source commit {source_commit} is not an "
                        f"ancestor of HEAD {head}"
                    )
                else:
                    changed_paths = git_changed_paths(root, source_commit, head)
                    if base_commit is not None:
                        base_changed_paths = set(changed_paths)
            except ArchitectureError as exc:
                policy_failures.append(str(exc))
        elif base_commit is not None:
            policy_failures.append("--base-commit does not identify a Git commit")
        else:
            warnings.append(
                "Greenfield change classification has no Git source commit; "
                "pass --base-commit for path-sensitive policy"
            )

        change_policy = policy["change_requirements"]
        change_impacts = {
            "critical": matching_paths(
                changed_paths,
                change_policy["critical_paths"],
            ),
            "public_contract": matching_paths(
                changed_paths,
                change_policy["public_contract_paths"],
            ),
            "migration": matching_paths(
                changed_paths,
                change_policy["migration_paths"],
            ),
            "security": matching_paths(
                changed_paths,
                change_policy["security_paths"],
            ),
        }
        freshness_sensitive = sorted(
            set(change_impacts["critical"]) | set(change_impacts["security"])
        )
        if (
            freshness_sensitive
            and change_policy["require_fresh_review_on_critical_change"]
        ):
            try:
                head = current_git_commit(root)
                completed_reviews = completed_required_reviews(
                    root,
                    config_root,
                    profile,
                    head=head,
                    freshness_strategy=block.get(
                        "freshness_strategy",
                        "exact-commit",
                    ),
                    evaluation_date=evaluation_date,
                    max_review_age_days=block["max_review_age_days"],
                )
                stale_sensitive: set[str] = set()
                for review_artifact in completed_reviews.values():
                    current_review = _facade_fn("validate_review", validate_review)(
                        Path(review_artifact)
                    )
                    review_commit = current_review["review"].get("commit")
                    if review_commit:
                        stale_sensitive.update(
                            set(freshness_sensitive)
                            & git_changed_paths(root, review_commit, head)
                        )
                if stale_sensitive:
                    policy_failures.append(
                        "Critical or security-sensitive paths changed after "
                        "required reviews: " + ", ".join(sorted(stale_sensitive))
                    )
            except ArchitectureError as exc:
                policy_failures.append(str(exc))
        if (
            change_impacts["public_contract"]
            and change_policy["require_decision_on_public_contract_change"]
            and decision["decision"]["status"] != "accepted"
        ):
            policy_failures.append(
                "Public contract changes require this Greenfield Decision to be "
                "accepted"
            )
        if (
            change_impacts["migration"]
            and change_policy["require_plan_on_migration_change"]
            and not active_plans
        ):
            policy_failures.append(
                "Migration changes require an active Greenfield implementation plan"
            )

    complete_plans = [plan for _, plan in plans if plan["plan"]["status"] == "complete"]
    if "release" in selected_stages:
        requirements = policy["release_requirements"]
        if requirements.get("require_completed_plans") and not complete_plans:
            policy_failures.append(
                "Accepted Greenfield decision requires a complete implementation "
                "plan with hashed completion evidence"
            )
        if requirements.get("require_no_dirty_tree"):
            try:
                if not git_is_clean(root):
                    policy_failures.append("Release gate requires a clean working tree")
            except ArchitectureError as exc:
                policy_failures.append(str(exc))

        required_kinds = set(requirements.get("required_review_kinds", []))
        if required_kinds and not completed_reviews:
            try:
                completed_reviews = completed_required_reviews(
                    root,
                    config_root,
                    profile,
                    head=current_git_commit(root),
                    freshness_strategy=policy["block"].get(
                        "freshness_strategy",
                        "exact-commit",
                    ),
                    evaluation_date=evaluation_date,
                    max_review_age_days=policy["block"]["max_review_age_days"],
                )
            except ArchitectureError as exc:
                policy_failures.append(str(exc))
        completed_kinds = {
            requirement["kind"]
            for requirement in profile["project"]["review_requirements"]
            if requirement["id"] in completed_reviews
        }
        missing_kinds = sorted(required_kinds - completed_kinds)
        if missing_kinds:
            policy_failures.append(
                "Release gate is missing trusted review kinds: "
                + ", ".join(missing_kinds)
            )

        completion_evidence = [
            evidence
            for plan in complete_plans
            for item in plan["items"]
            for evidence in item.get("completion_evidence", [])
        ]
        observed_types = {"source"} | {
            evidence["type"] for evidence in completion_evidence
        }
        missing_types = sorted(
            set(requirements.get("required_evidence_types", [])) - observed_types
        )
        if missing_types:
            policy_failures.append(
                "Release gate is missing evidence types: " + ", ".join(missing_types)
            )
        observed_providers = {
            evidence["provider_id"]
            for evidence in completion_evidence
            if evidence.get("provider_id")
        }
        missing_providers = sorted(
            set(requirements.get("required_provider_ids", [])) - observed_providers
        )
        if missing_providers:
            policy_failures.append(
                "Release gate is missing passed provider runs: "
                + ", ".join(missing_providers)
            )
        if (
            requirements.get("require_accepted_decisions")
            and decision["decision"]["status"] != "accepted"
        ):
            policy_failures.append("Release gate requires an accepted decision")

    passed = not policy_failures
    return {
        "status": "pass" if passed else "fail",
        "review": str(selected_decision_path),
        "review_id": decision["decision"]["id"],
        "subject_kind": "greenfield-decision",
        "decision": str(selected_decision_path),
        "design_brief": str(brief_path),
        "plans": [str(path) for path, _ in plans],
        "evaluated_on": evaluation_date.isoformat(),
        "blocking": [],
        "policy_failures": policy_failures,
        "baselined": [],
        "waived": [],
        "accepted_risks": [],
        "unverified": [],
        "expired_baseline": [],
        "pending_baseline": [],
        "expired_waivers": [],
        "expired_acceptances": [],
        "pending_acceptances": [],
        "evidence_resolution": [],
        "changed_paths": sorted(changed_paths),
        "base_changed_paths": sorted(base_changed_paths),
        "change_impacts": change_impacts,
        "required_reviews": completed_reviews,
        "stages": sorted(selected_stages),
        "warnings": warnings,
    }


def gate_portfolio(
    portfolio_root: Path,
    review_path: Path | None,
    today: date | None = None,
    mode: str = "all",
    base_commit: str | None = None,
) -> dict[str, Any]:
    portfolio_root = portfolio_root.resolve()
    return gate_from_config(
        portfolio_root,
        portfolio_root / ".architecture-portfolio",
        review_path,
        today,
        mode=mode,
        base_commit=base_commit,
    )


def print_gate_result(result: dict[str, Any]) -> None:
    print(f"Architecture gate: {result['status'].upper()}")
    label = (
        "Greenfield decision"
        if result.get("subject_kind") == "greenfield-decision"
        else "Review"
    )
    print(f"{label}: {result['review_id']} ({result['review']})")
    for failure in result["policy_failures"]:
        print(f"POLICY: {failure}")
    for finding in result["blocking"]:
        print(
            f"BLOCK: {finding['id']} [{finding['severity']}] "
            f"{finding['title']} — {finding['reason']}"
        )
    if result["baselined"]:
        print("BASELINED: " + ", ".join(result["baselined"]))
    if result["waived"]:
        print("WAIVED: " + ", ".join(result["waived"]))
    if result["accepted_risks"]:
        print("ACCEPTED RISK: " + ", ".join(result["accepted_risks"]))
    if result["expired_baseline"]:
        print("EXPIRED BASELINE: " + ", ".join(result["expired_baseline"]))
    if result["pending_baseline"]:
        print("PENDING BASELINE: " + ", ".join(result["pending_baseline"]))
    if result["expired_waivers"]:
        print("EXPIRED WAIVER: " + ", ".join(result["expired_waivers"]))
    if result["expired_acceptances"]:
        print("EXPIRED ACCEPTANCE: " + ", ".join(result["expired_acceptances"]))
    if result["pending_acceptances"]:
        print("PENDING ACCEPTANCE: " + ", ".join(result["pending_acceptances"]))
    for warning in result["warnings"]:
        print(f"WARN: {warning}")


def gate_result_to_sarif(result: dict[str, Any]) -> dict[str, Any]:
    rules: dict[str, dict[str, Any]] = {}
    sarif_results: list[dict[str, Any]] = []
    for finding in result["blocking"]:
        rule_id = finding["id"]
        rules.setdefault(
            rule_id,
            {
                "id": rule_id,
                "shortDescription": {"text": finding["title"]},
                "properties": {"severity": finding["severity"]},
            },
        )
        sarif_results.append(
            {
                "ruleId": rule_id,
                "level": (
                    "error"
                    if finding["severity"] in {"critical", "high"}
                    else "warning"
                ),
                "message": {"text": finding["reason"]},
            }
        )
    for index, failure in enumerate(result["policy_failures"], start=1):
        rule_id = f"ARCH-POLICY-{index:03d}"
        rules[rule_id] = {
            "id": rule_id,
            "shortDescription": {"text": "Architecture policy failure"},
        }
        sarif_results.append(
            {
                "ruleId": rule_id,
                "level": "error",
                "message": {"text": failure},
            }
        )
    return {
        "version": "2.1.0",
        "$schema": ("https://json.schemastore.org/sarif-2.1.0.json"),
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "Hengmu",
                        "version": TOOL_VERSION,
                        "rules": [rules[key] for key in sorted(rules)],
                    }
                },
                "results": sarif_results,
            }
        ],
    }
