"""Greenfield Design Brief, Architecture Decision, and Remediation Plan validation."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from knowledge_model import (
    KnowledgeError,
    require_fresh_entries,
    validate_knowledge_tree,
)

from hengmu_runtime.foundation import (
    EVOLUTION_ASSESSMENT_HEADINGS,
    KNOWLEDGE_ROOT,
    SCHEMA_ROOT,
    ArchitectureError,
    _facade_fn,
    _validate_file,
    file_sha256,
    require_within_root,
)
from hengmu_runtime.providers import validate_evidence_run
from hengmu_runtime.reviews import validate_review, verify_ssh_artifact_signature
from hengmu_runtime.selector_provenance import validate_knowledge_selection_artifact


def decision_knowledge_snapshot() -> list[dict[str, str]]:
    required = {
        "architecture-style",
        "pattern",
        "technology-profile",
    }
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for catalog_path in sorted(KNOWLEDGE_ROOT.rglob("*.yaml")):
        if catalog_path.name == "manifest.yaml":
            continue
        catalog = _validate_file(
            catalog_path,
            "knowledge-catalog.schema.json",
        )
        kind = catalog["kind"]
        if kind not in required:
            continue
        if kind in seen:
            raise ArchitectureError(
                f"Bundled knowledge has multiple catalogs for {kind}"
            )
        seen.add(kind)
        result.append(
            {
                "kind": kind,
                "catalog_version": catalog["catalog_version"],
                "sha256": file_sha256(catalog_path),
            }
        )
    if seen != required:
        raise ArchitectureError(
            "Bundled decision knowledge is missing: "
            + ", ".join(sorted(required - seen))
        )
    return sorted(result, key=lambda item: item["kind"])


def _brief_constraint_entries(data: dict[str, Any]) -> list[Any]:
    if isinstance(data.get("architecture_constraints"), list):
        return list(data["architecture_constraints"])
    context = data.get("context", {})
    if isinstance(context, dict) and isinstance(context.get("constraints"), list):
        return list(context["constraints"])
    constraints = data.get("constraints", [])
    return constraints if isinstance(constraints, list) else []


def _constraint_id(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if not isinstance(value, dict):
        return None
    for key in ("id", "constraint_id"):
        candidate = value.get(key)
        if isinstance(candidate, str):
            return candidate
    return None


def _constraint_semantics(value: Any) -> str:
    if not isinstance(value, dict):
        return "unknown"
    disposition = value.get("disposition")
    if isinstance(disposition, str):
        if disposition in {"required", "preferred", "prohibited"}:
            return disposition
        return "unknown"
    for key in (
        "semantics",
        "semantic",
        "kind",
        "type",
        "requirement",
        "polarity",
    ):
        raw = value.get(key)
        if not isinstance(raw, str):
            continue
        normalized = raw.lower().replace("_", "-").replace(" ", "-")
        if any(token in normalized for token in ("prohibit", "forbid", "must-not")):
            return "prohibited"
        if any(token in normalized for token in ("require", "must", "mandatory")):
            return "required"
        if normalized in {"optional", "allowed", "preferred"}:
            return "optional"
        if normalized in {"unknown", "unresolved", "undetermined"}:
            return "unknown"
    return "unknown"


def _constraint_outcome(value: Any) -> str:
    if not isinstance(value, dict):
        return "unknown"
    for key in (
        "status",
        "result",
        "disposition",
        "effect",
        "satisfaction",
        "compliance",
    ):
        raw = value.get(key)
        if not isinstance(raw, str):
            continue
        normalized = raw.lower().replace("_", "-").replace(" ", "-")
        if any(token in normalized for token in ("violat", "forbid", "fail", "reject")):
            return "violated"
        if any(
            token in normalized
            for token in ("satisf", "comply", "compliant", "met", "allowed", "pass")
        ):
            return "satisfied"
        if normalized in {"unknown", "unresolved", "undetermined"}:
            return "unknown"
    return "unknown"


def _option_constraint_entries(option: dict[str, Any]) -> list[Any] | None:
    for key in (
        "constraint_coverage",
        "constraint_evaluations",
        "constraint_assessments",
        "constraint_bindings",
        "constraints",
    ):
        value = option.get(key)
        if isinstance(value, list):
            return value
    return None


def _target_list(target: dict[str, Any], *keys: str) -> list[Any]:
    values: list[Any] = []
    for key in keys:
        value = target.get(key)
        if isinstance(value, list):
            values.extend(value)
    return values


def _structured_ids(
    path: Path,
    entries: list[Any],
    label: str,
    *,
    fields: tuple[str, ...] = ("id",),
    allow_strings: bool = False,
) -> set[str]:
    """Collect IDs from one schema-defined collection and reject duplicates."""
    result: set[str] = set()
    for index, entry in enumerate(entries):
        item_id: str | None = (
            entry if allow_strings and isinstance(entry, str) else None
        )
        if isinstance(entry, dict):
            for field in fields:
                candidate = entry.get(field)
                if isinstance(candidate, str):
                    item_id = candidate
                    break
        if item_id is None:
            continue
        if item_id in result:
            raise ArchitectureError(
                f"{path} {label} repeats ID {item_id} at index {index}"
            )
        result.add(item_id)
    return result


def _register_target_ids(
    path: Path,
    registry: dict[str, str],
    entries: list[Any],
    label: str,
    *,
    fields: tuple[str, ...] = ("id",),
    allow_strings: bool = False,
) -> set[str]:
    ids = _structured_ids(
        path,
        entries,
        label,
        fields=fields,
        allow_strings=allow_strings,
    )
    for item_id in ids:
        previous = registry.get(item_id)
        if previous is not None:
            raise ArchitectureError(
                f"{path} target ID {item_id} is used by both {previous} and {label}"
            )
        registry[item_id] = label
    return ids


def _reference_values(entries: list[Any], fields: tuple[str, ...]) -> list[str]:
    values: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        for field in fields:
            value = entry.get(field)
            if isinstance(value, str):
                values.append(value)
            elif isinstance(value, list):
                values.extend(item for item in value if isinstance(item, str))
    return values


def _validate_greenfield_target_architecture(
    path: Path,
    data: dict[str, Any],
    brief: dict[str, Any],
) -> None:
    constraints = _brief_constraint_entries(brief)
    constraint_by_id = {
        item_id: item
        for item in constraints
        if (item_id := _constraint_id(item)) is not None
    }
    options = data["options"]
    option_outcomes: dict[str, dict[str, str]] = {}
    option_assessments: dict[str, dict[str, dict[str, Any]]] = {}
    for option in options:
        entries = _option_constraint_entries(option)
        if entries is None:
            if constraint_by_id:
                raise ArchitectureError(
                    f"{path} option {option['id']} has no exact constraint coverage"
                )
            continue
        ids = [_constraint_id(entry) for entry in entries]
        if any(item_id is None for item_id in ids):
            raise ArchitectureError(
                f"{path} option {option['id']} has a constraint coverage entry "
                "without an ID"
            )
        valid_ids = [item_id for item_id in ids if item_id is not None]
        if len(valid_ids) != len(set(valid_ids)) or set(valid_ids) != set(
            constraint_by_id
        ):
            missing = sorted(set(constraint_by_id) - set(valid_ids))
            unknown = sorted(set(valid_ids) - set(constraint_by_id))
            details = []
            if missing:
                details.append("missing " + ", ".join(missing))
            if unknown:
                details.append("unknown " + ", ".join(unknown))
            if len(valid_ids) != len(set(valid_ids)):
                details.append("duplicate IDs")
            raise ArchitectureError(
                f"{path} option {option['id']} constraint coverage is not exact: "
                + "; ".join(details)
            )
        option_outcomes[option["id"]] = {
            item_id: _constraint_outcome(entry)
            for item_id, entry in zip(ids, entries, strict=True)
            if item_id is not None
        }
        option_assessments[option["id"]] = {
            item_id: entry
            for item_id, entry in zip(ids, entries, strict=True)
            if item_id is not None and isinstance(entry, dict)
        }
        for item_id, entry in option_assessments[option["id"]].items():
            expected_knowledge = constraint_by_id[item_id].get("knowledge_id")
            if entry.get("knowledge_id") != expected_knowledge:
                raise ArchitectureError(
                    f"{path} option {option['id']} constraint {item_id} knowledge "
                    "binding does not match the Design Brief"
                )

    selected_option = data["selected_option"]
    selected_outcomes = option_outcomes.get(selected_option, {})
    hard_eliminations = {
        item["option_id"] for item in data.get("hard_eliminations", [])
    }
    for constraint_id, constraint in constraint_by_id.items():
        outcome = selected_outcomes.get(constraint_id, "unknown")
        semantics = _constraint_semantics(constraint)
        if semantics == "required" and outcome in {"violated", "not-applicable"}:
            raise ArchitectureError(
                f"{path} selected option {selected_option} violates required "
                f"constraint {constraint_id}"
            )
        if semantics == "prohibited" and outcome != "satisfied":
            raise ArchitectureError(
                f"{path} selected option {selected_option} adopts prohibited target "
                f"for constraint {constraint_id} (assessment is {outcome})"
            )
        if (
            data["decision"]["status"] == "accepted"
            and semantics in {"required", "preferred"}
            and outcome == "unknown"
        ):
            raise ArchitectureError(
                f"{path} accepted decision leaves {semantics} constraint "
                f"{constraint_id} unknown"
            )
    for option_id, outcomes in option_outcomes.items():
        if option_id == selected_option:
            continue
        for constraint_id, constraint in constraint_by_id.items():
            if (
                _constraint_semantics(constraint) == "prohibited"
                and outcomes.get(constraint_id, "unknown") != "satisfied"
                and option_id not in hard_eliminations
            ):
                raise ArchitectureError(
                    f"{path} option {option_id} does not satisfy prohibited "
                    f"constraint {constraint_id} and must be hard-eliminated"
                )

    target = data.get("target_architecture")
    if not isinstance(target, dict):
        raise ArchitectureError(f"{path} schema 1.4 requires target_architecture")
    if target.get("option_id") != selected_option:
        raise ArchitectureError(
            f"{path} target_architecture.option_id does not match selected_option"
        )

    id_registry: dict[str, str] = {}
    runtime_entries = _target_list(target, "runtime_units", "runtime_components")
    runtime = target.get("runtime")
    if isinstance(runtime, dict):
        runtime_entries.extend(
            _target_list(runtime, "runtime_units", "units", "components")
        )
    runtime_ids = _register_target_ids(
        path, id_registry, runtime_entries, "runtime_units"
    )
    runtime_id_set = set(runtime_ids)

    deployment_entries = _target_list(target, "deployment_units")
    deployment_ids = _register_target_ids(
        path, id_registry, deployment_entries, "deployment_units"
    )
    external_entries = _target_list(target, "external_systems")
    external_ids = _register_target_ids(
        path, id_registry, external_entries, "external_systems"
    )
    trust_entries = _target_list(target, "trust_boundaries")
    trust_ids = _register_target_ids(
        path,
        id_registry,
        trust_entries,
        "trust_boundaries",
    )
    data_entries = _target_list(target, "data_ownership")
    _register_target_ids(
        path,
        id_registry,
        data_entries,
        "data_ownership",
        fields=("data_id", "id"),
    )
    interface_entries = _target_list(target, "interfaces", "interface_bindings")
    _register_target_ids(path, id_registry, interface_entries, "interfaces")
    flow_entries = _target_list(
        target,
        "critical_flow_bindings",
        "flows",
        "critical_flows",
        "flow_bindings",
    )
    _register_target_ids(
        path,
        id_registry,
        flow_entries,
        "critical_flow_bindings",
        fields=("flow_id", "id"),
    )
    deployment_refs = _reference_values(
        runtime_entries, ("deployment_unit", "deployment_unit_id")
    )
    unknown_deployments = sorted(set(deployment_refs) - deployment_ids)
    if unknown_deployments:
        raise ArchitectureError(
            f"{path} runtime units reference unknown deployment units: "
            + ", ".join(unknown_deployments)
        )
    owner_refs = _reference_values(data_entries, ("owner", "owner_id"))
    unknown_owners = sorted(set(owner_refs) - runtime_id_set)
    if unknown_owners:
        raise ArchitectureError(
            f"{path} target_architecture data owners do not reference runtime units: "
            + ", ".join(unknown_owners)
        )

    endpoint_refs = _reference_values(
        interface_entries, ("from", "to", "from_id", "to_id")
    )
    endpoint_ids = runtime_id_set | external_ids
    unknown_endpoints = sorted(set(endpoint_refs) - endpoint_ids)
    if unknown_endpoints:
        raise ArchitectureError(
            f"{path} target_architecture interface endpoints reference unknown "
            "runtime IDs or external IDs: " + ", ".join(unknown_endpoints)
        )
    trust_refs = _reference_values(
        external_entries, ("trust_boundary", "trust_boundary_id")
    )
    unknown_trust = sorted(set(trust_refs) - trust_ids)
    if unknown_trust:
        raise ArchitectureError(
            f"{path} external systems reference unknown trust boundaries: "
            + ", ".join(unknown_trust)
        )
    boundary_runtime_refs = _reference_values(trust_entries, ("runtime_units",))
    unknown_boundary_units = sorted(set(boundary_runtime_refs) - runtime_id_set)
    if unknown_boundary_units:
        raise ArchitectureError(
            f"{path} trust boundaries reference unknown runtime units: "
            + ", ".join(unknown_boundary_units)
        )
    flow_runtime_refs = _reference_values(flow_entries, ("runtime_units",))
    unknown_flow_units = sorted(set(flow_runtime_refs) - runtime_id_set)
    if unknown_flow_units:
        raise ArchitectureError(
            f"{path} critical-flow bindings reference unknown runtime units: "
            + ", ".join(unknown_flow_units)
        )

    brief_flow_ids = {
        item["id"] for item in brief.get("critical_flows", []) if isinstance(item, dict)
    }
    bound_flow_ids: list[str] = []
    for entry in flow_entries:
        if not isinstance(entry, dict):
            continue
        for key in ("brief_flow_id", "design_brief_flow_id", "flow_id", "id"):
            if isinstance(entry.get(key), str):
                bound_flow_ids.append(entry[key])
                break
    if set(bound_flow_ids) != brief_flow_ids or len(bound_flow_ids) != len(
        set(bound_flow_ids)
    ):
        missing = sorted(brief_flow_ids - set(bound_flow_ids))
        duplicates = sorted(
            {item_id for item_id in bound_flow_ids if bound_flow_ids.count(item_id) > 1}
        )
        details = []
        if missing:
            details.append("missing " + ", ".join(missing))
        if duplicates:
            details.append("duplicate " + ", ".join(duplicates))
        raise ArchitectureError(
            f"{path} target_architecture critical-flow bindings are not exact: "
            + "; ".join(details)
        )

    selected = next(option for option in options if option["id"] == selected_option)
    selected_technology_ids = {
        technology
        for technology in selected.get("technologies", [])
        if isinstance(technology, str)
        and re.fullmatch(r"technology\.[a-z0-9][a-z0-9._-]*", technology)
    }
    target_technologies = {
        technology
        for runtime_unit in runtime_entries
        if isinstance(runtime_unit, dict)
        for technology in runtime_unit.get("technologies", [])
        if isinstance(technology, str)
        and re.fullmatch(r"technology\.[a-z0-9][a-z0-9._-]*", technology)
    }
    outside = sorted(target_technologies - selected_technology_ids)
    if outside:
        raise ArchitectureError(
            f"{path} target_architecture uses technologies absent from "
            "selected option: " + ", ".join(outside)
        )

    selected_assessments = option_assessments.get(selected_option, {})
    target_ids = set(id_registry)
    selected_reference_fields = {
        "architecture-style": set(selected.get("architecture_styles", [])),
        "pattern": set(selected.get("patterns", [])),
        "technology": selected_technology_ids,
    }
    selected_knowledge_ids = set().union(*selected_reference_fields.values())
    runtime_technologies = {
        unit["id"]: set(unit.get("technologies", []))
        for unit in runtime_entries
        if isinstance(unit, dict) and isinstance(unit.get("id"), str)
    }
    for constraint_id, constraint in constraint_by_id.items():
        assessment = selected_assessments.get(constraint_id, {})
        references = set(assessment.get("target_refs", []))
        unknown_references = sorted(references - target_ids)
        if unknown_references:
            raise ArchitectureError(
                f"{path} selected constraint {constraint_id} references unknown "
                "target IDs: " + ", ".join(unknown_references)
            )
        if assessment.get("status") != "satisfied":
            continue
        disposition = _constraint_semantics(constraint)
        kind = constraint.get("kind")
        knowledge_id = constraint.get("knowledge_id")
        if disposition == "prohibited":
            if knowledge_id and (
                knowledge_id in selected_knowledge_ids
                or knowledge_id in target_technologies
            ):
                raise ArchitectureError(
                    f"{path} selected option contains prohibited knowledge "
                    f"{knowledge_id} for constraint {constraint_id}"
                )
            continue
        if knowledge_id and knowledge_id not in selected_knowledge_ids:
            raise ArchitectureError(
                f"{path} selected option marks constraint {constraint_id} "
                f"satisfied but omits {knowledge_id}"
            )
        if kind == "technology" and knowledge_id:
            implementing_units = {
                unit_id
                for unit_id, technologies in runtime_technologies.items()
                if knowledge_id in technologies
            }
            if not implementing_units:
                raise ArchitectureError(
                    f"{path} target architecture marks constraint {constraint_id} "
                    f"satisfied but no runtime unit uses {knowledge_id}"
                )
            if not references or not references.issubset(implementing_units):
                raise ArchitectureError(
                    f"{path} constraint {constraint_id} target_refs must identify "
                    f"runtime units that use {knowledge_id}"
                )
        elif kind not in {"architecture-style", "pattern"} and not references:
            raise ArchitectureError(
                f"{path} satisfied constraint {constraint_id} has no target_refs"
            )


def validate_design_brief(
    path: Path,
    *,
    repository_root: Path | None = None,
    allow_unverifiable_historical: bool = False,
) -> dict[str, Any]:
    data = _validate_file(path, "architecture-design-brief.schema.json")
    scenario_ids = [item["id"] for item in data["quality_scenarios"]]
    if len(scenario_ids) != len(set(scenario_ids)):
        raise ArchitectureError(f"{path} repeats a quality scenario ID")
    flow_ids = [item["id"] for item in data["critical_flows"]]
    if len(flow_ids) != len(set(flow_ids)):
        raise ArchitectureError(f"{path} repeats a critical flow ID")
    question_ids = [item["id"] for item in data["decision_questions"]]
    if len(question_ids) != len(set(question_ids)):
        raise ArchitectureError(f"{path} repeats a decision question ID")
    if data["schema_version"] == "1.1":
        constraints = _brief_constraint_entries(data)
        constraint_ids = [_constraint_id(item) for item in constraints]
        if any(item_id is None for item_id in constraint_ids):
            raise ArchitectureError(f"{path} 1.1 constraint is missing an ID")
        if len(constraint_ids) != len(set(constraint_ids)):
            raise ArchitectureError(f"{path} repeats a constraint ID")
        design_mode = data.get("design_mode")
        if design_mode == "constrained" and not constraints:
            raise ArchitectureError(
                f"{path} constrained design briefs require at least one constraint"
            )
        if design_mode == "open" and constraints:
            raise ArchitectureError(
                f"{path} open design briefs cannot declare architecture constraints"
            )
        if data["brief"]["status"] == "approved" and not allow_unverifiable_historical:
            approval = data["brief"].get("approval")
            if approval is None:
                raise ArchitectureError(f"{path} approved Design Brief has no approval")
            if repository_root is None:
                raise ArchitectureError(
                    f"{path} approved Design Brief requires a repository root to "
                    "verify approval authority and evidence"
                )
            root = repository_root.resolve()
            policy = _validate_file(
                root / ".architecture" / "gate-policy.yaml",
                "gate-policy.schema.json",
            )
            unauthorized = sorted(
                set(approval["approved_by"]) - set(policy["roles"]["decision_makers"])
            )
            if unauthorized:
                raise ArchitectureError(
                    f"{path} Design Brief approval includes unauthorized identities: "
                    + ", ".join(unauthorized)
                )
            signature_identities = [
                signature["identity"] for signature in approval["signatures"]
            ]
            if set(signature_identities) != set(approval["approved_by"]) or len(
                signature_identities
            ) != len(set(signature_identities)):
                raise ArchitectureError(
                    f"{path} Design Brief signatures must exactly match approved_by"
                )
            signature_policy = policy.get("artifact_signatures")
            if signature_policy is None:
                raise ArchitectureError(
                    f"{path} approved Design Brief requires artifact_signatures policy"
                )
            for evidence in approval["evidence"]:
                evidence_path = require_within_root(
                    root,
                    root / evidence["path"],
                    "Design Brief approval evidence",
                )
                if not evidence_path.is_file():
                    raise ArchitectureError(
                        f"{path} Design Brief approval evidence is missing: "
                        f"{evidence_path}"
                    )
                if file_sha256(evidence_path) != evidence["sha256"]:
                    raise ArchitectureError(
                        f"{path} Design Brief approval evidence hash does not match "
                        f"{evidence_path}"
                    )
            for signature in approval["signatures"]:
                verify_ssh_artifact_signature(
                    path,
                    signature,
                    root,
                    signature_policy,
                    "Design Brief",
                )
    return data


def validate_project_file_binding(
    decision_path: Path,
    binding: dict[str, Any],
    repository_root: Path,
    field: str,
) -> Path:
    root = repository_root.resolve()
    binding_path = binding["path"]
    relative_path = Path(binding_path)
    if (
        relative_path.is_absolute()
        or ".." in relative_path.parts
        or "\\" in binding_path
        or relative_path.as_posix() != binding_path
    ):
        raise ArchitectureError(
            f"{decision_path} {field} path must be a normalized project-relative path"
        )
    resolved = require_within_root(
        root,
        root / relative_path,
        field,
    )
    if binding["sha256"] != file_sha256(resolved):
        raise ArchitectureError(
            f"{decision_path} {field} hash does not match {resolved}"
        )
    return resolved


def validate_evolution_assessment_binding(
    decision_path: Path,
    data: dict[str, Any],
    repository_root: Path | None = None,
) -> None:
    assessment_kind = data["decision"].get("assessment_kind", "standard")
    binding = data.get("evolution_assessment")
    if assessment_kind != "technology-evolution":
        if binding is not None:
            raise ArchitectureError(
                f"{decision_path} evolution_assessment requires "
                "decision.assessment_kind technology-evolution"
            )
        return
    if binding is None:
        raise ArchitectureError(
            f"{decision_path} technology-evolution decision requires an "
            "evolution_assessment binding"
        )

    selected_option = data["selected_option"]
    disposition = binding["disposition"]
    if selected_option == "keep-current" and disposition == "adopt":
        raise ArchitectureError(
            f"{decision_path} keep-current cannot use an adopt disposition"
        )
    if selected_option != "keep-current" and disposition != "adopt":
        raise ArchitectureError(
            f"{decision_path} selected upgrade or replacement requires an "
            "adopt disposition"
        )
    if disposition == "adopt":
        stale_claims = [
            item["claim"]
            for item in binding["volatile_claims"]
            if item["freshness"] != "current"
        ]
        if stale_claims:
            raise ArchitectureError(
                f"{decision_path} adoption requires current official evidence for: "
                + ", ".join(stale_claims)
            )
        pilot = binding["pilot"]
        if pilot["status"] != "completed":
            raise ArchitectureError(
                f"{decision_path} adoption requires a completed pilot"
            )
        if not pilot["observed_measures"]:
            raise ArchitectureError(
                f"{decision_path} adoption requires pilot observed measures"
            )

    if repository_root is None:
        return
    root = repository_root.resolve()
    assessment_path = validate_project_file_binding(
        decision_path,
        binding,
        root,
        "decision.evolution_assessment",
    )
    if assessment_path.suffix.lower() != ".md":
        raise ArchitectureError(
            f"{decision_path} evolution assessment must be Markdown"
        )
    try:
        body = assessment_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ArchitectureError(
            f"{assessment_path} evolution assessment must be UTF-8"
        ) from exc
    headings = set(re.findall(r"^##\s+(.+?)\s*$", body, flags=re.MULTILINE))
    missing = sorted(set(EVOLUTION_ASSESSMENT_HEADINGS) - headings)
    if missing:
        raise ArchitectureError(
            f"{assessment_path} evolution assessment is missing sections: "
            + ", ".join(missing)
        )

    evidence_bindings: list[tuple[str, dict[str, Any]]] = []
    evidence_bindings.extend(
        (
            f"evolution_assessment.baseline.measures[{index}].evidence",
            measure["evidence"],
        )
        for index, measure in enumerate(binding["baseline"]["measures"])
    )
    evidence_bindings.extend(
        (f"evolution_assessment.gap.evidence[{index}]", evidence)
        for index, evidence in enumerate(binding["gap"]["evidence"])
    )
    evidence_bindings.extend(
        (f"evolution_assessment.volatile_claims[{index}].capture", claim["capture"])
        for index, claim in enumerate(binding["volatile_claims"])
    )
    evidence_bindings.extend(
        (
            f"evolution_assessment.pilot.observed_measures[{index}].evidence",
            measure["evidence"],
        )
        for index, measure in enumerate(binding["pilot"]["observed_measures"])
    )
    for field, evidence in evidence_bindings:
        validate_project_file_binding(
            decision_path,
            evidence,
            root,
            field,
        )


def validate_decision(
    path: Path,
    *,
    review_path: Path | None = None,
    design_brief_path: Path | None = None,
    require_accepted: bool = False,
    repository_root: Path | None = None,
    allow_unverifiable_historical: bool = False,
    require_current_selection: bool = False,
) -> dict[str, Any]:
    data = _validate_file(path, "architecture-decision.schema.json")
    decision_kind = data["decision"].get("decision_kind", "remediation")
    if data["schema_version"] == "1.4":
        if decision_kind != "greenfield":
            raise ArchitectureError(
                f"{path} Decision 1.4 must declare decision_kind greenfield"
            )
        if data["decision"].get("architecture_intent") != "target-architecture":
            raise ArchitectureError(
                f"{path} Decision 1.4 must declare target-architecture intent"
            )
        if not data["decision"].get("source_context") or not data["decision"].get(
            "source_context_sha256"
        ):
            raise ArchitectureError(
                f"{path} Decision 1.4 requires a Design Brief source_context and hash"
            )
        if data["problem"].get("finding_ids"):
            raise ArchitectureError(
                f"{path} Greenfield Decision 1.4 cannot contain Finding IDs"
            )
    if decision_kind == "greenfield" and review_path is not None:
        raise ArchitectureError(
            f"{path} greenfield decision cannot bind a source review"
        )
    if decision_kind == "remediation" and design_brief_path is not None:
        raise ArchitectureError(
            f"{path} remediation decision cannot bind a design brief"
        )
    option_ids = [option["id"] for option in data["options"]]
    if len(option_ids) != len(set(option_ids)):
        raise ArchitectureError(f"{path} has duplicate decision option IDs")
    if data["selected_option"] not in option_ids:
        raise ArchitectureError(
            f"{path} selected_option {data['selected_option']} does not exist"
        )
    if "keep-current" not in option_ids:
        raise ArchitectureError(f"{path} must include a keep-current option")
    quality_attributes = set(data["problem"]["quality_attributes"])
    knowledge_ids: dict[str, set[str]] = {}
    snapshots_by_id: dict[str, dict[str, Any]] = {}
    if data["schema_version"] == "1.1":
        knowledge_records: dict[str, tuple[Path, dict[str, Any]]] = {}
        for catalog_path in sorted(KNOWLEDGE_ROOT.rglob("*.yaml")):
            if catalog_path.name == "manifest.yaml":
                continue
            catalog = _validate_file(
                catalog_path,
                "knowledge-catalog.schema.json",
            )
            if catalog["kind"] in knowledge_records:
                raise ArchitectureError(
                    f"Bundled knowledge has multiple catalogs for {catalog['kind']}"
                )
            knowledge_records[catalog["kind"]] = (catalog_path, catalog)
            knowledge_ids.setdefault(catalog["kind"], set()).update(
                entry["id"] for entry in catalog["entries"]
            )
        snapshots = {item["kind"]: item for item in data["knowledge_snapshot"]}
        if len(snapshots) != len(data["knowledge_snapshot"]):
            raise ArchitectureError(f"{path} repeats a knowledge snapshot kind")
        required_snapshot_kinds = {
            "architecture-style",
            "pattern",
            "technology-profile",
        }
        if set(snapshots) != required_snapshot_kinds:
            raise ArchitectureError(
                f"{path} knowledge snapshot must contain exactly: "
                + ", ".join(sorted(required_snapshot_kinds))
            )
        for kind, snapshot in snapshots.items():
            catalog_path, catalog = knowledge_records[kind]
            if snapshot["catalog_version"] != catalog["catalog_version"]:
                raise ArchitectureError(
                    f"{path} {kind} catalog version does not match bundled knowledge"
                )
            if snapshot["sha256"] != file_sha256(catalog_path):
                raise ArchitectureError(
                    f"{path} {kind} knowledge snapshot hash is stale"
                )
    else:
        try:
            manifest, markdown_knowledge = _facade_fn(
                "validate_knowledge_tree", validate_knowledge_tree
            )(KNOWLEDGE_ROOT, schema_root=SCHEMA_ROOT, allow_stale=True)
            require_fresh_entries(
                manifest, {item["id"] for item in data["knowledge_snapshot"]}
            )
        except KnowledgeError as exc:
            raise ArchitectureError(str(exc)) from exc
        snapshots_by_id = {item["id"]: item for item in data["knowledge_snapshot"]}
        if len(snapshots_by_id) != len(data["knowledge_snapshot"]):
            raise ArchitectureError(f"{path} repeats a knowledge snapshot ID")
        kind_map = {
            "architecture-style": "architecture-style",
            "pattern": "pattern",
            "technology-profile": "technology-profile",
        }
        for entry_id, snapshot in snapshots_by_id.items():
            entry = markdown_knowledge.get(entry_id)
            if entry is None:
                raise ArchitectureError(
                    f"{path} snapshots unknown knowledge {entry_id}"
                )
            if (
                not allow_unverifiable_historical
                and snapshot["version"] != entry.metadata["version"]
            ):
                raise ArchitectureError(f"{path} knowledge {entry_id} version is stale")
            if not allow_unverifiable_historical and snapshot["sha256"] != entry.sha256:
                raise ArchitectureError(f"{path} knowledge {entry_id} hash is stale")
            entry_kind = entry.metadata["kind"]
            if entry_kind in kind_map:
                knowledge_ids.setdefault(kind_map[entry_kind], set()).add(entry_id)
    reference_fields = {
        "architecture_styles": "architecture-style",
        "patterns": "pattern",
        "technologies": "technology-profile",
    }
    for option in data["options"]:
        if (
            option["id"] == "keep-current"
            and option["complexity_tier"] != "keep-current"
        ):
            raise ArchitectureError(
                f"{path} keep-current option must use keep-current complexity tier"
            )
        if (
            option["id"] != "keep-current"
            and option["complexity_tier"] == "keep-current"
        ):
            raise ArchitectureError(
                f"{path} only keep-current may use keep-current complexity tier"
            )
        effects = [
            effect["attribute"] for effect in option["quality_attribute_effects"]
        ]
        if len(effects) != len(set(effects)):
            raise ArchitectureError(
                f"{path} option {option['id']} repeats a quality attribute effect"
            )
        if set(effects) != quality_attributes:
            raise ArchitectureError(
                f"{path} option {option['id']} must evaluate every problem "
                "quality attribute exactly once"
            )
        for field, kind in reference_fields.items():
            unknown = sorted(set(option[field]) - knowledge_ids.get(kind, set()))
            if unknown:
                raise ArchitectureError(
                    f"{path} option {option['id']} references unknown {field}: "
                    + ", ".join(unknown)
                )
        if option["id"] == data["selected_option"]:
            if option["rejected_reasons"]:
                raise ArchitectureError(
                    f"{path} selected option cannot have rejected_reasons"
                )
        elif not option["rejected_reasons"]:
            raise ArchitectureError(
                f"{path} non-selected option {option['id']} requires rejected_reasons"
            )
    for elimination in data.get("hard_eliminations", []):
        if elimination["option_id"] not in option_ids:
            raise ArchitectureError(
                f"{path} hard elimination references unknown option "
                f"{elimination['option_id']}"
            )
        if elimination["option_id"] == data["selected_option"]:
            raise ArchitectureError(
                f"{path} selected option cannot also be hard-eliminated"
            )
    if require_accepted and data["decision"]["status"] != "accepted":
        raise ArchitectureError(f"{path} must be accepted before remediation planning")
    if data["decision"]["status"] == "accepted" and not data.get("acceptance_evidence"):
        raise ArchitectureError(f"{path} accepted decision has no acceptance evidence")
    validate_evolution_assessment_binding(path, data, repository_root)
    profile: dict[str, Any] | None = None
    root: Path | None = None
    if repository_root is not None:
        root = repository_root.resolve()
        profile_path = root / ".architecture" / "profile.yaml"
        if profile_path.is_file():
            profile = _validate_file(
                profile_path,
                "project-profile.schema.json",
            )
            declared_quality = {
                item["id"] for item in profile["project"].get("quality_attributes", [])
            } | set(profile["project"]["critical_qualities"])
            unknown_quality = sorted(quality_attributes - declared_quality)
            if unknown_quality:
                raise ArchitectureError(
                    f"{path} decision uses quality attributes absent from the "
                    "project Profile: " + ", ".join(unknown_quality)
                )
        if data["schema_version"] in {"1.2", "1.3", "1.4"}:
            if profile is None:
                raise ArchitectureError(
                    f"{path} requires a project Profile for current bindings"
                )
            selection_path = require_within_root(
                root,
                root / data["decision"]["knowledge_selection_path"],
                "decision.knowledge_selection_path",
            )
            facts_binding = profile["project"].get("repository_facts")
            selection_facts_path = (
                require_within_root(
                    root,
                    root / facts_binding["path"],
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
                facts_path=(
                    None if allow_unverifiable_historical else selection_facts_path
                ),
                profile_path=(None if allow_unverifiable_historical else profile_path),
                require_trusted_runtime=not allow_unverifiable_historical,
                require_current_runtime=require_current_selection,
            )
            if data["decision"]["knowledge_selection_sha256"] != file_sha256(
                selection_path
            ):
                raise ArchitectureError(
                    f"{path} knowledge selection hash does not match {selection_path}"
                )
            selection_snapshot = {
                item["id"]: {
                    "version": item["version"],
                    "sha256": item["sha256"],
                }
                for item in selection["selection"]
            }
            decision_snapshot = {
                entry_id: {
                    "version": snapshot["version"],
                    "sha256": snapshot["sha256"],
                }
                for entry_id, snapshot in snapshots_by_id.items()
            }
            if decision_snapshot != selection_snapshot:
                raise ArchitectureError(
                    f"{path} knowledge snapshot does not match selection artifact"
                )
            if (
                not allow_unverifiable_historical
                and profile_path.is_file()
                and selection["inputs"].get("profile_sha256")
                != file_sha256(profile_path)
            ):
                raise ArchitectureError(
                    f"{path} knowledge selection is bound to another profile"
                )
    if decision_kind == "greenfield":
        if design_brief_path is None:
            if root is None:
                raise ArchitectureError(
                    f"{path} greenfield decision requires --design-brief or --project"
                )
            design_brief_path = root / data["decision"]["source_context"]
        design_brief_path = design_brief_path.resolve()
        if root is not None:
            design_brief_path = require_within_root(
                root,
                design_brief_path,
                "decision source design brief",
            )
            expected_context = design_brief_path.relative_to(root).as_posix()
            if data["decision"]["source_context"] != expected_context:
                raise ArchitectureError(
                    f"{path} source_context does not match {design_brief_path}"
                )
        brief = _facade_fn("validate_design_brief", validate_design_brief)(
            design_brief_path,
            repository_root=root,
            allow_unverifiable_historical=allow_unverifiable_historical,
        )
        if data["schema_version"] == "1.4" and brief["schema_version"] != "1.1":
            raise ArchitectureError(
                f"{path} Decision 1.4 requires a schema 1.1 Design Brief"
            )
        if brief["schema_version"] == "1.1" and data["schema_version"] != "1.4":
            raise ArchitectureError(
                f"{path} schema 1.1 Design Brief requires a Decision 1.4 target"
            )
        if brief["brief"]["status"] != "approved":
            raise ArchitectureError(
                f"{path} Greenfield decisions require an approved Design Brief"
            )
        if data["decision"]["source_context_sha256"] != file_sha256(design_brief_path):
            raise ArchitectureError(
                f"{path} source_context_sha256 does not match {design_brief_path}"
            )
        brief_attributes = {item["attribute"] for item in brief["quality_scenarios"]}
        missing_scenarios = sorted(quality_attributes - brief_attributes)
        if missing_scenarios:
            raise ArchitectureError(
                f"{path} quality attributes are absent from the design brief: "
                + ", ".join(missing_scenarios)
            )
        if (
            data["schema_version"] == "1.4"
            and data["decision"].get("architecture_intent") == "target-architecture"
        ) or (
            data["schema_version"] == "1.3"
            and isinstance(data.get("target_architecture"), dict)
        ):
            _validate_greenfield_target_architecture(path, data, brief)
    if review_path is not None:
        review_path = review_path.resolve()
        review = (
            _facade_fn("validate_review", validate_review)(
                review_path,
                rule_pack_ids=profile["project"]["rule_packs"],
                strict_trust=True,
                repository_root=root,
                allow_unverifiable_historical=allow_unverifiable_historical,
            )
            if profile is not None and root is not None
            else _facade_fn("validate_review", validate_review)(review_path)
        )
        if (
            review["schema_version"] not in {"1.1", "1.2"}
            or review["review"]["verification_state"] != "verified"
        ):
            raise ArchitectureError(
                f"{path} requires a trusted 1.1 or 1.2 source review"
            )
        if (
            data["schema_version"] in {"1.2", "1.3", "1.4"}
            and review["schema_version"] != "1.2"
        ):
            raise ArchitectureError(
                f"{path} schema {data['schema_version']} requires a trusted "
                "1.2 source review"
            )
        if data["decision"]["source_review"] != review["review"]["id"]:
            raise ArchitectureError(
                f"{path} source_review does not match {review_path}"
            )
        if data["decision"]["source_review_sha256"] != file_sha256(review_path):
            raise ArchitectureError(
                f"{path} source_review_sha256 does not match {review_path}"
            )
        confirmed = {
            finding["id"]
            for finding in review["findings"]
            if finding["verification"]["status"] == "confirmed"
            and finding["status"] != "resolved"
        }
        unknown = sorted(set(data["problem"]["finding_ids"]) - confirmed)
        if unknown:
            raise ArchitectureError(
                f"{path} decision references non-confirmed findings: "
                + ", ".join(unknown)
            )
    return data


def _validate_greenfield_plan_bindings(
    path: Path,
    data: dict[str, Any],
    decision: dict[str, Any],
    brief: dict[str, Any],
) -> None:
    target = decision.get("target_architecture")
    if not isinstance(target, dict):
        raise ArchitectureError(f"{path} Greenfield plan has no target architecture")
    runtime_entries = _target_list(target, "runtime_units", "runtime_components")
    runtime = target.get("runtime")
    if isinstance(runtime, dict):
        runtime_entries.extend(
            _target_list(
                runtime,
                "runtime_units",
                "units",
                "components",
            )
        )
    runtime_ids = _structured_ids(path, runtime_entries, "runtime_units")
    deployment_ids = _structured_ids(
        path, _target_list(target, "deployment_units"), "deployment_units"
    )
    data_ids = _structured_ids(
        path,
        _target_list(target, "data_ownership"),
        "data_ownership",
    )
    interface_ids = _structured_ids(
        path,
        _target_list(target, "interfaces", "interface_bindings"),
        "interfaces",
    )
    trust_ids = _structured_ids(
        path,
        _target_list(target, "trust_boundaries"),
        "trust_boundaries",
    )
    flow_entries = _target_list(
        target,
        "critical_flow_bindings",
        "flows",
        "critical_flows",
        "flow_bindings",
    )
    flow_ids = _structured_ids(
        path,
        flow_entries,
        "critical_flow_bindings",
        fields=("flow_id", "id"),
    )
    constraint_ids = {
        item_id
        for item in _brief_constraint_entries(brief)
        if (item_id := _constraint_id(item)) is not None
    }
    target_technology_ids = {
        technology
        for runtime_unit in runtime_entries
        if isinstance(runtime_unit, dict)
        for technology in runtime_unit.get("technologies", [])
        if isinstance(technology, str)
        and re.fullmatch(r"technology\.[a-z0-9][a-z0-9._-]*", technology)
    }
    binding_fields: dict[str, set[str]] = {
        "runtime_units": runtime_ids,
        "critical_flows": flow_ids,
        "constraints": constraint_ids,
        "deployment_units": deployment_ids,
        "data_owners": data_ids,
        "interfaces": interface_ids,
        "trust_boundaries": trust_ids,
        "technologies": target_technology_ids,
    }

    observed_bindings: dict[str, set[str]] = {field: set() for field in binding_fields}

    def check_bindings(bindings: Any, field: str) -> None:
        if not isinstance(bindings, dict):
            return
        for binding_field, allowed in binding_fields.items():
            value = bindings.get(binding_field)
            if value is None:
                continue
            values = [value] if isinstance(value, str) else value
            if not isinstance(values, list):
                continue
            observed = {item for item in values if isinstance(item, str)}
            observed_bindings[binding_field].update(observed)
            unknown = sorted(observed - allowed)
            if unknown:
                raise ArchitectureError(
                    f"{path} {field}.{binding_field} references unknown target IDs: "
                    + ", ".join(unknown)
                )

    bindings_found = False
    for index, item in enumerate(data["items"]):
        bindings = item.get("target_bindings")
        if bindings is None:
            continue
        bindings_found = True
        check_bindings(bindings, f"items[{index}].target_bindings")
    if not bindings_found:
        raise ArchitectureError(f"{path} Greenfield plan has no target_bindings")
    for binding_field, expected in binding_fields.items():
        missing = sorted(expected - observed_bindings[binding_field])
        if missing:
            raise ArchitectureError(
                f"{path} Greenfield plan does not cover target {binding_field}: "
                + ", ".join(missing)
            )


def validate_plan(
    path: Path,
    *,
    review_path: Path | None = None,
    decision_path: Path | None = None,
    design_brief_path: Path | None = None,
    repository_root: Path | None = None,
    allow_unverifiable_historical: bool = False,
    require_current_selection: bool = False,
) -> dict[str, Any]:
    data = _validate_file(path, "remediation-plan.schema.json")
    plan_kind = data["plan"].get("plan_kind", "remediation")
    greenfield_plan = (
        data["schema_version"] == "1.3" and plan_kind == "greenfield-implementation"
    )
    legacy_plan = not greenfield_plan and data["schema_version"] in {
        "1.1",
        "1.2",
        "1.3",
    }
    item_ids: set[str] = set()
    planned_findings: set[str] = set()
    for item in data["items"]:
        item_id = item["id"]
        if item_id in item_ids:
            raise ArchitectureError(f"{path} has duplicate plan item ID {item_id}")
        item_ids.add(item_id)
        finding_ids = item.get("finding_ids", [])
        duplicates = sorted(set(finding_ids) & planned_findings)
        if duplicates:
            raise ArchitectureError(
                f"{path} plans finding IDs more than once: " + ", ".join(duplicates)
            )
        planned_findings.update(finding_ids)
        if legacy_plan:
            required_item_fields = (
                "migration_type",
                "data_compatibility",
                "deployment_strategy",
                "observability_changes",
                "stop_conditions",
                "acceptance_evidence_types",
                "completion_evidence",
            )
            missing = [field for field in required_item_fields if field not in item]
            if missing:
                raise ArchitectureError(
                    f"{path} item {item_id} is missing: " + ", ".join(missing)
                )
        if data["plan"].get("status") == "complete" and data["schema_version"] != "1.0":
            completion_evidence = item.get("completion_evidence", [])
            if not completion_evidence:
                raise ArchitectureError(
                    f"{path} complete item {item_id} has no completion evidence"
                )
            observed_types = {entry["type"] for entry in completion_evidence}
            missing_types = sorted(
                set(item.get("acceptance_evidence_types", [])) - observed_types
            )
            if missing_types:
                raise ArchitectureError(
                    f"{path} complete item {item_id} is missing acceptance "
                    "evidence types: " + ", ".join(missing_types)
                )
            if repository_root is None:
                raise ArchitectureError(
                    f"{path} complete plan requires a repository root to "
                    "resolve completion evidence"
                )
            root = repository_root.resolve()
            for entry in completion_evidence:
                completion_path = require_within_root(
                    root,
                    root / entry["location"],
                    f"{path}:{item_id}.completion_evidence",
                )
                if not completion_path.is_file():
                    raise ArchitectureError(
                        f"{path} completion evidence is missing: {completion_path}"
                    )
                if file_sha256(completion_path) != entry["sha256"]:
                    raise ArchitectureError(
                        f"{path} completion evidence hash does not match "
                        f"{completion_path}"
                    )
                provider_fields = {
                    field for field in ("provider_id", "run_id") if entry.get(field)
                }
                if provider_fields and provider_fields != {"provider_id", "run_id"}:
                    raise ArchitectureError(
                        f"{path} completion evidence must bind provider_id and "
                        "run_id together"
                    )
                if provider_fields:
                    run_path = (
                        root / ".architecture" / "evidence" / f"{entry['run_id']}.yaml"
                    )
                    evidence_run = validate_evidence_run(
                        run_path,
                        root,
                        require_passed=True,
                    )
                    if evidence_run["run"]["provider_id"] != entry["provider_id"]:
                        raise ArchitectureError(
                            f"{path} completion evidence provider does not match "
                            f"run {entry['run_id']}"
                        )
                    bound_outputs = {
                        (record["path"], record["sha256"])
                        for field in ("stdout", "stderr", "structured_output")
                        if (record := evidence_run["result"].get(field)) is not None
                    }
                    if (entry["location"], entry["sha256"]) not in bound_outputs:
                        raise ArchitectureError(
                            f"{path} completion evidence does not bind an output "
                            f"of provider run {entry['run_id']}"
                        )
        if data["schema_version"] in {"1.2", "1.3"} and not greenfield_plan:
            bindings = {binding["id"]: binding for binding in item["finding_bindings"]}
            if len(bindings) != len(item["finding_bindings"]):
                raise ArchitectureError(
                    f"{path} item {item_id} repeats a finding binding"
                )
            if set(bindings) != set(item["finding_ids"]):
                raise ArchitectureError(
                    f"{path} item {item_id} finding_bindings must exactly "
                    "match finding_ids"
                )

    review: dict[str, Any] | None = None
    if review_path is not None:
        review_path = review_path.resolve()
        review = _facade_fn("validate_review", validate_review)(review_path)
        if review["review"]["verification_state"] != "verified":
            raise ArchitectureError(f"{path} requires a verified source review")
        if data["schema_version"] in {
            "1.1",
            "1.2",
        } and review["schema_version"] not in {"1.1", "1.2"}:
            raise ArchitectureError(
                f"{path} requires a trusted 1.1 or 1.2 source review"
            )
        if data["plan"].get("source_review") != review["review"]["id"]:
            raise ArchitectureError(
                f"{path} source_review does not match {review_path}"
            )
        if data["schema_version"] in {"1.1", "1.2"} and data["plan"].get(
            "source_review_sha256"
        ) != file_sha256(review_path):
            raise ArchitectureError(
                f"{path} source_review_sha256 does not match {review_path}"
            )
        confirmed_open = {
            finding["id"]
            for finding in review["findings"]
            if finding["verification"]["status"] == "confirmed"
            and finding["status"] not in {"resolved", "rejected"}
        }
        unknown = sorted(planned_findings - confirmed_open)
        if unknown:
            raise ArchitectureError(
                f"{path} plans non-confirmed or resolved findings: "
                + ", ".join(unknown)
            )
        if data["schema_version"] in {"1.2", "1.3"}:
            if review["schema_version"] != "1.2":
                raise ArchitectureError(
                    f"{path} schema 1.2 requires a trusted 1.2 source review"
                )
            review_findings = {finding["id"]: finding for finding in review["findings"]}
            for item in data["items"]:
                for binding in item["finding_bindings"]:
                    finding = review_findings[binding["id"]]
                    if binding["fingerprint"] != finding["fingerprint"]:
                        raise ArchitectureError(
                            f"{path} item {item['id']} has a stale fingerprint "
                            f"for {binding['id']}"
                        )

    if legacy_plan:
        if review_path is None:
            raise ArchitectureError(
                f"{path} schema {data['schema_version']} requires --review "
                "for source validation"
            )
        if decision_path is None:
            raise ArchitectureError(
                f"{path} schema {data['schema_version']} requires --decision "
                "for source validation"
            )
        decision_path = decision_path.resolve()
        decision = _facade_fn("validate_decision", validate_decision)(
            decision_path,
            review_path=review_path,
            require_accepted=True,
            repository_root=repository_root,
            allow_unverifiable_historical=allow_unverifiable_historical,
            require_current_selection=require_current_selection,
        )
        if data["plan"].get("source_decision") != decision["decision"]["id"]:
            raise ArchitectureError(
                f"{path} source_decision does not match {decision_path}"
            )
        if data["plan"].get("source_decision_sha256") != file_sha256(decision_path):
            raise ArchitectureError(
                f"{path} source_decision_sha256 does not match {decision_path}"
            )
        decision_findings = set(decision["problem"]["finding_ids"])
        if not planned_findings.issubset(decision_findings):
            raise ArchitectureError(
                f"{path} plans findings absent from the accepted decision"
            )
        if data["schema_version"] in {"1.2", "1.3"}:
            if decision["schema_version"] != "1.2":
                raise ArchitectureError(
                    f"{path} schema 1.2 requires an accepted 1.2 decision"
                )
            decision_knowledge = {item["id"] for item in decision["knowledge_snapshot"]}
            for item in data["items"]:
                unknown_knowledge = sorted(
                    set(item["knowledge_ids"]) - decision_knowledge
                )
                if unknown_knowledge:
                    raise ArchitectureError(
                        f"{path} item {item['id']} references knowledge absent "
                        "from the accepted decision: " + ", ".join(unknown_knowledge)
                    )
    if greenfield_plan:
        if review_path is not None:
            raise ArchitectureError(
                f"{path} Greenfield implementation plans cannot bind a source Review"
            )
        if design_brief_path is None or decision_path is None:
            raise ArchitectureError(
                f"{path} schema 1.3 requires --design-brief and --decision"
            )
        design_brief_path = design_brief_path.resolve()
        brief = _facade_fn("validate_design_brief", validate_design_brief)(
            design_brief_path,
            repository_root=repository_root,
            allow_unverifiable_historical=allow_unverifiable_historical,
        )
        if brief["brief"]["status"] != "approved":
            raise ArchitectureError(
                f"{path} Greenfield implementation requires an approved Design Brief"
            )
        decision_path = decision_path.resolve()
        decision = _facade_fn("validate_decision", validate_decision)(
            decision_path,
            design_brief_path=design_brief_path,
            require_accepted=True,
            repository_root=repository_root,
            allow_unverifiable_historical=allow_unverifiable_historical,
            require_current_selection=require_current_selection,
        )
        if decision["decision"].get("decision_kind", "remediation") != "greenfield":
            raise ArchitectureError(
                f"{path} schema 1.3 requires an accepted Greenfield Decision"
            )
        if not isinstance(decision.get("target_architecture"), dict):
            raise ArchitectureError(
                f"{path} schema 1.3 Greenfield plans require a Decision "
                "target_architecture"
            )
        if data["plan"].get("source_decision") != decision["decision"]["id"]:
            raise ArchitectureError(
                f"{path} source_decision does not match {decision_path}"
            )
        if data["plan"].get("source_decision_sha256") != file_sha256(decision_path):
            raise ArchitectureError(
                f"{path} source_decision_sha256 does not match {decision_path}"
            )
        brief_path_value = next(
            (
                data["plan"].get(field)
                for field in ("source_design_brief", "source_context", "design_brief")
                if data["plan"].get(field) is not None
            ),
        )
        brief_hash_value = next(
            (
                data["plan"].get(field)
                for field in (
                    "source_design_brief_sha256",
                    "source_context_sha256",
                    "design_brief_sha256",
                )
                if data["plan"].get(field) is not None
            ),
        )
        if repository_root is not None:
            root = repository_root.resolve()
            expected_brief_path = require_within_root(
                root,
                design_brief_path,
                "plan source design brief",
            )
            expected_brief_value = expected_brief_path.relative_to(root).as_posix()
            if brief_path_value != expected_brief_value:
                raise ArchitectureError(
                    f"{path} source Design Brief path does not match "
                    f"{design_brief_path}"
                )
        elif brief_path_value not in {None, str(design_brief_path)}:
            raise ArchitectureError(
                f"{path} source Design Brief path does not match {design_brief_path}"
            )
        if brief_hash_value != file_sha256(design_brief_path):
            raise ArchitectureError(
                f"{path} source Design Brief hash does not match {design_brief_path}"
            )
        if any(item.get("finding_ids") for item in data["items"]):
            raise ArchitectureError(
                f"{path} Greenfield implementation plans cannot contain Finding IDs"
            )
        if any(item.get("finding_bindings") for item in data["items"]):
            raise ArchitectureError(
                f"{path} Greenfield implementation plans cannot contain "
                "Finding bindings"
            )
        _validate_greenfield_plan_bindings(path, data, decision, brief)
    return data
