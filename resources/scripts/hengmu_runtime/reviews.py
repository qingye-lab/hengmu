"""Review validation, Git evidence resolution, sealing, signatures, and diffing."""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from knowledge_model import (
    KnowledgeError,
    require_fresh_entries,
    validate_knowledge_tree,
)

from hengmu_runtime.foundation import (
    KNOWLEDGE_ROOT,
    REVIEW_EXECUTION_IMPACTS,
    REVIEW_KIND_CORE_PACK,
    SCHEMA_ROOT,
    ArchitectureError,
    _declared_review_snapshot,
    _facade_fn,
    _load_yaml,
    _validate_data,
    _validate_file,
    canonical_sha256,
    current_git_commit,
    effective_finding_severity,
    expected_rules,
    file_sha256,
    finding_fingerprint,
    finding_semantic_fingerprint,
    git_changed_paths,
    git_is_ancestor,
    git_is_clean,
    git_output,
    git_process,
    git_raw_output,
    load_rule_packs,
    local_rule_pack_roots,
    matching_paths,
    parse_timestamp,
    repository_identities_match,
    require_within_root,
    sha256_bytes,
    slugify,
    stable_finding_key,
    validate_profile_review_requirements,
    write_yaml,
)
from hengmu_runtime.providers import validate_evidence_run
from hengmu_runtime.selector_provenance import (
    validate_knowledge_selection_artifact,
    verify_selector_source_inputs,
)


def validate_governance_run(
    path: Path,
    *,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Validate an informational governance run record.

    A run manifest documents the surrounding high-risk workflow. It is never
    a substitute for a Review, an Evidence Provider run, an acceptance, a
    signature, or any other gate input. Consequently this validation checks
    shape, chronology, and path containment, but does not promote declared
    hashes or artifacts into trusted evidence.
    """
    payload = _validate_file(path, "governance-run-manifest.schema.json")
    run = payload["run"]
    started_at = parse_timestamp(run["started_at"], "run.started_at")
    completed_at = parse_timestamp(run["completed_at"], "run.completed_at")
    if completed_at < started_at:
        raise ArchitectureError(f"{path} completes before it starts")

    path_records: list[tuple[str, str]] = [
        ("run.source.scope", scoped_path) for scoped_path in run["source"]["scope"]
    ]
    path_records.extend(
        ("run.selected_knowledge", item["path"]) for item in run["selected_knowledge"]
    )
    path_records.extend(("run.tools_used", item["path"]) for item in run["tools_used"])
    path_records.extend(
        ("run.artifacts_written", item["path"]) for item in run["artifacts_written"]
    )
    for field, relative_path in path_records:
        candidate = Path(relative_path)
        if candidate.is_absolute() or ".." in candidate.parts or "\\" in relative_path:
            raise ArchitectureError(
                f"{path} {field} path escapes repository: {relative_path}"
            )
        if project_root is not None:
            require_within_root(
                project_root,
                project_root.resolve() / candidate,
                f"{path}:{field}",
            )

    for field, records in (
        ("run.selected_knowledge", run["selected_knowledge"]),
        ("run.tools_used", run["tools_used"]),
    ):
        ids = [item["id"] for item in records]
        if len(ids) != len(set(ids)):
            raise ArchitectureError(f"{path} repeats an ID in {field}")
        paths = [item["path"] for item in records]
        if len(paths) != len(set(paths)):
            raise ArchitectureError(f"{path} repeats a path in {field}")
    artifact_paths = [item["path"] for item in run["artifacts_written"]]
    if len(artifact_paths) != len(set(artifact_paths)):
        raise ArchitectureError(f"{path} repeats a path in run.artifacts_written")
    return payload


def validate_coverage_evidence_binding(
    item: dict[str, Any],
    root: Path,
    expected_commit: str,
    label: str,
) -> None:
    relative = Path(item["path"])
    if relative.is_absolute() or ".." in relative.parts or "\\" in item["path"]:
        raise ArchitectureError(f"{label} path escapes the repository")
    expected = git_output(root, "rev-parse", f"{expected_commit}^{{commit}}")
    observed = git_output(root, "rev-parse", f"{item['commit']}^{{commit}}")
    if observed != expected:
        raise ArchitectureError(f"{label} is not bound to the reviewed commit")
    object_name = f"{observed}:{relative.as_posix()}"
    git_output(root, "cat-file", "-e", object_name)
    blob_sha = git_output(root, "rev-parse", object_name)
    if blob_sha != item["blob_sha"]:
        raise ArchitectureError(f"{label} blob SHA does not match")
    if "line_start" in item:
        content = git_raw_output(root, "show", object_name)
        lines = content.splitlines()
        line_start = item["line_start"]
        line_end = item.get("line_end", line_start)
        if line_end < line_start or line_end > len(lines):
            raise ArchitectureError(f"{label} line range is invalid")


def validate_review(
    path: Path,
    *,
    rule_pack_ids: list[str] | None = None,
    strict_trust: bool = False,
    repository_root: Path | None = None,
    allow_unverifiable_historical: bool = False,
    require_current_selection: bool = False,
    allow_stale_knowledge: bool = False,
    _expect_candidate: bool = False,
) -> dict[str, Any]:
    data = _validate_file(path, "review.schema.json")
    if _expect_candidate and data["review"]["verification_state"] != "candidates":
        raise ArchitectureError(f"{path} source candidate is not a candidate review")
    finding_ids: set[str] = set()
    findings = data["findings"]

    for index, finding in enumerate(findings):
        source = Path(f"{path}#findings[{index}]")
        if not isinstance(finding, dict):
            raise ArchitectureError(f"{source} must be a mapping")
        _validate_data(finding, "finding.schema.json", source)
        finding_id = finding["id"]
        if finding_id in finding_ids:
            raise ArchitectureError(f"{path} has duplicate finding ID {finding_id}")
        finding_ids.add(finding_id)
        if finding["confidence"] < 0.60:
            raise ArchitectureError(
                f"{path} finding {finding_id} has confidence below 0.60"
            )
        if finding["kind"] == "strength" and (
            finding["severity"] != "info"
            or effective_finding_severity(finding) != "info"
        ):
            raise ArchitectureError(
                f"{path} strength {finding_id} must use severity 'info'"
            )
        if (
            finding["verification"]["status"] == "rejected"
            and finding["status"] != "rejected"
        ):
            raise ArchitectureError(
                f"{path} rejected finding {finding_id} must have status 'rejected'"
            )
        if finding.get("fingerprint"):
            expected_fingerprint = finding_fingerprint(
                data["review"]["subject"]["id"],
                finding,
            )
            if finding["fingerprint"] != expected_fingerprint:
                raise ArchitectureError(
                    f"{path} finding {finding_id} fingerprint does not match content"
                )
        if data["schema_version"] == "1.2":
            required_finding_fields = (
                "fingerprint",
                "evidence_level",
                "evidence_fingerprint",
                "fact_inference_boundary",
                "applicability",
                "source_candidate_ids",
                "rule_pack_version",
                "staleness_state",
                "quality_attribute_impacts",
                "decision_references",
            )
            missing_finding_fields = [
                field for field in required_finding_fields if field not in finding
            ]
            if missing_finding_fields:
                raise ArchitectureError(
                    f"{path} 1.2 finding {finding_id} is missing: "
                    + ", ".join(missing_finding_fields)
                )
            expected_evidence_fingerprint = canonical_sha256(finding["evidence"])
            if finding["evidence_fingerprint"] != expected_evidence_fingerprint:
                raise ArchitectureError(
                    f"{path} finding {finding_id} evidence_fingerprint "
                    "does not match evidence"
                )

    review_state = data["review"]["verification_state"]
    verification_states = [finding["verification"]["status"] for finding in findings]
    if review_state == "candidates":
        non_candidates = [
            finding["id"]
            for finding in findings
            if finding["verification"]["status"] != "candidate"
        ]
        if non_candidates:
            raise ArchitectureError(
                f"{path} is a candidate review but contains verified IDs: "
                + ", ".join(non_candidates)
            )
    elif "candidate" in verification_states:
        candidate_ids = [
            finding["id"]
            for finding in findings
            if finding["verification"]["status"] == "candidate"
        ]
        raise ArchitectureError(
            f"{path} is verified but still has candidate IDs: "
            + ", ".join(candidate_ids)
        )

    if strict_trust:
        if data["schema_version"] not in {"1.1", "1.2"}:
            raise ArchitectureError(
                f"{path} uses legacy schema {data['schema_version']}; "
                "migrate to 1.1 or 1.2 before deterministic enforcement"
            )
        required_review_fields = (
            "repository_identity",
            "profile_sha256",
            "dirty_tree",
            "rule_packs",
            "scope_manifest",
        )
        missing_review_fields = [
            field for field in required_review_fields if field not in data["review"]
        ]
        if missing_review_fields:
            raise ArchitectureError(
                f"{path} trusted review is missing: " + ", ".join(missing_review_fields)
            )
        if (
            data["schema_version"] == "1.2"
            and data["review"]["kind"] != "portfolio"
            and not allow_unverifiable_historical
            and not data["review"].get("commit")
        ):
            raise ArchitectureError(
                f"{path} current trusted project Review requires review.commit"
            )
        for scoped_path in data["review"]["scope_manifest"]:
            scoped = Path(scoped_path)
            if scoped.is_absolute() or ".." in scoped.parts:
                raise ArchitectureError(
                    f"{path} scope_manifest path escapes repository: {scoped_path}"
                )
        if review_state == "verified":
            if not data.get("coverage_complete"):
                raise ArchitectureError(f"{path} verified coverage is not complete")
            if "verification_run" not in data["review"]:
                raise ArchitectureError(f"{path} has no verification_run")
            if "source_candidate" not in data["review"]:
                raise ArchitectureError(f"{path} has no source_candidate binding")
            verification_run = data["review"]["verification_run"]
            run_started = datetime.fromisoformat(
                verification_run["started_at"].replace("Z", "+00:00")
            )
            run_completed = datetime.fromisoformat(
                verification_run["completed_at"].replace("Z", "+00:00")
            )
            if run_completed < run_started:
                raise ArchitectureError(
                    f"{path} verification run completes before it starts"
                )
            for finding in findings:
                verification = finding["verification"]
                if verification["status"] == "candidate":
                    continue
                required_verification = (
                    "level",
                    "verifier",
                    "verified_at",
                    "source_candidate",
                )
                missing = [
                    field
                    for field in required_verification
                    if field not in verification
                ]
                if missing:
                    raise ArchitectureError(
                        f"{path} finding {finding['id']} verification is missing: "
                        + ", ".join(missing)
                    )
                if not finding.get("fingerprint"):
                    raise ArchitectureError(
                        f"{path} verified finding {finding['id']} has no fingerprint"
                    )
                if verification["verifier"]["run_id"] != verification_run["id"]:
                    raise ArchitectureError(
                        f"{path} finding {finding['id']} verifier run does not "
                        "match review verification_run"
                    )
                verifier_identity = verification["verifier"]["identity"]
                if verifier_identity not in data["review"]["reviewers"]:
                    raise ArchitectureError(
                        f"{path} finding {finding['id']} verifier is absent "
                        "from review.reviewers"
                    )
                if (
                    verification.get("verified_by", verifier_identity)
                    != verifier_identity
                ):
                    raise ArchitectureError(
                        f"{path} finding {finding['id']} verified_by conflicts "
                        "with verifier identity"
                    )
                level = verification["level"]
                if (
                    level in {"V3", "V4", "V5"}
                    and verification["verifier"]["type"] != "human"
                ):
                    raise ArchitectureError(
                        f"{path} finding {finding['id']} {level} verification "
                        "requires a human verifier"
                    )
                if level == "V5" and "signature" not in data["review"]:
                    raise ArchitectureError(
                        f"{path} finding {finding['id']} V5 verification "
                        "requires a signed review"
                    )
                verified_at = datetime.fromisoformat(
                    verification["verified_at"].replace("Z", "+00:00")
                )
                if not run_started <= verified_at <= run_completed:
                    raise ArchitectureError(
                        f"{path} finding {finding['id']} verified_at is outside "
                        "the verification run"
                    )

    expected_counts = {
        "raw_findings": len(findings),
        "confirmed": verification_states.count("confirmed"),
        "rejected": verification_states.count("rejected"),
        "needs_evidence": verification_states.count("needs-evidence"),
    }
    for key, expected in expected_counts.items():
        actual = data["summary"][key]
        if actual != expected:
            raise ArchitectureError(
                f"{path} summary.{key} is {actual}, expected {expected}"
            )

    coverage_ids: set[str] = set()
    finding_coverage: dict[str, list[str]] = {}
    for coverage in data["coverage"]:
        if coverage["rule_id"] in coverage_ids:
            raise ArchitectureError(
                f"{path} has duplicate coverage rule {coverage['rule_id']}"
            )
        coverage_ids.add(coverage["rule_id"])
        missing = sorted(set(coverage["finding_ids"]) - finding_ids)
        if missing:
            raise ArchitectureError(
                f"{path} coverage {coverage['rule_id']} references unknown IDs: "
                + ", ".join(missing)
            )
        if coverage["status"] != "assessed" and not coverage.get("reason"):
            raise ArchitectureError(
                f"{path} coverage {coverage['rule_id']} requires a reason for "
                f"{coverage['status']}"
            )
        if (
            strict_trust
            and data["schema_version"] == "1.2"
            and not allow_unverifiable_historical
            and coverage["status"] == "assessed"
            and not coverage.get("evidence")
        ):
            raise ArchitectureError(
                f"{path} assessed coverage {coverage['rule_id']} has no evidence"
            )
        for finding_id in coverage["finding_ids"]:
            finding_coverage.setdefault(finding_id, []).append(coverage["rule_id"])

    by_id = {finding["id"]: finding for finding in findings}
    for finding_id, coverage_rules in finding_coverage.items():
        expected_rule = by_id[finding_id]["rule_id"]
        if coverage_rules != [expected_rule]:
            raise ArchitectureError(
                f"{path} finding {finding_id} must appear only under "
                f"coverage rule {expected_rule}"
            )
    missing_coverage_findings = sorted(finding_ids - set(finding_coverage))
    if missing_coverage_findings:
        raise ArchitectureError(
            f"{path} findings missing from coverage: "
            + ", ".join(missing_coverage_findings)
        )

    if rule_pack_ids is not None:
        allowed_pack_ids = set(rule_pack_ids)
        declared_pack_items = data["review"].get("rule_packs", [])
        declared_pack_ids = [item["id"] for item in declared_pack_items]
        if len(declared_pack_ids) != len(set(declared_pack_ids)):
            raise ArchitectureError(f"{path} declares a rule pack more than once")
        unknown_declared = sorted(set(declared_pack_ids) - allowed_pack_ids)
        if unknown_declared:
            raise ArchitectureError(
                f"{path} declares rule packs absent from project profile: "
                + ", ".join(unknown_declared)
            )
        effective_pack_ids = declared_pack_ids or list(rule_pack_ids)
        if strict_trust and not declared_pack_ids:
            raise ArchitectureError(f"{path} trusted review declares no rule packs")
        required_core = REVIEW_KIND_CORE_PACK[data["review"]["kind"]]
        if strict_trust and required_core not in effective_pack_ids:
            raise ArchitectureError(
                f"{path} {data['review']['kind']} review must load {required_core}"
            )
        packs = load_rule_packs(
            effective_pack_ids,
            (
                local_rule_pack_roots(repository_root)
                if repository_root is not None
                else None
            ),
        )
        wrong_kind = sorted(
            pack_id
            for pack_id, record in packs.items()
            if record["payload"]["review_kind"] != data["review"]["kind"]
        )
        if wrong_kind:
            raise ArchitectureError(
                f"{path} loads Rule Packs for a different review kind: "
                + ", ".join(wrong_kind)
            )
        rules = expected_rules(packs)
        unknown_coverage = sorted(coverage_ids - set(rules))
        missing_rules = sorted(set(rules) - coverage_ids)
        if unknown_coverage:
            raise ArchitectureError(
                f"{path} coverage references unloaded rules: "
                + ", ".join(unknown_coverage)
            )
        if strict_trust and missing_rules:
            raise ArchitectureError(
                f"{path} coverage is missing loaded rules: " + ", ".join(missing_rules)
            )
        declared_packs = {item["id"]: item for item in declared_pack_items}
        if strict_trust and set(declared_packs) != set(packs):
            raise ArchitectureError(
                f"{path} declared rule packs do not match effective review packs"
            )
        for pack_id, record in packs.items():
            declaration = declared_packs.get(pack_id)
            if declaration is None:
                continue
            if declaration["version"] != record["payload"]["version"]:
                raise ArchitectureError(
                    f"{path} rule pack {pack_id} version does not match bundle"
                )
            if declaration["sha256"] != file_sha256(record["path"]):
                raise ArchitectureError(
                    f"{path} rule pack {pack_id} hash does not match bundle"
                )

    if strict_trust and repository_root is not None:
        root = repository_root.resolve()
        profile_path = require_within_root(
            root,
            root / data["review"].get("profile", ".architecture/profile.yaml"),
            "review.profile",
        )
        if data["review"]["profile_sha256"] != file_sha256(profile_path):
            raise ArchitectureError(
                f"{path} profile hash does not match {profile_path}"
            )
        if data["schema_version"] == "1.2":
            profile = _validate_file(profile_path, "project-profile.schema.json")
            facts_binding = data["repository_facts"]
            facts_path = require_within_root(
                root,
                root / facts_binding["path"],
                "review.repository_facts.path",
            )
            facts = _validate_file(facts_path, "repository-facts.schema.json")
            if facts_binding["sha256"] != file_sha256(facts_path):
                raise ArchitectureError(
                    f"{path} repository facts hash does not match {facts_path}"
                )
            declared_facts_root = Path(facts["repository"]["root"])
            facts_root = (
                root
                if declared_facts_root == Path()
                else declared_facts_root.expanduser().resolve()
            )
            if facts_root != root:
                raise ArchitectureError(
                    f"{path} repository facts describe a different root"
                )
            facts_commit = facts["repository"]["commit"]
            review_commit = data["review"].get("commit", "unknown")
            if (
                facts_commit != "unknown"
                and review_commit != "unknown"
                and facts_commit != review_commit
            ):
                raise ArchitectureError(
                    f"{path} repository facts commit does not match the Review"
                )
            profile_facts = profile["project"].get("repository_facts")
            if profile_facts is None:
                raise ArchitectureError(
                    f"{path} 1.2 Profile has no repository_facts binding"
                )
            profile_facts_path = require_within_root(
                root,
                root / profile_facts["path"],
                "profile.project.repository_facts.path",
            )
            if (
                profile_facts_path != facts_path
                or profile_facts["sha256"] != facts_binding["sha256"]
            ):
                raise ArchitectureError(
                    f"{path} Profile and Review bind different repository facts"
                )
            selection_binding = data["knowledge_selection"]
            selection_path = require_within_root(
                root,
                root / selection_binding["path"],
                "review.knowledge_selection.path",
            )
            if allow_stale_knowledge:
                selection = _facade_fn(
                    "validate_knowledge_selection_artifact",
                    validate_knowledge_selection_artifact,
                )(
                    selection_path,
                    facts_path=facts_path,
                    profile_path=profile_path,
                    require_trusted_runtime=not allow_unverifiable_historical,
                    require_current_runtime=require_current_selection,
                    allow_stale_knowledge=True,
                )
            else:
                selection = _facade_fn(
                    "validate_knowledge_selection_artifact",
                    validate_knowledge_selection_artifact,
                )(
                    selection_path,
                    facts_path=facts_path,
                    profile_path=profile_path,
                    require_trusted_runtime=not allow_unverifiable_historical,
                    require_current_runtime=require_current_selection,
                )
            if selection_binding["sha256"] != file_sha256(selection_path):
                raise ArchitectureError(
                    f"{path} knowledge selection hash does not match {selection_path}"
                )
            selected = {
                item["id"]: {
                    "version": item["version"],
                    "sha256": item["sha256"],
                }
                for item in data["selected_knowledge"]
            }
            if len(selected) != len(data["selected_knowledge"]):
                raise ArchitectureError(f"{path} repeats a selected knowledge ID")
            expected_selected = {
                item["id"]: {
                    "version": item["version"],
                    "sha256": item["sha256"],
                }
                for item in selection["selection"]
            }
            if selected != expected_selected:
                raise ArchitectureError(
                    f"{path} selected_knowledge does not match its selection artifact"
                )
            try:
                manifest, bundled_knowledge = _facade_fn(
                    "validate_knowledge_tree", validate_knowledge_tree
                )(KNOWLEDGE_ROOT, schema_root=SCHEMA_ROOT, allow_stale=True)
                if not allow_stale_knowledge:
                    require_fresh_entries(manifest, set(selected))
            except KnowledgeError as exc:
                raise ArchitectureError(str(exc)) from exc
            for entry_id, snapshot in selected.items():
                entry = bundled_knowledge.get(entry_id)
                if entry is None:
                    raise ArchitectureError(
                        f"{path} selects unknown knowledge {entry_id}"
                    )
                if (
                    not allow_unverifiable_historical
                    and snapshot["version"] != entry.metadata["version"]
                ):
                    raise ArchitectureError(
                        f"{path} knowledge {entry_id} version is stale"
                    )
                if (
                    not allow_unverifiable_historical
                    and snapshot["sha256"] != entry.sha256
                ):
                    raise ArchitectureError(
                        f"{path} knowledge {entry_id} hash is stale"
                    )
            selected_paths = {
                item["id"]: item["path"] for item in selection["selection"]
            }
            for entry_id, entry in bundled_knowledge.items():
                if entry_id not in selected_paths:
                    continue
                expected_path = entry.path.relative_to(KNOWLEDGE_ROOT).as_posix()
                if selected_paths[entry_id] != expected_path:
                    raise ArchitectureError(
                        f"{path} knowledge {entry_id} selection path is stale"
                    )
            critical_flows_path = require_within_root(
                root,
                root / profile["project"]["critical_flows_file"],
                "profile.project.critical_flows_file",
            )
            headings = re.findall(
                r"^## (?!Flow template\s*$)(.+?)\s*$",
                critical_flows_path.read_text(encoding="utf-8"),
                flags=re.MULTILINE,
            )
            expected_flow_ids = {slugify(heading) for heading in headings}
            flow_coverage = {
                item["id"]: item for item in data["critical_flow_coverage"]
            }
            if len(flow_coverage) != len(data["critical_flow_coverage"]):
                raise ArchitectureError(f"{path} repeats a critical-flow coverage ID")
            if set(flow_coverage) != expected_flow_ids:
                missing = sorted(expected_flow_ids - set(flow_coverage))
                unknown = sorted(set(flow_coverage) - expected_flow_ids)
                details = []
                if missing:
                    details.append("missing " + ", ".join(missing))
                if unknown:
                    details.append("unknown " + ", ".join(unknown))
                raise ArchitectureError(
                    f"{path} critical-flow coverage mismatch: " + "; ".join(details)
                )
            for flow_id, item in flow_coverage.items():
                if item["status"] != "assessed" and not item.get("reason"):
                    raise ArchitectureError(
                        f"{path} critical flow {flow_id} requires a reason"
                    )
                if review_state == "verified" and item["status"] == "not_assessed":
                    raise ArchitectureError(
                        f"{path} verified review leaves critical flow "
                        f"{flow_id} not assessed"
                    )
                if (
                    not allow_unverifiable_historical
                    and item["status"] == "assessed"
                    and not item.get("evidence")
                ):
                    raise ArchitectureError(
                        f"{path} assessed critical flow {flow_id} has no evidence"
                    )
            if not allow_unverifiable_historical:
                review_commit = data["review"].get("commit")
                if review_commit is None:
                    raise ArchitectureError(
                        f"{path} current coverage evidence requires review.commit"
                    )
                for coverage in data["coverage"]:
                    for index, item in enumerate(coverage.get("evidence", [])):
                        validate_coverage_evidence_binding(
                            item,
                            root,
                            review_commit,
                            f"{path} coverage {coverage['rule_id']} evidence {index}",
                        )
                for flow_id, coverage in flow_coverage.items():
                    for index, item in enumerate(coverage.get("evidence", [])):
                        validate_coverage_evidence_binding(
                            item,
                            root,
                            review_commit,
                            f"{path} critical flow {flow_id} evidence {index}",
                        )
        reviewed_commit = data["review"].get("commit")
        historical_evidence = bool(
            allow_unverifiable_historical
            and reviewed_commit
            and reviewed_commit != current_git_commit(root)
        )
        provider_runs: dict[Path, dict[str, Any]] = {}
        for reference in data.get("tool_evidence", []):
            try:
                run_path = require_within_root(
                    root,
                    root / reference["run_path"],
                    "review.tool_evidence.run_path",
                )
                if reference["run_sha256"] != file_sha256(run_path):
                    raise ArchitectureError(
                        f"{path} tool evidence hash does not match {run_path}"
                    )
                evidence_run = validate_evidence_run(
                    run_path,
                    root,
                    require_passed=True,
                )
            except ArchitectureError:
                if not historical_evidence:
                    raise
                continue
            if evidence_run["run"]["provider_id"] != reference["provider_id"]:
                raise ArchitectureError(
                    f"{path} tool evidence provider does not match {run_path}"
                )
            provider_runs[run_path] = evidence_run
            if (
                reviewed_commit is not None
                and evidence_run["run"]["commit"] != reviewed_commit
            ):
                raise ArchitectureError(
                    f"{path} tool evidence commit does not match review commit"
                )
        for finding in findings:
            deterministic_finding_evidence = False
            for item in finding["evidence"]:
                if item["type"] != "tool":
                    continue
                run_path = require_within_root(
                    root,
                    root / item["provider_run"],
                    f"{path} finding {finding['id']} tool evidence",
                )
                referenced_run = provider_runs.get(run_path)
                if referenced_run is None:
                    if historical_evidence:
                        continue
                    raise ArchitectureError(
                        f"{path} finding {finding['id']} tool evidence is not "
                        "declared in review.tool_evidence"
                    )
                if item["provider_run_sha256"] != file_sha256(run_path):
                    raise ArchitectureError(
                        f"{path} finding {finding['id']} tool evidence hash "
                        "does not match its run"
                    )
                if referenced_run["run"]["provider_id"] != item["provider_id"]:
                    raise ArchitectureError(
                        f"{path} finding {finding['id']} tool evidence provider "
                        "does not match its run"
                    )
                if referenced_run["run"]["trust"] == "deterministic":
                    deterministic_finding_evidence = True
            if (
                finding["verification"].get("level") in {"V4", "V5"}
                and not deterministic_finding_evidence
                and not historical_evidence
            ):
                raise ArchitectureError(
                    f"{path} finding {finding['id']} "
                    f"{finding['verification']['level']} verification requires "
                    "a passed deterministic tool evidence run cited by the Finding"
                )
        if review_state == "verified":
            source = data["review"]["source_candidate"]
            candidate_path = require_within_root(
                root,
                root / source["path"],
                "review.source_candidate.path",
            )
            if data["schema_version"] == "1.2":
                candidate = _facade_fn("validate_review", validate_review)(
                    candidate_path,
                    rule_pack_ids=rule_pack_ids,
                    strict_trust=True,
                    repository_root=root,
                    allow_unverifiable_historical=allow_unverifiable_historical,
                    require_current_selection=require_current_selection,
                    allow_stale_knowledge=allow_stale_knowledge,
                    _expect_candidate=True,
                )
            else:
                candidate = _facade_fn("validate_review", validate_review)(
                    candidate_path, _expect_candidate=True
                )
            candidate_subject = candidate["review"]["subject"]["id"]
            if candidate_subject != data["review"]["subject"]["id"] or (
                "repository_identity" in candidate["review"]
                and not repository_identities_match(
                    candidate["review"]["repository_identity"],
                    data["review"]["repository_identity"],
                )
            ):
                raise ArchitectureError(
                    f"{path} source candidate subject or repository identity differs"
                )
            verified_snapshot = _declared_review_snapshot(data["review"])
            candidate_snapshot = _declared_review_snapshot(candidate["review"])
            source_snapshot = _declared_review_snapshot(source)
            if (
                data["schema_version"] == "1.2"
                and not allow_unverifiable_historical
                and not source_snapshot
            ):
                raise ArchitectureError(
                    f"{path} source candidate has no explicit repository snapshot"
                )
            if source_snapshot and source_snapshot != verified_snapshot:
                raise ArchitectureError(
                    f"{path} source candidate repository snapshot does not match "
                    "the verified Review"
                )
            if candidate_snapshot != verified_snapshot:
                raise ArchitectureError(
                    f"{path} source candidate Review commits do not match the "
                    "verified Review"
                )
            if candidate["review"]["id"] != source["review_id"]:
                raise ArchitectureError(
                    f"{path} source candidate review ID does not match"
                )
            if file_sha256(candidate_path) != source["sha256"]:
                raise ArchitectureError(f"{path} source candidate hash does not match")
            candidate_findings = {
                finding["id"]: finding for finding in candidate["findings"]
            }
            verified_findings = {finding["id"]: finding for finding in data["findings"]}
            if set(candidate_findings) != set(verified_findings):
                raise ArchitectureError(
                    f"{path} verified Finding IDs do not match source candidate"
                )
            for finding_id, finding in verified_findings.items():
                candidate_semantic = finding_semantic_fingerprint(
                    candidate_subject,
                    candidate_findings[finding_id],
                )
                verified_semantic = finding_semantic_fingerprint(
                    data["review"]["subject"]["id"],
                    finding,
                )
                if verified_semantic != candidate_semantic:
                    raise ArchitectureError(
                        f"{path} finding {finding_id} semantics differ from "
                        "source candidate"
                    )
                finding_source = finding["verification"]["source_candidate"]
                if (
                    finding_source["review_id"] != source["review_id"]
                    or finding_source["sha256"] != source["sha256"]
                ):
                    raise ArchitectureError(
                        f"{path} finding {finding_id} candidate binding does "
                        "not match review binding"
                    )

    return data


def evidence_path(item: dict[str, Any]) -> str | None:
    path_value = item.get("path")
    if isinstance(path_value, str) and path_value:
        return path_value
    location = item.get("location", "")
    if "://" in location or not location:
        return None
    candidate = location.rsplit(":", 1)[0]
    return candidate if candidate else None


def verify_review_evidence(
    review: dict[str, Any],
    repository_root: Path,
    *,
    include_candidates: bool = False,
) -> list[dict[str, str]]:
    root = repository_root.resolve()
    results: list[dict[str, str]] = []
    repository_identity = review["review"].get(
        "repository_identity",
        review["review"]["subject"]["id"],
    )
    reviewed_commit = (
        review["review"].get("commit")
        if review.get("schema_version") == "1.2"
        else None
    )
    resolved_reviewed_commit = (
        git_output(root, "rev-parse", f"{reviewed_commit}^{{commit}}")
        if reviewed_commit
        else None
    )
    verify_candidates = (
        include_candidates or review["review"].get("verification_state") == "candidates"
    )
    target_statuses = {"confirmed", "candidate"} if verify_candidates else {"confirmed"}
    for finding in review["findings"]:
        if finding["verification"]["status"] not in target_statuses:
            continue
        current_evidence = False
        for index, item in enumerate(finding["evidence"]):
            if item["type"] == "tool":
                run_path = require_within_root(
                    root,
                    root / item["provider_run"],
                    f"Finding {finding['id']} tool evidence",
                )
                if item["provider_run_sha256"] != file_sha256(run_path):
                    raise ArchitectureError(
                        f"Finding {finding['id']} evidence {index} provider "
                        "run hash does not match"
                    )
                evidence_run = validate_evidence_run(
                    run_path,
                    root,
                    require_passed=True,
                )
                if evidence_run["run"]["provider_id"] != item["provider_id"]:
                    raise ArchitectureError(
                        f"Finding {finding['id']} evidence {index} provider "
                        "does not match run"
                    )
                current_evidence = True
                results.append(
                    {
                        "finding_id": finding["id"],
                        "evidence": str(index),
                        "status": "resolved",
                        "provider_id": item["provider_id"],
                    }
                )
                continue
            if item["type"] in {"runtime", "history", "document"}:
                results.append(
                    {
                        "finding_id": finding["id"],
                        "evidence": str(index),
                        "status": "not-resolved",
                        "reason": (
                            f"{item['type']} evidence requires its owning provider"
                        ),
                    }
                )
                continue
            path_text = evidence_path(item)
            commit = item.get("commit", item.get("source_commit"))
            if (
                not path_text
                or not commit
                or not re.fullmatch(
                    r"[a-fA-F0-9]{7,64}",
                    commit,
                )
            ):
                raise ArchitectureError(
                    f"Finding {finding['id']} evidence {index} requires a "
                    "repository path and Git commit"
                )
            if item.get("repository", repository_identity) != repository_identity:
                raise ArchitectureError(
                    f"Finding {finding['id']} evidence {index} repository "
                    "does not match review subject"
                )
            relative = Path(path_text)
            if relative.is_absolute() or ".." in relative.parts:
                raise ArchitectureError(
                    f"Finding {finding['id']} evidence {index} path escapes repository"
                )
            object_name = f"{commit}:{relative.as_posix()}"
            resolved_evidence_commit = git_output(
                root,
                "rev-parse",
                f"{commit}^{{commit}}",
            )
            if (
                resolved_reviewed_commit is not None
                and resolved_evidence_commit != resolved_reviewed_commit
                and not item.get("historical", False)
            ):
                raise ArchitectureError(
                    f"Finding {finding['id']} evidence {index} is from another "
                    "snapshot and is not classified historical"
                )
            if (
                resolved_reviewed_commit is not None
                and resolved_evidence_commit == resolved_reviewed_commit
                and not item.get("historical", False)
            ):
                current_evidence = True
            process = git_process(root, "cat-file", "-e", object_name)
            if process.returncode != 0:
                raise ArchitectureError(
                    f"Finding {finding['id']} evidence {index} cannot resolve "
                    f"{object_name}"
                )
            blob_sha = git_output(root, "rev-parse", object_name)
            if item.get("blob_sha") and item["blob_sha"] != blob_sha:
                raise ArchitectureError(
                    f"Finding {finding['id']} evidence {index} blob SHA changed"
                )
            content = git_raw_output(root, "show", object_name)
            lines = content.splitlines()
            line_start = item.get("line_start")
            line_end = item.get("line_end", line_start)
            if line_start is not None and (
                line_end is None or line_end < line_start or line_end > len(lines)
            ):
                raise ArchitectureError(
                    f"Finding {finding['id']} evidence {index} line range is invalid"
                )
            symbol = item.get("symbol")
            if symbol and symbol not in content:
                raise ArchitectureError(
                    f"Finding {finding['id']} evidence {index} symbol "
                    f"{symbol!r} is absent at {object_name}"
                )
            excerpt = item.get("excerpt")
            selected_content = content
            if line_start is not None and line_end is not None:
                selected_content = "\n".join(lines[line_start - 1 : line_end])
            if excerpt and excerpt not in selected_content:
                raise ArchitectureError(
                    f"Finding {finding['id']} evidence {index} excerpt is "
                    "absent from the bound source range"
                )
            if (
                excerpt
                and item.get("excerpt_sha256")
                and sha256_bytes(excerpt.encode("utf-8")) != item["excerpt_sha256"]
            ):
                raise ArchitectureError(
                    f"Finding {finding['id']} evidence {index} excerpt hash "
                    "does not match"
                )
            results.append(
                {
                    "finding_id": finding["id"],
                    "evidence": str(index),
                    "status": "resolved",
                    "blob_sha": blob_sha,
                }
            )
        if review.get("schema_version") == "1.2" and not current_evidence:
            raise ArchitectureError(
                f"Finding {finding['id']} has no evidence bound to the reviewed "
                "repository snapshot"
            )
    return results


def find_latest_review(reviews_root: Path) -> Path:
    try:
        resolved_root = reviews_root.resolve()
    except (OSError, RuntimeError) as exc:
        raise ArchitectureError(
            f"Cannot resolve reviews directory {reviews_root}: {exc}"
        ) from exc
    candidates: list[tuple[datetime, str, Path]] = []
    for path in sorted(resolved_root.glob("*-verified.yaml")):
        safe_path = require_within_root(resolved_root, path, "verified review")
        if not safe_path.is_file():
            raise ArchitectureError(
                f"Verified review is not a regular file: {safe_path}"
            )
        payload = _facade_fn("validate_review", validate_review)(safe_path)
        if payload["review"]["verification_state"] != "verified":
            continue
        performed_at = parse_timestamp(
            str(payload["review"]["performed_at"]),
            f"{safe_path}:review.performed_at",
        )
        candidates.append((performed_at, payload["review"]["id"], safe_path))
    if not candidates:
        raise ArchitectureError(f"No verified review found in {reviews_root}")
    candidates.sort(key=lambda item: (item[0], item[1], item[2].name))
    return candidates[-1][2]


def validate_history_anchors(
    repository_root: Path,
    review_path: Path | None = None,
    *,
    verify_selector_inputs: bool = False,
) -> dict[str, Any]:
    """Require selector and reviewed implementation commits in HEAD history."""
    root = repository_root.resolve()
    selector_source_path = root / "resources" / "selector-source.json"
    selector_source = _validate_file(
        selector_source_path,
        "selector-source.schema.json",
    )
    if review_path is None:
        review_path = find_latest_review(root / ".architecture" / "reviews")
    elif not review_path.is_absolute():
        review_path = root / review_path
    review_path = require_within_root(root, review_path, "history anchor review")
    review = _facade_fn("validate_review", validate_review)(review_path)
    reviewed_commit = review["review"].get("commit")
    if not reviewed_commit or reviewed_commit == "unknown":
        raise ArchitectureError(
            f"{review_path} does not identify a reviewed implementation commit"
        )
    head = current_git_commit(root)
    anchors = {
        "selector_source": selector_source["commit"],
        "reviewed_implementation": reviewed_commit,
    }
    for name, commit in anchors.items():
        git_output(root, "cat-file", "-e", f"{commit}^{{commit}}")
        if not git_is_ancestor(root, commit, head):
            raise ArchitectureError(
                f"{name} anchor {commit} is not an ancestor of HEAD {head}; "
                "preserve history and merge with a merge commit"
            )
    try:
        anchored_manifest = json.loads(
            git_raw_output(
                root,
                "show",
                f"{selector_source['commit']}:.codex-plugin/plugin.json",
            )
        )
    except json.JSONDecodeError as exc:
        raise ArchitectureError(
            "Selector source anchor contains a malformed plugin manifest"
        ) from exc
    if anchored_manifest.get("version") != selector_source["plugin_version"]:
        raise ArchitectureError(
            "Selector source anchor plugin version does not match "
            "resources/selector-source.json"
        )
    drifted_inputs = verify_selector_source_inputs(root, selector_source)
    if verify_selector_inputs and drifted_inputs:
        raise ArchitectureError(
            "Selector source anchor "
            f"{anchors['selector_source']} drifted from current inputs: "
            + ", ".join(drifted_inputs)
        )
    return {
        "head": head,
        "selector_source": {
            "path": selector_source_path.relative_to(root).as_posix(),
            "commit": anchors["selector_source"],
            "drifted_inputs": drifted_inputs,
        },
        "reviewed_implementation": {
            "review": review_path.relative_to(root).as_posix(),
            "commit": anchors["reviewed_implementation"],
        },
    }


def verify_ssh_artifact_signature(
    artifact_path: Path,
    signature: dict[str, Any],
    root: Path,
    signature_policy: dict[str, Any],
    artifact_label: str,
) -> None:
    if signature["namespace"] != signature_policy["namespace"]:
        raise ArchitectureError(
            f"{artifact_path} signature namespace does not match policy"
        )
    signature_path = require_within_root(
        root,
        root / signature["path"],
        f"{artifact_label}.signature.path",
    )
    allowed_signers = require_within_root(
        root,
        root / signature_policy["allowed_signers_file"],
        "artifact_signatures.allowed_signers_file",
    )
    if not signature_path.is_file():
        raise ArchitectureError(f"Missing {artifact_label} signature: {signature_path}")
    if not allowed_signers.is_file():
        raise ArchitectureError(f"Missing allowed signers file: {allowed_signers}")
    ssh_keygen = shutil.which("ssh-keygen")
    if ssh_keygen is None:
        raise ArchitectureError(
            f"ssh-keygen is required for {artifact_label} signature verification"
        )
    process = subprocess.run(
        [
            ssh_keygen,
            "-Y",
            "verify",
            "-f",
            str(allowed_signers),
            "-I",
            signature["identity"],
            "-n",
            signature["namespace"],
            "-s",
            str(signature_path),
        ],
        input=artifact_path.read_bytes(),
        capture_output=True,
        check=False,
    )
    if process.returncode != 0:
        detail = (
            process.stderr.decode("utf-8", errors="replace").strip()
            or process.stdout.decode("utf-8", errors="replace").strip()
            or "signature verification failed"
        )
        raise ArchitectureError(f"{artifact_path} SSH signature is invalid: {detail}")


def verify_review_signature(
    review_path: Path,
    review: dict[str, Any],
    root: Path,
    signature_policy: dict[str, Any],
) -> None:
    signature = review["review"].get("signature")
    if signature is None:
        raise ArchitectureError(f"{review_path} has no detached review signature")
    verify_ssh_artifact_signature(
        review_path,
        signature,
        root,
        signature_policy,
        "review",
    )


def review_diff(
    before_path: Path,
    after_path: Path,
    *,
    project_root: Path | None = None,
) -> dict[str, Any]:
    validation: dict[str, Any] = {}
    if project_root is not None:
        root = project_root.resolve()
        if not before_path.is_absolute():
            before_path = root / before_path
        if not after_path.is_absolute():
            after_path = root / after_path
        before_path = require_within_root(root, before_path, "review diff before")
        after_path = require_within_root(root, after_path, "review diff after")
        profile = _validate_file(
            root / ".architecture" / "profile.yaml",
            "project-profile.schema.json",
        )
        validation = {
            "rule_pack_ids": profile["project"]["rule_packs"],
            "strict_trust": True,
            "repository_root": root,
        }
    before = _facade_fn("validate_review", validate_review)(
        before_path.resolve(), **validation
    )
    after = _facade_fn("validate_review", validate_review)(
        after_path.resolve(), **validation
    )
    before_subject = before["review"]["subject"]["id"]
    after_subject = after["review"]["subject"]["id"]
    if before_subject != after_subject:
        raise ArchitectureError(
            "Review diff requires the same subject, got "
            f"{before_subject} and {after_subject}"
        )
    if before["review"]["kind"] != after["review"]["kind"]:
        raise ArchitectureError("Review diff requires the same review kind")

    before_findings = {item["id"]: item for item in before["findings"]}
    after_findings = {item["id"]: item for item in after["findings"]}
    before_ids = set(before_findings)
    after_ids = set(after_findings)
    comparable_fields = (
        "kind",
        "rule_id",
        "title",
        "invariant",
        "severity",
        "calibrated_severity",
        "confidence",
        "verification",
        "status",
        "evidence",
        "impact",
        "counter_evidence",
        "last_seen",
        "tags",
    )
    changed: list[dict[str, Any]] = []
    unchanged: list[str] = []
    for finding_id in sorted(before_ids & after_ids):
        previous = before_findings[finding_id]
        current = after_findings[finding_id]
        fields = [
            field
            for field in comparable_fields
            if previous.get(field) != current.get(field)
        ]
        if fields:
            changed.append(
                {
                    "id": finding_id,
                    "changed_fields": fields,
                    "before": {
                        "severity": effective_finding_severity(previous),
                        "status": previous["status"],
                        "verification": previous["verification"]["status"],
                        "fingerprint": previous.get("fingerprint"),
                        "stable_key": stable_finding_key(previous),
                    },
                    "after": {
                        "severity": effective_finding_severity(current),
                        "status": current["status"],
                        "verification": current["verification"]["status"],
                        "fingerprint": current.get("fingerprint"),
                        "stable_key": stable_finding_key(current),
                    },
                }
            )
        else:
            unchanged.append(finding_id)

    before_coverage = {
        item["rule_id"]: {
            "status": item["status"],
            "reason": item.get("reason"),
            "finding_ids": item["finding_ids"],
        }
        for item in before["coverage"]
    }
    after_coverage = {
        item["rule_id"]: {
            "status": item["status"],
            "reason": item.get("reason"),
            "finding_ids": item["finding_ids"],
        }
        for item in after["coverage"]
    }
    coverage_changes = [
        {
            "rule_id": rule_id,
            "before": before_coverage.get(rule_id),
            "after": after_coverage.get(rule_id),
        }
        for rule_id in sorted(set(before_coverage) | set(after_coverage))
        if before_coverage.get(rule_id) != after_coverage.get(rule_id)
    ]
    added = sorted(after_ids - before_ids)
    removed = sorted(before_ids - after_ids)
    removed_by_key: dict[str, list[str]] = {}
    for finding_id in removed:
        removed_by_key.setdefault(
            stable_finding_key(before_findings[finding_id]), []
        ).append(finding_id)
    added_by_key: dict[str, list[str]] = {}
    for finding_id in added:
        added_by_key.setdefault(
            stable_finding_key(after_findings[finding_id]), []
        ).append(finding_id)
    correlated = [
        {
            "stable_key": key,
            "before_ids": sorted(removed_by_key[key]),
            "after_ids": sorted(added_by_key[key]),
        }
        for key in sorted(set(removed_by_key) & set(added_by_key))
    ]
    return {
        "schema_version": "1.0",
        "subject": before_subject,
        "kind": before["review"]["kind"],
        "before": {
            "review_id": before["review"]["id"],
            "performed_at": before["review"]["performed_at"],
            "commit": before["review"].get("commit"),
        },
        "after": {
            "review_id": after["review"]["id"],
            "performed_at": after["review"]["performed_at"],
            "commit": after["review"].get("commit"),
        },
        "summary": {
            "added": len(added),
            "removed": len(removed),
            "changed": len(changed),
            "unchanged": len(unchanged),
            "correlated": len(correlated),
            "coverage_changed": len(coverage_changes),
        },
        "added": [
            {
                "id": finding_id,
                "severity": effective_finding_severity(after_findings[finding_id]),
                "status": after_findings[finding_id]["status"],
                "verification": after_findings[finding_id]["verification"]["status"],
                "stable_key": stable_finding_key(after_findings[finding_id]),
            }
            for finding_id in added
        ],
        "removed": [
            {
                "id": finding_id,
                "severity": effective_finding_severity(before_findings[finding_id]),
                "status": before_findings[finding_id]["status"],
                "verification": before_findings[finding_id]["verification"]["status"],
                "stable_key": stable_finding_key(before_findings[finding_id]),
            }
            for finding_id in removed
        ],
        "changed": changed,
        "unchanged": unchanged,
        "correlated": correlated,
        "coverage_changes": coverage_changes,
    }


def review_bindings(project_root: Path, candidate_path: Path) -> dict[str, Any]:
    root = project_root.resolve()
    if not candidate_path.is_absolute():
        candidate_path = root / candidate_path
    candidate_path = require_within_root(root, candidate_path, "candidate review")
    profile_path = root / ".architecture" / "profile.yaml"
    profile = _validate_file(profile_path, "project-profile.schema.json")
    candidate = _facade_fn("validate_review", validate_review)(
        candidate_path,
        rule_pack_ids=profile["project"]["rule_packs"],
        strict_trust=True,
        repository_root=root,
        require_current_selection=True,
    )
    if candidate["review"]["verification_state"] != "candidates":
        raise ArchitectureError("Bindings require a candidate review")
    declared = [item["id"] for item in candidate["review"].get("rule_packs", [])]
    pack_ids = declared or [REVIEW_KIND_CORE_PACK[candidate["review"]["kind"]]]
    unknown = sorted(set(pack_ids) - set(profile["project"]["rule_packs"]))
    if unknown:
        raise ArchitectureError(
            "Candidate review declares packs absent from project profile: "
            + ", ".join(unknown)
        )
    packs = load_rule_packs(
        pack_ids,
        local_rule_pack_roots(root),
    )
    return {
        "repository_identity": profile["project"]["id"],
        "commit": current_git_commit(root),
        "dirty_tree": not git_is_clean(root),
        "profile": profile_path.relative_to(root).as_posix(),
        "profile_sha256": file_sha256(profile_path),
        "source_candidate": {
            "path": candidate_path.relative_to(root).as_posix(),
            "review_id": candidate["review"]["id"],
            "sha256": file_sha256(candidate_path),
        },
        "rule_packs": [
            {
                "id": pack_id,
                "version": record["payload"]["version"],
                "sha256": file_sha256(record["path"]),
            }
            for pack_id, record in sorted(packs.items())
        ],
        "finding_fingerprints": {
            finding["id"]: finding_fingerprint(
                candidate["review"]["subject"]["id"],
                finding,
            )
            for finding in candidate["findings"]
        },
        "finding_stable_keys": {
            finding["id"]: stable_finding_key(finding)
            for finding in candidate["findings"]
        },
    }


def _seal_git_evidence_item(
    root: Path,
    item: dict[str, Any],
    *,
    default_commit: str | None,
    default_repository: str | None = None,
    include_repository: bool = False,
) -> None:
    if item.get("type") in {"tool", "runtime", "history", "document"}:
        return
    path_text = evidence_path(item)
    if not path_text:
        return
    relative = Path(path_text)
    if relative.is_absolute() or ".." in relative.parts or "\\" in path_text:
        raise ArchitectureError(f"Evidence path escapes repository: {path_text}")
    commit = item.get("commit") or item.get("source_commit") or default_commit
    if not commit or not re.fullmatch(r"[a-fA-F0-9]{7,64}", str(commit)):
        raise ArchitectureError(f"Evidence for {path_text} requires a valid Git commit")
    normalized_path = relative.as_posix()
    item["path"] = normalized_path
    item["commit"] = str(commit)
    if include_repository:
        if default_repository and not item.get("repository"):
            item["repository"] = default_repository
        if "source_commit" in item:
            item["source_commit"] = str(commit)
    object_name = f"{commit}:{normalized_path}"
    process = git_process(root, "cat-file", "-e", object_name)
    if process.returncode != 0:
        raise ArchitectureError(f"Cannot resolve Git evidence object {object_name}")
    item["blob_sha"] = git_output(root, "rev-parse", object_name)
    excerpt = item.get("excerpt")
    if isinstance(excerpt, str) and excerpt:
        item["excerpt_sha256"] = sha256_bytes(excerpt.encode("utf-8"))


def seal_review(
    project_root: Path,
    review_path: Path,
    *,
    output_path: Path | None = None,
    in_place: bool = False,
    historical: bool = False,
    allow_stale_knowledge: bool = False,
) -> dict[str, Any]:
    """Deterministically populate cryptographic hashes, Git blob SHAs, and counts.

    Never fabricates findings, evidence, or verification states. Validates the
    sealed review and resolves Git evidence before atomically writing output.
    """
    if output_path is not None and in_place:
        raise ArchitectureError("Pass either output_path or in_place, not both")
    root = project_root.resolve()
    source_path = (
        review_path.resolve()
        if review_path.is_absolute()
        else (root / review_path).resolve()
    )
    source_path = require_within_root(root, source_path, "review")
    target_path: Path | None = None
    if in_place:
        if historical or git_output(
            root,
            "--literal-pathspecs",
            "ls-tree",
            "HEAD",
            "--",
            source_path.relative_to(root).as_posix(),
        ):
            raise ArchitectureError(
                "Refusing to overwrite a historical or committed review. "
                "Use --output with a new path."
            )
        target_path = source_path
    elif output_path is not None:
        resolved_output = (
            output_path.resolve()
            if output_path.is_absolute()
            else (root / output_path).resolve()
        )
        target_path = require_within_root(root, resolved_output, "output review")

    data = copy.deepcopy(_load_yaml(source_path))
    review = data.get("review")
    if not isinstance(review, dict):
        raise ArchitectureError(f"{source_path} is missing a 'review' mapping")
    if "signature" in review and target_path is not None:
        raise ArchitectureError("Cannot reseal a signed review. Seal before signing.")

    profile_ref = review.get("profile") or ".architecture/profile.yaml"
    profile_path = require_within_root(root, root / profile_ref, "review.profile")
    profile = _validate_file(profile_path, "project-profile.schema.json")
    review["profile"] = profile_path.relative_to(root).as_posix()
    review.setdefault("repository_identity", profile["project"]["id"])
    review["profile_sha256"] = file_sha256(profile_path)
    if "dirty_tree" not in review:
        review["dirty_tree"] = not git_is_clean(root)

    if "commits" not in review and (
        not review.get("commit") or review.get("commit") == "unknown"
    ):
        review["commit"] = current_git_commit(root)
    default_commit = review.get("commit")

    project_path = require_within_root(
        root, root / ".architecture" / "profile.yaml", "project profile"
    )
    project = (
        profile
        if profile_path == project_path
        else _validate_file(project_path, "project-profile.schema.json")
    )
    requirements = validate_profile_review_requirements(project, project_path)
    workflow = review.get("workflow")
    requirement = next((item for item in requirements if item["id"] == workflow), None)
    if requirement is None or requirement["kind"] != review.get("kind"):
        raise ArchitectureError(
            f"Review kind or workflow {workflow} differs from profile"
        )
    for identity in (review["repository_identity"], profile["project"]["id"]):
        if not isinstance(identity, str) or not repository_identities_match(
            identity, project["project"]["id"]
        ):
            raise ArchitectureError("Review repository identity differs from profile")
    pack_ids = list(requirement["rule_packs"])
    declared = review.get("rule_packs", [])
    if not isinstance(declared, list) or any(
        not isinstance(item, dict) or not isinstance(item.get("id"), str)
        for item in declared
    ):
        raise ArchitectureError("Review Rule Packs require a list of IDs")
    if declared and sorted(item["id"] for item in declared) != sorted(pack_ids):
        raise ArchitectureError(
            f"Review Rule Packs do not match profile workflow {workflow}"
        )
    packs = load_rule_packs(pack_ids, local_rule_pack_roots(root))
    review["rule_packs"] = [
        {
            "id": pack_id,
            "version": record["payload"]["version"],
            "sha256": file_sha256(record["path"]),
        }
        for pack_id, record in sorted(packs.items())
    ]
    rule_versions = {
        rule["id"]: record["payload"]["version"]
        for record in packs.values()
        for rule in record["payload"]["rules"]
    }

    if data.get("schema_version") == "1.2":
        facts_binding = data.get("repository_facts")
        facts_path: Path | None = None
        if isinstance(facts_binding, dict) and facts_binding.get("path"):
            facts_path = require_within_root(
                root,
                root / facts_binding["path"],
                "review.repository_facts.path",
            )
            facts_binding["sha256"] = file_sha256(facts_path)
        selection_binding = data.get("knowledge_selection")
        if isinstance(selection_binding, dict) and selection_binding.get("path"):
            selection_path = require_within_root(
                root,
                root / selection_binding["path"],
                "review.knowledge_selection.path",
            )
            selection = _facade_fn(
                "validate_knowledge_selection_artifact",
                validate_knowledge_selection_artifact,
            )(
                selection_path,
                facts_path=facts_path,
                profile_path=profile_path,
                require_trusted_runtime=True,
                require_current_runtime=not historical,
                allow_stale_knowledge=allow_stale_knowledge,
            )
            selection_binding["sha256"] = file_sha256(selection_path)
            data["selected_knowledge"] = [
                {
                    "id": item["id"],
                    "version": item["version"],
                    "sha256": item["sha256"],
                }
                for item in selection["selection"]
            ]

    source_candidate_binding: dict[str, Any] | None = None
    if review.get("verification_state") == "verified":
        source_candidate = review.get("source_candidate")
        if not isinstance(source_candidate, dict) or not source_candidate.get("path"):
            raise ArchitectureError(
                f"{source_path} verified review requires review.source_candidate.path"
            )
        candidate_path = require_within_root(
            root,
            root / source_candidate["path"],
            "review.source_candidate.path",
        )
        candidate_data = _load_yaml(candidate_path)
        source_candidate["path"] = candidate_path.relative_to(root).as_posix()
        source_candidate["review_id"] = candidate_data["review"]["id"]
        source_candidate["sha256"] = file_sha256(candidate_path)
        if "commit" in candidate_data["review"]:
            source_candidate["commit"] = candidate_data["review"]["commit"]
        elif "commits" in candidate_data["review"]:
            source_candidate["commits"] = copy.deepcopy(
                candidate_data["review"]["commits"]
            )
        source_candidate_binding = {
            "review_id": source_candidate["review_id"],
            "sha256": source_candidate["sha256"],
        }

    for row in data.get("coverage", []):
        if isinstance(row, dict) and isinstance(row.get("evidence"), list):
            for item in row["evidence"]:
                if isinstance(item, dict):
                    _seal_git_evidence_item(root, item, default_commit=default_commit)

    for row in data.get("critical_flow_coverage", []):
        if isinstance(row, dict) and isinstance(row.get("evidence"), list):
            for item in row["evidence"]:
                if isinstance(item, dict):
                    _seal_git_evidence_item(root, item, default_commit=default_commit)

    subject_id = review["subject"]["id"]
    repository_identity = review["repository_identity"]
    findings = data.get("findings", [])
    for finding in findings:
        if not isinstance(finding, dict):
            continue
        if (
            data.get("schema_version") == "1.2"
            and "rule_pack_version" not in finding
            and finding.get("rule_id") in rule_versions
        ):
            finding["rule_pack_version"] = rule_versions[finding["rule_id"]]
        if source_candidate_binding is not None and isinstance(
            finding.get("verification"), dict
        ):
            finding["verification"]["source_candidate"] = dict(source_candidate_binding)
        for item in finding.get("evidence", []):
            if isinstance(item, dict):
                _seal_git_evidence_item(
                    root,
                    item,
                    default_commit=default_commit,
                    default_repository=repository_identity,
                    include_repository=True,
                )
        finding["evidence_fingerprint"] = canonical_sha256(finding["evidence"])
        finding["fingerprint"] = finding_fingerprint(subject_id, finding)

    summary = data.get("summary")
    if isinstance(summary, dict):
        statuses = [
            finding["verification"]["status"]
            for finding in findings
            if isinstance(finding, dict)
            and isinstance(finding.get("verification"), dict)
        ]
        summary["raw_findings"] = len(findings)
        summary["confirmed"] = statuses.count("confirmed")
        summary["rejected"] = statuses.count("rejected")
        summary["needs_evidence"] = statuses.count("needs-evidence")

    stage_dir = (target_path or source_path).parent
    stage_dir.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=".seal-review-",
        suffix=".yaml",
        dir=stage_dir,
    )
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        write_yaml(temp_path, data)
        validated = _facade_fn("validate_review", validate_review)(
            temp_path,
            rule_pack_ids=project["project"]["rule_packs"],
            strict_trust=True,
            repository_root=root,
            require_current_selection=not historical,
            allow_stale_knowledge=allow_stale_knowledge,
        )
        _facade_fn("verify_review_evidence", verify_review_evidence)(validated, root)
        if target_path is not None:
            if in_place:
                temp_path.replace(target_path)
            else:
                # Publish the complete staged file only if the name is still free.
                try:
                    target_path.hardlink_to(temp_path)
                except FileExistsError as exc:
                    raise ArchitectureError(
                        f"Refusing to overwrite existing output: {target_path}"
                    ) from exc
                except OSError as exc:
                    raise ArchitectureError(
                        f"Cannot publish sealed review at {target_path}: {exc}"
                    ) from exc
    finally:
        temp_path.unlink(missing_ok=True)
    return data


def _declared_repository_paths(
    values: list[str],
    field: str,
    *,
    allow_empty: bool = False,
) -> list[str]:
    if not values and not allow_empty:
        raise ArchitectureError(f"Review execution plan requires explicit {field}")
    normalized: set[str] = set()
    for value in values:
        candidate = Path(value)
        if candidate.is_absolute() or ".." in candidate.parts or "\\" in value:
            raise ArchitectureError(
                f"Review execution plan {field} escapes repository: {value}"
            )
        normalized.add(candidate.as_posix() or ".")
    return sorted(normalized)


def _path_in_scope(path: str, scope: list[str]) -> bool:
    return any(
        scoped == "." or path == scoped or path.startswith(scoped.rstrip("/") + "/")
        for scoped in scope
    )


def plan_review_execution(
    project_root: Path,
    review_path: Path,
    *,
    base_commit: str,
    scope: list[str],
) -> dict[str, Any]:
    """Build a deterministic, non-authoritative review execution payload.

    This payload binds execution inputs and records what must be reassessed. It
    deliberately does not claim architecture quality or promote a prior
    assessment to ``passed``; prior coverage is context only.
    """
    root = project_root.resolve()
    if not root.is_dir():
        raise ArchitectureError(f"Project directory does not exist: {root}")
    review_path = review_path if review_path.is_absolute() else root / review_path
    review_path = require_within_root(
        root,
        review_path,
        "review execution prior review",
    )
    profile_path = root / ".architecture" / "profile.yaml"
    profile = _validate_file(profile_path, "project-profile.schema.json")
    validate_profile_review_requirements(profile, profile_path)
    review = _facade_fn("validate_review", validate_review)(
        review_path,
        rule_pack_ids=profile["project"]["rule_packs"],
        strict_trust=True,
        repository_root=root,
        require_current_selection=True,
    )
    if review["review"]["verification_state"] != "verified":
        raise ArchitectureError(
            "Review execution planning requires a verified prior review"
        )
    reviewed_commit = review["review"].get("commit")
    if not reviewed_commit or reviewed_commit != base_commit:
        raise ArchitectureError(
            "Review execution plan base_commit must exactly match the prior "
            "verified review commit"
        )
    git_output(root, "cat-file", "-e", f"{base_commit}^{{commit}}")
    head = current_git_commit(root)
    if not git_is_ancestor(root, base_commit, head):
        raise ArchitectureError(
            f"Review execution plan base commit {base_commit} is not an ancestor "
            f"of HEAD {head}"
        )
    if not git_is_clean(root):
        raise ArchitectureError(
            "Review execution planning requires a clean working tree so paths "
            "bind to commits"
        )

    declared_scope = _declared_repository_paths(scope, "scope")
    declared_changed = sorted(git_changed_paths(root, base_commit, head))
    gate_policy = _validate_file(
        root / ".architecture" / "gate-policy.yaml",
        "gate-policy.schema.json",
    )
    change_requirements = gate_policy["change_requirements"]
    impact_patterns = {
        "critical": change_requirements["critical_paths"],
        "security": change_requirements["security_paths"],
        "public_contract": change_requirements["public_contract_paths"],
        "migration": change_requirements["migration_paths"],
    }
    changed_set = set(declared_changed)
    impact_paths = {
        key: matching_paths(changed_set, impact_patterns[key])
        for key in REVIEW_EXECUTION_IMPACTS
    }
    impact = {key: bool(impact_paths[key]) for key in REVIEW_EXECUTION_IMPACTS}

    packs = load_rule_packs(
        profile["project"]["rule_packs"],
        local_rule_pack_roots(root),
    )
    rule_ids = sorted(expected_rules(packs))
    coverage = {item["rule_id"]: item for item in review["coverage"]}
    evidence_by_rule: dict[str, set[str]] = {}
    for finding in review["findings"]:
        evidence_by_rule.setdefault(finding["rule_id"], set()).update(
            path
            for item in finding["evidence"]
            if (path := evidence_path(item)) is not None
        )
    rule_execution = []
    for rule_id in rule_ids:
        prior = coverage.get(rule_id)
        overlap = sorted(evidence_by_rule.get(rule_id, set()) & set(declared_changed))
        rule_execution.append(
            {
                "id": rule_id,
                "prior_status": prior["status"] if prior else "unassessed",
                "changed_evidence_paths": overlap,
                "reuse": (
                    "context-only"
                    if prior and prior["status"] == "assessed"
                    else "none"
                ),
                "action": "reassess",
            }
        )

    critical_flows_path = require_within_root(
        root,
        root / profile["project"]["critical_flows_file"],
        "profile.project.critical_flows_file",
    )
    headings = re.findall(
        r"^## (?!Flow template\s*$)(.+?)\s*$",
        critical_flows_path.read_text(encoding="utf-8"),
        flags=re.MULTILINE,
    )
    prior_flows = {
        item["id"]: item for item in review.get("critical_flow_coverage", [])
    }
    critical_flow_execution = [
        {
            "id": flow_id,
            "prior_status": prior_flows.get(flow_id, {}).get("status", "unassessed"),
            "reuse": (
                "context-only"
                if prior_flows.get(flow_id, {}).get("status") == "assessed"
                else "none"
            ),
            "action": "reassess",
        }
        for flow_id in sorted({slugify(heading) for heading in headings})
    ]
    out_of_scope = sorted(
        path for path in declared_changed if not _path_in_scope(path, declared_scope)
    )
    if out_of_scope:
        raise ArchitectureError(
            "Review execution scope excludes changed paths: " + ", ".join(out_of_scope)
        )
    return {
        "runtime_payload_version": "1.0",
        "kind": "review-execution-plan",
        "repository": {
            "project_id": profile["project"]["id"],
            "base_commit": base_commit,
            "head_commit": head,
        },
        "prior_verified_review": {
            "path": review_path.relative_to(root).as_posix(),
            "id": review["review"]["id"],
            "commit": reviewed_commit,
            "sha256": file_sha256(review_path),
        },
        "changed_paths": declared_changed,
        "scope": declared_scope,
        "scope_exclusions": out_of_scope,
        "impact": {key: impact[key] for key in REVIEW_EXECUTION_IMPACTS},
        "impact_paths": {key: impact_paths[key] for key in REVIEW_EXECUTION_IMPACTS},
        "execution": {
            "architecture_quality_inferred": False,
            "rules": rule_execution,
            "critical_flows": critical_flow_execution,
            "guardrails": [
                "Prior assessments are context-only and never pass current execution.",
                "Every listed rule and critical flow requires explicit reassessment.",
                "Out-of-scope changed paths require explicit scope resolution.",
            ],
        },
    }
