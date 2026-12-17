"""Project and portfolio control-plane initialization and validation."""

from __future__ import annotations

import argparse
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from build_project_profile import build_profile, derive_domains
from inspect_repository import inspect_repository

from hengmu_runtime.decisions import (
    validate_decision,
    validate_plan,
)
from hengmu_runtime.foundation import (
    REVIEW_KIND_CORE_PACK,
    REVIEW_WORKFLOW_KIND,
    TEMPLATE_ROOT,
    TRUSTED_POLICY_VERSIONS,
    ArchitectureError,
    _facade_fn,
    _load_yaml,
    _validate_data,
    _validate_file,
    ensure_unique_entries,
    file_sha256,
    load_rule_packs,
    local_rule_pack_roots,
    parse_date,
    repository_identities_match,
    require_within_root,
    resolve_from_root,
    resolve_path,
    slugify,
    validate_profile_review_requirements,
    validate_review_rule_pack_kinds,
    write_yaml,
)
from hengmu_runtime.providers import validate_evidence_provider_config
from hengmu_runtime.reviews import validate_review


def validate_risk_acceptances(path: Path) -> dict[str, Any]:
    data = _validate_file(path, "risk-acceptance.schema.json")
    ensure_unique_entries(data["acceptances"], "finding_id", path)
    for entry in data["acceptances"]:
        if entry["accepted_by"] == entry["approved_by"]:
            raise ArchitectureError(
                f"{path} risk acceptance {entry['finding_id']} requires "
                "separate accepter and approver identities"
            )
        accepted_at = datetime.fromisoformat(
            entry["accepted_at"].replace("Z", "+00:00")
        ).date()
        expires_on = parse_date(
            entry["expires_on"],
            f"{path}:{entry['finding_id']}.expires_on",
        )
        if expires_on < accepted_at:
            raise ArchitectureError(
                f"{path} risk acceptance {entry['finding_id']} expires "
                "before it is accepted"
            )
    return data


def validate_baseline(path: Path) -> dict[str, Any]:
    data = _validate_file(path, "baseline.schema.json")
    ensure_unique_entries(data["findings"], "id", path)
    for entry in data["findings"]:
        recorded_on = parse_date(
            entry["recorded_on"],
            f"{path}:{entry['id']}.recorded_on",
        )
        if entry.get("expires_on") is None:
            continue
        expires_on = parse_date(
            entry["expires_on"],
            f"{path}:{entry['id']}.expires_on",
        )
        if expires_on < recorded_on:
            raise ArchitectureError(
                f"{path} baseline {entry['id']} expires before it is recorded"
            )
    return data


def validate_project(root: Path) -> list[Path]:
    root = resolve_path(root, "project root")
    config_root = root / ".architecture"
    profile_path = config_root / "profile.yaml"
    policy_path = config_root / "gate-policy.yaml"
    baseline_path = config_root / "baseline.yaml"
    risk_acceptance_path = config_root / "risk-acceptances.yaml"
    provider_config_path = config_root / "evidence-providers.yaml"

    profile = _validate_file(profile_path, "project-profile.schema.json")
    repository_facts_path: Path | None = None
    if "repository_facts" in profile["project"]:
        binding = profile["project"]["repository_facts"]
        repository_facts_path = resolve_from_root(root, binding["path"])
        _validate_file(
            repository_facts_path,
            "repository-facts.schema.json",
        )
        if binding["sha256"] != file_sha256(repository_facts_path):
            raise ArchitectureError(
                f"{profile_path} repository facts hash does not match "
                f"{repository_facts_path}"
            )
    review_requirements = validate_profile_review_requirements(profile, profile_path)
    policy = _validate_file(policy_path, "gate-policy.schema.json")
    validate_baseline(baseline_path)
    if risk_acceptance_path.is_file():
        validate_risk_acceptances(risk_acceptance_path)
    elif policy["schema_version"] in TRUSTED_POLICY_VERSIONS:
        raise ArchitectureError(f"Missing file: {risk_acceptance_path}")
    validate_evidence_provider_config(provider_config_path)
    rule_packs = load_rule_packs(
        profile["project"]["rule_packs"],
        local_rule_pack_roots(root),
    )
    validate_review_rule_pack_kinds(
        review_requirements,
        rule_packs,
        profile_path,
    )

    if policy["schema_version"] in TRUSTED_POLICY_VERSIONS:
        configured_acceptance_path = resolve_from_root(
            root,
            policy["risk_acceptances_file"],
        )
        if configured_acceptance_path != risk_acceptance_path.resolve():
            raise ArchitectureError(
                "Project risk_acceptances_file must resolve to "
                f"{risk_acceptance_path.resolve()}"
            )

    validated = [
        profile_path,
        policy_path,
        baseline_path,
    ]
    if repository_facts_path is not None:
        validated.append(repository_facts_path)
    if risk_acceptance_path.is_file():
        validated.append(risk_acceptance_path)
    validated.append(provider_config_path)
    for field in ("constraints_file", "critical_flows_file"):
        expected = resolve_from_root(root, profile["project"][field])
        if not expected.is_file():
            raise ArchitectureError(
                f"Profile field project.{field} points to missing file: {expected}"
            )
        validated.append(expected)

    reviews_root = resolve_from_root(root, profile["project"]["review_output"])
    if not reviews_root.is_dir():
        raise ArchitectureError(f"Missing review output directory: {reviews_root}")

    review_records: dict[str, Path] = {}
    decision_artifacts: list[tuple[Path, dict[str, Any]]] = []
    decision_records: dict[str, tuple[Path, dict[str, Any]]] = {}
    plan_artifacts: list[tuple[Path, dict[str, Any]]] = []
    for artifact in sorted(reviews_root.glob("*.yaml")):
        payload = _load_yaml(artifact)
        if "review" in payload:
            review = _facade_fn("validate_review", validate_review)(
                artifact,
                rule_pack_ids=profile["project"]["rule_packs"],
                strict_trust=payload.get("schema_version") in {"1.1", "1.2"}
                and payload["review"].get("verification_state") == "verified",
                repository_root=root,
                allow_unverifiable_historical=True,
            )
            repository_identity = review["review"].get("repository_identity")
            if repository_identity is not None and not repository_identities_match(
                repository_identity,
                profile["project"]["id"],
            ):
                raise ArchitectureError(
                    f"{artifact} repository_identity does not match project profile"
                )
            if review["review"]["id"] in review_records:
                raise ArchitectureError(
                    f"Duplicate review ID {review['review']['id']} in {reviews_root}"
                )
            review_records[review["review"]["id"]] = artifact
        elif "decision" in payload:
            decision_artifacts.append((artifact, payload))
        elif "plan" in payload:
            plan_artifacts.append((artifact, payload))
        else:
            raise ArchitectureError(
                f"Unknown YAML artifact in reviews directory: {artifact}"
            )
        validated.append(artifact)
    validate_decision_fn = _facade_fn("validate_decision", validate_decision)
    for artifact, payload in decision_artifacts:
        decision_meta = payload.get("decision")
        if (
            isinstance(decision_meta, dict)
            and decision_meta.get("decision_kind", "remediation") == "greenfield"
            and isinstance(decision_meta.get("source_context"), str)
        ):
            brief_path = require_within_root(
                root,
                root / decision_meta["source_context"],
                "decision source design brief",
            )
            decision = validate_decision_fn(
                artifact,
                design_brief_path=brief_path,
                repository_root=root,
                allow_unverifiable_historical=True,
            )
        elif (
            isinstance(decision_meta, dict)
            and isinstance(decision_meta.get("source_review"), str)
            and decision_meta["source_review"] in review_records
        ):
            decision = validate_decision_fn(
                artifact,
                review_path=review_records[decision_meta["source_review"]],
                repository_root=root,
                allow_unverifiable_historical=True,
            )
        else:
            decision = validate_decision_fn(
                artifact,
                repository_root=root,
                allow_unverifiable_historical=True,
            )
            if decision["decision"].get("decision_kind", "remediation") != "greenfield":
                raise ArchitectureError(
                    f"{artifact} references a missing source review "
                    f"{decision['decision']['source_review']}"
                )
        decision_id = decision["decision"]["id"]
        if decision_id in decision_records:
            raise ArchitectureError(
                f"Duplicate decision ID {decision_id} in {reviews_root}"
            )
        decision_records[decision_id] = (artifact, decision)
    for artifact, payload in plan_artifacts:
        source_decision_record = decision_records.get(
            payload["plan"].get("source_decision", "")
        )
        source_decision = (
            source_decision_record[0] if source_decision_record is not None else None
        )
        if (
            payload.get("schema_version") == "1.3"
            and payload["plan"].get("plan_kind") == "greenfield-implementation"
        ):
            if (
                source_decision_record is None
                or source_decision_record[1]["decision"].get(
                    "decision_kind", "remediation"
                )
                != "greenfield"
            ):
                raise ArchitectureError(
                    f"{artifact} references a missing Greenfield source decision"
                )
            brief_path = require_within_root(
                root,
                root / source_decision_record[1]["decision"]["source_context"],
                "plan source design brief",
            )
            _facade_fn("validate_plan", validate_plan)(
                artifact,
                decision_path=source_decision,
                design_brief_path=brief_path,
                repository_root=root,
                allow_unverifiable_historical=True,
            )
        else:
            source_review = review_records.get(payload["plan"]["source_review"])
            if source_review is None:
                raise ArchitectureError(
                    f"{artifact} references a missing source review "
                    f"{payload['plan']['source_review']}"
                )
            _facade_fn("validate_plan", validate_plan)(
                artifact,
                review_path=source_review,
                decision_path=source_decision,
                repository_root=root,
                allow_unverifiable_historical=True,
            )
    return validated


def validate_portfolio(root: Path) -> list[Path]:
    root = root.resolve()
    config_root = root / ".architecture-portfolio"
    registry_path = config_root / "portfolio.yaml"
    registry = _validate_file(registry_path, "portfolio.schema.json")
    policy_path = config_root / "gate-policy.yaml"
    baseline_path = config_root / "baseline.yaml"
    risk_acceptance_path = config_root / "risk-acceptances.yaml"
    policy = _validate_file(policy_path, "gate-policy.schema.json")
    validate_baseline(baseline_path)
    if risk_acceptance_path.is_file():
        validate_risk_acceptances(risk_acceptance_path)
    elif policy["schema_version"] in TRUSTED_POLICY_VERSIONS:
        raise ArchitectureError(f"Missing file: {risk_acceptance_path}")
    catalog_schemas = {
        "shared_capabilities": "shared-capabilities.schema.json",
        "technologies": "technology-catalog.schema.json",
        "dependencies": "dependency-map.schema.json",
    }
    if policy["schema_version"] in TRUSTED_POLICY_VERSIONS:
        configured_acceptance_path = resolve_from_root(
            root,
            policy["risk_acceptances_file"],
        )
        if configured_acceptance_path != risk_acceptance_path.resolve():
            raise ArchitectureError(
                "Portfolio risk_acceptances_file must resolve to "
                f"{risk_acceptance_path.resolve()}"
            )
    validated = [
        registry_path,
        policy_path,
        baseline_path,
    ]
    if risk_acceptance_path.is_file():
        validated.append(risk_acceptance_path)
    for key, schema_name in catalog_schemas.items():
        catalog_path = resolve_from_root(root, registry["catalogs"][key])
        _validate_file(catalog_path, schema_name)
        validated.append(catalog_path)

    project_ids = [project["id"] for project in registry["projects"]]
    duplicate_ids = sorted(
        {project_id for project_id in project_ids if project_ids.count(project_id) > 1}
    )
    if duplicate_ids:
        raise ArchitectureError(
            f"{registry_path} has duplicate project IDs: " + ", ".join(duplicate_ids)
        )
    known_ids = set(project_ids)
    for project in registry["projects"]:
        unknown = sorted(set(project["depends_on"]) - known_ids)
        if unknown:
            raise ArchitectureError(
                f"{registry_path} project {project['id']} depends on unknown IDs: "
                + ", ".join(unknown)
            )

    reviews_root = resolve_from_root(root, registry["portfolio"]["review_output"])
    if not reviews_root.is_dir():
        raise ArchitectureError(f"Missing portfolio review directory: {reviews_root}")
    review_records: dict[str, Path] = {}
    decision_records: dict[str, tuple[Path, dict[str, Any]]] = {}
    plan_artifacts: list[tuple[Path, dict[str, Any]]] = []
    for artifact in sorted(reviews_root.glob("*.yaml")):
        payload = _load_yaml(artifact)
        if "review" in payload:
            review = _facade_fn("validate_review", validate_review)(
                artifact,
                rule_pack_ids=["portfolio-core"],
                strict_trust=payload.get("schema_version") in {"1.1", "1.2"}
                and payload["review"].get("verification_state") == "verified",
                repository_root=root,
            )
            if review["review"].get("repository_identity") not in {
                None,
                registry["portfolio"]["id"],
            }:
                raise ArchitectureError(
                    f"{artifact} repository_identity does not match portfolio registry"
                )
            if review["review"]["id"] in review_records:
                raise ArchitectureError(
                    f"Duplicate review ID {review['review']['id']} in {reviews_root}"
                )
            review_records[review["review"]["id"]] = artifact
        elif "decision" in payload:
            decision = _facade_fn("validate_decision", validate_decision)(artifact)
            decision_id = decision["decision"]["id"]
            if decision_id in decision_records:
                raise ArchitectureError(
                    f"Duplicate decision ID {decision_id} in {reviews_root}"
                )
            decision_records[decision_id] = (artifact, decision)
        elif "plan" in payload:
            plan_artifacts.append((artifact, payload))
        else:
            raise ArchitectureError(
                f"Unknown YAML artifact in portfolio reviews: {artifact}"
            )
        validated.append(artifact)
    for artifact, decision in decision_records.values():
        if decision["decision"].get("decision_kind", "remediation") == "greenfield":
            brief_path = require_within_root(
                root,
                root / decision["decision"]["source_context"],
                "decision source design brief",
            )
            _facade_fn("validate_decision", validate_decision)(
                artifact, design_brief_path=brief_path
            )
        else:
            source_review = review_records.get(decision["decision"]["source_review"])
            if source_review is None:
                raise ArchitectureError(
                    f"{artifact} references a missing source review "
                    f"{decision['decision']['source_review']}"
                )
            _facade_fn("validate_decision", validate_decision)(
                artifact, review_path=source_review
            )
    for artifact, payload in plan_artifacts:
        source_decision_record = decision_records.get(
            payload["plan"].get("source_decision", "")
        )
        if (
            payload.get("schema_version") == "1.3"
            and payload["plan"].get("plan_kind") == "greenfield-implementation"
        ):
            if (
                source_decision_record is None
                or source_decision_record[1]["decision"].get(
                    "decision_kind", "remediation"
                )
                != "greenfield"
            ):
                raise ArchitectureError(
                    f"{artifact} references a missing Greenfield source decision"
                )
            brief_path = require_within_root(
                root,
                root / source_decision_record[1]["decision"]["source_context"],
                "plan source design brief",
            )
            _facade_fn("validate_plan", validate_plan)(
                artifact,
                decision_path=source_decision_record[0],
                design_brief_path=brief_path,
                repository_root=root,
            )
        else:
            source_review = review_records.get(payload["plan"]["source_review"])
            if source_review is None:
                raise ArchitectureError(
                    f"{artifact} references a missing source review "
                    f"{payload['plan']['source_review']}"
                )
            _facade_fn("validate_plan", validate_plan)(
                artifact,
                review_path=source_review,
                decision_path=(
                    source_decision_record[0]
                    if source_decision_record is not None
                    else None
                ),
                repository_root=root,
            )
    return validated


def copy_template(name: str, destination: Path) -> None:
    source = TEMPLATE_ROOT / name
    if not source.is_file():
        raise ArchitectureError(f"Missing bundled template: {source}")
    shutil.copyfile(source, destination)


def init_project(args: argparse.Namespace) -> Path:
    root = Path(args.repo).resolve()
    if not root.is_dir():
        raise ArchitectureError(f"Repository directory does not exist: {root}")
    target = root / ".architecture"
    if target.exists():
        raise ArchitectureError(f"Refusing to overwrite existing directory: {target}")

    project_name = args.name or root.name
    project_id = args.project_id or slugify(project_name)
    selected_reviews = args.reviews or ["project-architecture"]
    selected_packs = args.rule_packs or ["project-core"]
    bundled_packs = load_rule_packs(selected_packs)
    review_requirements: list[dict[str, Any]] = []
    for workflow in selected_reviews:
        review_kind = REVIEW_WORKFLOW_KIND.get(workflow, "project")
        core_pack = REVIEW_KIND_CORE_PACK[review_kind]
        if core_pack not in selected_packs:
            raise ArchitectureError(f"Review {workflow} requires rule pack {core_pack}")
        workflow_packs = [
            pack_id
            for pack_id in selected_packs
            if bundled_packs[pack_id]["payload"]["review_kind"] == review_kind
        ]
        review_requirements.append(
            {
                "id": workflow,
                "kind": review_kind,
                "rule_packs": workflow_packs,
            }
        )
    used_packs = {
        pack_id
        for requirement in review_requirements
        for pack_id in requirement["rule_packs"]
    }
    unused_packs = sorted(set(selected_packs) - used_packs)
    if unused_packs:
        raise ArchitectureError(
            "Rule Packs have no selected review of their kind: "
            + ", ".join(unused_packs)
        )
    with tempfile.TemporaryDirectory(prefix=".architecture-init-", dir=root) as temp:
        staged = Path(temp) / ".architecture"
        staged.mkdir()
        (staged / "reviews").mkdir()
        (staged / "reviews" / ".gitkeep").touch()
        # Run records are optional, informational trajectory metadata for
        # high-risk work. They are deliberately separate from trusted reviews.
        (staged / "runs").mkdir()
        (staged / "runs" / ".gitkeep").touch()
        (staged / "evidence").mkdir()
        (staged / "rules").mkdir()
        (staged / "rules" / ".gitkeep").touch()
        repository_facts = inspect_repository(root)
        facts_path = staged / "repository-facts.yaml"
        write_yaml(facts_path, repository_facts)

        if getattr(args, "infer_profile", False):
            profile = build_profile(facts_path)
            profile["project"]["id"] = project_id
            profile["project"]["name"] = project_name
            profile["project"]["repository_facts"] = {
                "path": ".architecture/repository-facts.yaml",
                "sha256": file_sha256(facts_path),
            }
            profile["project"]["profile_sources"]["detected"] = [
                ".architecture/repository-facts.yaml"
            ]
        else:
            profile = _load_yaml(TEMPLATE_ROOT / "profile.yaml")
            profile["project"].update(
                {
                    "id": project_id,
                    "name": project_name,
                    "type": args.types or ["service"],
                    "lifecycle": args.lifecycle,
                    "criticality": args.criticality,
                    "owners": args.owners or ["unassigned"],
                    "critical_qualities": args.qualities
                    or ["maintainability", "recoverability"],
                    "required_reviews": selected_reviews,
                    "review_requirements": review_requirements,
                    "rule_packs": selected_packs,
                    "data_classification": args.data_classification,
                    "repository_facts": {
                        "path": ".architecture/repository-facts.yaml",
                        "sha256": file_sha256(facts_path),
                    },
                    "required_knowledge_domains": derive_domains(repository_facts),
                    "profile_sources": {
                        "detected": [".architecture/repository-facts.yaml"],
                        "declared": [],
                        "inferred": [
                            {
                                "inference": (
                                    "Knowledge domains inferred from deterministic "
                                    "repository facts."
                                ),
                                "confidence": 0.8,
                                "basis": [".architecture/repository-facts.yaml"],
                            }
                        ],
                    },
                }
            )
        _validate_data(
            profile,
            "project-profile.schema.json",
            staged / "profile.yaml",
        )
        write_yaml(staged / "profile.yaml", profile)
        copy_template("constraints.md", staged / "constraints.md")
        copy_template("critical-flows.md", staged / "critical-flows.md")
        copy_template("gate-policy.yaml", staged / "gate-policy.yaml")
        copy_template("baseline.yaml", staged / "baseline.yaml")
        copy_template("risk-acceptances.yaml", staged / "risk-acceptances.yaml")
        copy_template(
            "evidence-providers.yaml",
            staged / "evidence-providers.yaml",
        )
        staged.rename(target)
    return target


def prepare_project_audit(args: argparse.Namespace) -> tuple[Path, bool]:
    """Create a facts-derived project control plane or validate the existing one."""
    root = Path(args.repo).resolve()
    if not root.is_dir():
        raise ArchitectureError(f"Repository directory does not exist: {root}")
    target = root / ".architecture"
    if target.exists():
        validate_project(root)
        return target, False

    target = init_project(
        argparse.Namespace(
            repo=str(root),
            name=args.name,
            project_id=args.project_id,
            types=[],
            lifecycle="active",
            criticality="medium",
            owners=[],
            qualities=[],
            reviews=[],
            rule_packs=[],
            data_classification="internal",
            infer_profile=True,
        )
    )
    validate_project(root)
    return target, True


def init_portfolio(args: argparse.Namespace) -> Path:
    root = Path(args.root).resolve()
    if not root.is_dir():
        raise ArchitectureError(f"Portfolio root does not exist: {root}")
    target = root / ".architecture-portfolio"
    if target.exists():
        raise ArchitectureError(f"Refusing to overwrite existing directory: {target}")

    portfolio_name = args.name or f"{root.name} Portfolio"
    portfolio_id = args.portfolio_id or slugify(portfolio_name)
    with tempfile.TemporaryDirectory(
        prefix=".architecture-portfolio-init-",
        dir=root,
    ) as temp:
        staged = Path(temp) / ".architecture-portfolio"
        staged.mkdir()
        (staged / "reviews").mkdir()
        (staged / "reviews" / ".gitkeep").touch()
        (staged / "runs").mkdir()
        (staged / "runs" / ".gitkeep").touch()

        portfolio = _load_yaml(TEMPLATE_ROOT / "portfolio.yaml")
        portfolio["portfolio"].update(
            {
                "id": portfolio_id,
                "name": portfolio_name,
                "owners": args.owners or ["unassigned"],
                "review_horizon_months": args.review_horizon_months,
            }
        )
        _validate_data(
            portfolio,
            "portfolio.schema.json",
            staged / "portfolio.yaml",
        )
        write_yaml(staged / "portfolio.yaml", portfolio)
        copy_template(
            "shared-capabilities.yaml",
            staged / "shared-capabilities.yaml",
        )
        copy_template(
            "technology-catalog.yaml",
            staged / "technology-catalog.yaml",
        )
        copy_template("dependency-map.yaml", staged / "dependency-map.yaml")
        copy_template(
            "portfolio-gate-policy.yaml",
            staged / "gate-policy.yaml",
        )
        copy_template("baseline.yaml", staged / "baseline.yaml")
        copy_template("risk-acceptances.yaml", staged / "risk-acceptances.yaml")
        staged.rename(target)
    return target
