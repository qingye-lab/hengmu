"""Daily developer-ergonomics workflows built on the deterministic trust kernel."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections import defaultdict
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from hengmu_runtime.control_plane import (
    validate_baseline,
    validate_risk_acceptances,
)
from hengmu_runtime.foundation import (
    SEVERITY_ORDER,
    TEMPLATE_ROOT,
    ArchitectureError,
    _load_yaml,
    _validate_data,
    _validate_file,
    active_until,
    current_git_commit,
    effective_finding_severity,
    git_changed_paths,
    git_is_ancestor,
    git_is_clean,
    parse_date,
    parse_timestamp,
    require_within_root,
    resolve_from_root,
    resolve_path,
    slugify,
    stable_finding_key,
    write_yaml,
)
from hengmu_runtime.providers import evidence_provider_status
from hengmu_runtime.reviews import find_latest_review, validate_review
from hengmu_runtime.selector_provenance import verify_selector_source_inputs


def _expand_user_path(path: Path, field: str) -> Path:
    try:
        return path.expanduser()
    except (OSError, RuntimeError) as exc:
        raise ArchitectureError(f"Cannot resolve {field} {path}: {exc}") from exc


def doctor_project(project_root: Path) -> dict[str, Any]:
    """Perform a strictly read-only health check of a repository's governance setup."""
    raw = _expand_user_path(project_root, "project directory")
    if not raw.exists() or not raw.is_dir():
        raise ArchitectureError(
            f"Project directory does not exist or is not a directory: {project_root}"
        )
    root = raw.resolve()
    arch_dir = root / ".architecture"
    arch_exists = arch_dir.is_dir()
    issues: list[str] = []
    product_mode: str | None = None
    max_age_days = 90
    providers_summary = {"configured": 0, "enabled": 0, "ready": 0}
    latest_review_info: dict[str, Any] | None = None
    latest_age_days: int | None = None
    drifted_inputs: list[str] = []

    if not arch_exists:
        issues.append(
            "Missing .architecture/ control plane; use Advisory mode for read-only "
            "assessment or run prepare-project-audit for Governed persistence."
        )
    else:
        policy_path = arch_dir / "gate-policy.yaml"
        if policy_path.is_file():
            try:
                policy = _validate_file(policy_path, "gate-policy.schema.json")
                product_mode = str(policy.get("product_mode", "governed"))
                block_cfg = policy.get("block", {})
                if isinstance(block_cfg, dict) and isinstance(
                    block_cfg.get("max_review_age_days"), int
                ):
                    max_age_days = int(block_cfg["max_review_age_days"])
            except ArchitectureError as exc:
                issues.append(f"Invalid gate-policy.yaml: {exc}")
        else:
            issues.append("Missing .architecture/gate-policy.yaml.")

        providers_cfg = arch_dir / "evidence-providers.yaml"
        if providers_cfg.is_file():
            try:
                statuses = evidence_provider_status(root)
                providers_summary = {
                    "configured": sum(
                        1 for item in statuses if item.get("configured") is True
                    ),
                    "enabled": sum(
                        1 for item in statuses if item.get("enabled") is True
                    ),
                    "ready": sum(1 for item in statuses if item["ready"]),
                }
                unready_enabled = sorted(
                    str(item["id"])
                    for item in statuses
                    if item["enabled"] and not item["ready"]
                )
                if unready_enabled:
                    issues.append(
                        "Enabled evidence provider(s) are not ready: "
                        + ", ".join(unready_enabled)
                    )
            except ArchitectureError as exc:
                issues.append(f"Invalid evidence-providers.yaml: {exc}")

        reviews_dir = arch_dir / "reviews"
        if reviews_dir.is_dir():
            try:
                latest_path = find_latest_review(reviews_dir)
                latest_review = _load_yaml(latest_path)
                performed_at = parse_timestamp(
                    str(latest_review["review"]["performed_at"]),
                    f"{latest_path}:review.performed_at",
                )
                age_days = max(0, (datetime.now(UTC) - performed_at).days)
                latest_age_days = age_days
                latest_review_info = {
                    "path": latest_path.relative_to(root).as_posix(),
                    "id": str(latest_review["review"]["id"]),
                    "commit": str(latest_review["review"].get("commit", "unknown")),
                    "age_days": age_days,
                }
                if age_days > max_age_days:
                    issues.append(
                        f"Latest verified review is {age_days} day(s) old "
                        f"(policy max_review_age_days={max_age_days})."
                    )
            except ArchitectureError:
                issues.append(
                    "No valid verified review found in .architecture/reviews."
                )
        else:
            issues.append("Missing .architecture/reviews directory.")

    selector_source_path = root / "resources" / "selector-source.json"
    if selector_source_path.is_file():
        try:
            selector_source = _validate_file(
                selector_source_path, "selector-source.schema.json"
            )
            drifted_inputs = sorted(
                verify_selector_source_inputs(root, selector_source)
            )
            if drifted_inputs:
                issues.append(
                    "Selector source anchor drifted from current inputs: "
                    + ", ".join(drifted_inputs)
                )
        except ArchitectureError as exc:
            issues.append(f"Invalid resources/selector-source.json: {exc}")

    return {
        "project": str(root),
        "architecture_dir_exists": arch_exists,
        "product_mode": product_mode,
        "providers": providers_summary,
        "latest_verified_review": latest_review_info,
        "latest_verified_review_age_days": latest_age_days,
        "selector_anchor_drifted_inputs": drifted_inputs,
        "issues": issues,
        "healthy": len(issues) == 0,
    }


def init_design_brief(
    project_root: Path,
    *,
    brief_id: str,
    objective: str,
    design_mode: str = "open",
    authors: list[str] | None = None,
    output_path: Path | None = None,
    force: bool = False,
) -> Path:
    """Scaffold a valid draft Greenfield Design Brief 1.1 without faking approval."""
    if design_mode not in {"open", "constrained"}:
        raise ArchitectureError(
            f"Design mode must be 'open' or 'constrained', got {design_mode!r}"
        )
    if not brief_id.strip():
        raise ArchitectureError("Design Brief ID must not be empty")
    if not objective.strip():
        raise ArchitectureError("Design Brief objective must not be empty")
    raw_root = project_root.expanduser()
    if not raw_root.exists() or not raw_root.is_dir():
        raise ArchitectureError(
            f"Project directory does not exist or is not a directory: {project_root}"
        )
    root = raw_root.resolve()
    # A lone brief in a new .architecture/ would block prepare-project-audit.
    arch = root / ".architecture"
    default_dir = arch if arch.is_dir() else root
    target = (
        default_dir / "architecture-design-brief.yaml"
        if output_path is None
        else (output_path if output_path.is_absolute() else root / output_path)
    )
    resolved_target = require_within_root(root, target, "design brief output")
    if arch in resolved_target.parents and not arch.is_dir():
        raise ArchitectureError(
            "Run prepare-project-audit before writing in .architecture/"
        )
    if resolved_target.exists():
        if not force:
            raise ArchitectureError(
                f"Refusing to overwrite existing Design Brief without --force: "
                f"{resolved_target}"
            )
        existing = _validate_file(
            resolved_target, "architecture-design-brief.schema.json"
        )
        if existing["brief"]["status"] != "draft":
            raise ArchitectureError("Only a draft Design Brief can be overwritten")

    template = _load_yaml(TEMPLATE_ROOT / "architecture-design-brief.yaml")
    template["schema_version"] = "1.1"
    template["design_mode"] = design_mode
    template["brief"]["id"] = brief_id.strip()
    template["brief"]["created_at"] = datetime.now(UTC).isoformat()
    template["brief"]["status"] = "draft"
    template["brief"].pop("approval", None)
    template["brief"].pop("supersedes", None)
    cleaned_authors = [item.strip() for item in (authors or []) if item.strip()]
    if cleaned_authors:
        template["brief"]["authors"] = cleaned_authors
    template["context"]["objective"] = objective.strip()
    if design_mode == "open":
        template["architecture_constraints"] = []

    _validate_data(template, "architecture-design-brief.schema.json", resolved_target)
    resolved_target.parent.mkdir(parents=True, exist_ok=True)
    write_yaml(resolved_target, template)
    return resolved_target


def render_review_report(
    review_path: Path,
    *,
    output_path: Path | None = None,
    force: bool = False,
) -> str:
    """Render a concise human-first Markdown report with folded machine provenance."""
    resolved = review_path.expanduser().resolve()
    review = validate_review(resolved)
    meta = review["review"]
    summary = review["summary"]
    findings = list(review.get("findings", []))
    confirmed_risks = [
        item
        for item in findings
        if item.get("kind") == "risk"
        and item.get("verification", {}).get("status") == "confirmed"
    ]
    confirmed_strengths = [
        item
        for item in findings
        if item.get("kind") == "strength"
        and item.get("verification", {}).get("status") == "confirmed"
    ]

    lines: list[str] = [
        f"# Architecture Review Report: {meta['subject']['name']}",
        "",
        (
            f"- **Review ID**: `{meta['id']}` "
            f"(`{meta['kind']}` / `{meta['verification_state']}`)"
        ),
        (
            f"- **Commit**: `{meta.get('commit', 'unknown')}` | "
            f"**Performed**: `{meta['performed_at']}`"
        ),
        (
            f"- **Findings**: raw `{summary['raw_findings']}`, "
            f"confirmed `{summary['confirmed']}`, "
            f"rejected `{summary['rejected']}`, "
            f"needs-evidence `{summary['needs_evidence']}`"
        ),
        "",
        "## Executive Summary",
        "",
        str(summary["architecture"]).strip(),
        "",
        "## Confirmed Risks",
        "",
    ]
    if not confirmed_risks:
        lines.append("No confirmed unresolved architecture risks.")
        lines.append("")
    else:
        for item in confirmed_risks:
            severity_label = effective_finding_severity(item).upper()
            lines.append(
                f"- **[{severity_label}] `{item['id']}` ({item['rule_id']})**: "
                f"{item['title']}"
            )
            impact = item.get("impact")
            if isinstance(impact, dict):
                failure_mode = str(impact.get("failure_mode", "")).strip()
                blast_radius = str(impact.get("blast_radius", "")).strip()
                impact_text = (
                    f"{failure_mode} (blast radius: {blast_radius})"
                    if blast_radius
                    else failure_mode
                )
            else:
                impact_text = str(impact or "").strip()
            if impact_text:
                lines.append(f"  - Impact: {impact_text}")
            verification = item.get("verification", {})
            ver_level = str(verification.get("level", item.get("evidence_level", "")))
            ver_by = str(verification.get("verified_by", "unknown"))
            lines.append(f"  - Verification: `{ver_level}` by `{ver_by}`")
        lines.append("")

    if confirmed_strengths:
        lines.append("## Confirmed Strengths")
        lines.append("")
        for item in confirmed_strengths:
            lines.append(f"- **`{item['id']}` ({item['rule_id']})**: {item['title']}")
        lines.append("")

    coverage = list(review.get("coverage", []))
    assessed = sum(1 for row in coverage if row.get("status") == "assessed")
    na_count = sum(1 for row in coverage if row.get("status") == "not_applicable")
    unassessed = sum(1 for row in coverage if row.get("status") == "not_assessed")
    lines.extend(
        [
            "<details>",
            (
                f"<summary>Machine coverage & provenance "
                f"({len(coverage)} rules: {assessed} assessed, {na_count} N/A, "
                f"{unassessed} not assessed)</summary>"
            ),
            "",
            "| Rule ID | Status | Findings | Evidence count |",
            "| --- | --- | --- | ---: |",
        ]
    )
    for row in coverage:
        fids = ", ".join(row.get("finding_ids", [])) or "-"
        ev_count = len(row.get("evidence", []))
        lines.append(
            f"| `{row['rule_id']}` | `{row['status']}` | {fids} | {ev_count} |"
        )
    lines.extend(
        [
            "",
            f"- Source review file: `{resolved.name}`",
            f"- Profile SHA-256: `{meta.get('profile_sha256', 'n/a')}`",
            "</details>",
            "",
        ]
    )
    markdown = "\n".join(lines)

    if output_path is not None:
        out = output_path.expanduser().resolve()
        if out.exists() and (
            not force
            or out.samefile(resolved)
            or out.suffix.lower() not in {".md", ".markdown"}
        ):
            raise ArchitectureError(
                f"Refusing to overwrite {out}: --force only replaces Markdown reports"
            )
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(markdown, encoding="utf-8")
    return markdown


def summarize_knowledge_selection(selection_path: Path) -> dict[str, Any]:
    """Produce a lossless, deduplicated summary of a Knowledge Selection artifact."""
    resolved = selection_path.expanduser().resolve()
    raw_bytes = resolved.read_bytes()
    selection = _validate_file(resolved, "knowledge-selection.schema.json")
    grouped: dict[str, list[str]] = defaultdict(list)
    for item in selection.get("excluded", []):
        grouped[str(item["reason"])].append(str(item["id"]))
    compact_exclusions = [
        {
            "reason": reason,
            "count": len(ids),
            "ids": sorted(ids),
        }
        for reason, ids in sorted(
            grouped.items(), key=lambda pair: (-len(pair[1]), pair[0])
        )
    ]
    compact_payload: dict[str, Any] = {
        "schema_version": selection["schema_version"],
        "skill": selection["inputs"]["skill"],
        "selected_count": len(selection["selection"]),
        "excluded_count": len(selection["excluded"]),
        "selected_ids": [str(item["id"]) for item in selection["selection"]],
        "exclusion_groups": compact_exclusions,
    }
    compact_bytes = len(
        json.dumps(compact_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    )
    compact_payload["storage_metrics"] = {
        "original_bytes": len(raw_bytes),
        "compact_json_bytes": compact_bytes,
        "reduction_ratio": round(
            1.0 - (compact_bytes / len(raw_bytes)) if raw_bytes else 0.0,
            4,
        ),
    }
    return compact_payload


_PROTECTED_GOVERNANCE_FILES = frozenset(
    {
        "profile.yaml",
        "gate-policy.yaml",
        "baseline.yaml",
        "risk-acceptances.yaml",
        "evidence-providers.yaml",
        "repository-facts.yaml",
        "knowledge-context.yaml",
        "knowledge-selection.yaml",
        "decision-knowledge-context.yaml",
        "decision-knowledge-selection.yaml",
        "constraints.md",
        "critical-flows.md",
    }
)
_PROTECTED_GOVERNANCE_DIRS = frozenset({"reviews", "evidence", "runs", "rules"})


def _parse_constraints_markdown(text: str, source: str) -> list[dict[str, str]]:
    """Extract every constraint item from a Markdown constraints document.

    Preserves multi-line bullets and section paragraphs without silently
    dropping or truncating any constraint.
    """
    constraints: list[dict[str, str]] = []
    section = "General"
    in_named_section = False
    bullet_parts: list[str] = []
    paragraph_parts: list[str] = []

    def flush_bullet() -> None:
        if bullet_parts:
            merged = " ".join(part.strip() for part in bullet_parts if part.strip())
            if merged:
                constraints.append(
                    {"source": source, "section": section, "text": merged}
                )
            bullet_parts.clear()

    def flush_paragraph() -> None:
        if paragraph_parts:
            merged = " ".join(part.strip() for part in paragraph_parts if part.strip())
            if merged:
                constraints.append(
                    {"source": source, "section": section, "text": merged}
                )
            paragraph_parts.clear()

    bullet_re = re.compile(r"^\s*(?:[-*]|\d+\.)\s+(.*)$")
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            flush_bullet()
            flush_paragraph()
            continue
        if stripped.startswith("# "):
            flush_bullet()
            flush_paragraph()
            continue
        heading_match = re.match(r"^#{2,6}\s+(.+?)\s*$", stripped)
        if heading_match:
            flush_bullet()
            flush_paragraph()
            section = heading_match.group(1)
            in_named_section = True
            continue
        bullet_match = bullet_re.match(raw_line)
        if bullet_match:
            flush_bullet()
            flush_paragraph()
            bullet_parts.append(bullet_match.group(1))
            continue
        if bullet_parts and (raw_line.startswith("  ") or raw_line.startswith("\t")):
            bullet_parts.append(stripped)
            continue
        if bullet_parts:
            flush_bullet()
        if in_named_section:
            paragraph_parts.append(stripped)

    flush_bullet()
    flush_paragraph()
    return constraints


def _parse_critical_flows_markdown(text: str, source: str) -> list[dict[str, str]]:
    """Extract declared critical flows and key attributes from critical-flows.md."""
    flows: list[dict[str, str]] = []
    current_name: str | None = None
    current_lines: list[str] = []

    def finalize_flow() -> None:
        if current_name is None:
            return
        fields: dict[str, str] = {}
        active_key: str | None = None
        for line in current_lines:
            stripped = line.strip()
            if not stripped:
                active_key = None
                continue
            item_match = re.match(r"^\s*[-*]\s+([^:]+):\s*(.*)$", line)
            if item_match:
                key = item_match.group(1).strip().lower()
                fields[key] = item_match.group(2).strip()
                active_key = key
            elif active_key is not None and (
                line.startswith("  ") or line.startswith("\t")
            ):
                fields[active_key] = f"{fields[active_key]} {stripped}".strip()
            else:
                active_key = None
        flows.append(
            {
                "id": slugify(current_name),
                "name": current_name,
                "owner": fields.get("authoritative owner") or "unknown",
                "trigger": fields.get("trigger") or "unknown",
                "boundary": fields.get("security/privacy boundary") or "unknown",
                "coverage_status": "unknown",
                "source": source,
            }
        )

    for raw_line in text.splitlines():
        heading_match = re.match(r"^## (?!Flow template\s*$)(.+?)\s*$", raw_line)
        if heading_match:
            finalize_flow()
            current_name = heading_match.group(1).strip()
            current_lines = []
        elif re.match(r"^## Flow template\s*$", raw_line):
            finalize_flow()
            current_name = None
            current_lines = []
        elif current_name is not None:
            current_lines.append(raw_line)
    finalize_flow()
    return flows


def _validate_accepted_decision_trust(
    payload: dict[str, Any],
    *,
    authorized_decision_makers: set[str] | None,
) -> list[str]:
    """Verify authority, acceptance evidence, and core structural invariants."""
    errors: list[str] = []
    decision_meta = payload["decision"]
    makers = [str(item) for item in decision_meta.get("decision_makers", [])]
    if authorized_decision_makers is not None:
        unauthorized = sorted(set(makers) - authorized_decision_makers)
        if not makers or unauthorized:
            errors.append(
                "unauthorized decision_makers: " + ", ".join(unauthorized or ["none"])
            )
    raw_evidence = payload.get("acceptance_evidence")
    has_evidence = isinstance(raw_evidence, list) and any(
        isinstance(item, str) and item.strip() for item in raw_evidence
    )
    if not has_evidence:
        errors.append("missing acceptance_evidence")
    options = payload.get("options", [])
    option_ids = [str(option["id"]) for option in options]
    selected_option = str(payload["selected_option"])
    if len(option_ids) != len(set(option_ids)):
        errors.append("duplicate decision option IDs")
    if selected_option not in option_ids:
        errors.append(f"selected_option {selected_option!r} does not exist")
    if "keep-current" not in option_ids:
        errors.append("missing keep-current option")
    quality_attributes = set(payload["problem"]["quality_attributes"])
    for option in options:
        opt_id = str(option["id"])
        tier = option.get("complexity_tier")
        if (opt_id == "keep-current") != (tier == "keep-current"):
            errors.append(f"option {opt_id!r} violates keep-current complexity tier")
        effects = [
            str(effect["attribute"])
            for effect in option.get("quality_attribute_effects", [])
        ]
        if len(effects) != len(set(effects)) or set(effects) != quality_attributes:
            errors.append(
                f"option {opt_id!r} quality_attribute_effects mismatch "
                "problem attributes"
            )
        rejected = option.get("rejected_reasons")
        if opt_id == selected_option and rejected:
            errors.append("selected option cannot have rejected_reasons")
        elif opt_id != selected_option and not rejected:
            errors.append(f"non-selected option {opt_id!r} missing rejected_reasons")
    for elimination in payload.get("hard_eliminations", []):
        elim_id = str(elimination["option_id"])
        if elim_id not in option_ids or elim_id == selected_option:
            errors.append(f"invalid hard_elimination for option {elim_id!r}")
    return errors


def _require_contained_file(root: Path, candidate: Path, field: str) -> Path:
    """Ensure candidate resolves inside root and refers to a regular file."""
    resolved = require_within_root(root, candidate, field)
    if not resolved.is_file():
        raise ArchitectureError(f"{field} is not a regular file: {resolved}")
    return resolved


def _configured_display_rel(
    root: Path, configured_path: str, resolved_path: Path
) -> str:
    """Return configured repo-relative POSIX path when it resolves to resolved_path."""
    raw = Path(configured_path)
    candidate = raw if raw.is_absolute() else root / raw
    normalized = Path(os.path.normpath(str(candidate)))
    try:
        rel = normalized.relative_to(root).as_posix()
        if resolve_path(normalized, "configured path") == resolved_path:
            return rel
    except (ValueError, ArchitectureError):
        pass
    return resolved_path.relative_to(root).as_posix()


def build_architecture_brief(
    project_root: Path,
    *,
    today: date | None = None,
) -> dict[str, Any]:
    """Build a strictly read-only architectural constraint brief from .architecture/."""
    raw = _expand_user_path(project_root, "project directory")
    if not raw.exists() or not raw.is_dir():
        raise ArchitectureError(
            f"Project directory does not exist or is not a directory: {project_root}"
        )
    try:
        root = raw.resolve()
    except (OSError, RuntimeError) as exc:
        raise ArchitectureError(
            f"Cannot resolve project directory {project_root}: {exc}"
        ) from exc
    evaluation_date = today or datetime.now(UTC).date()
    arch_dir = root / ".architecture"
    safe_arch_dir: Path | None = None
    arch_escape_error: str | None = None
    if arch_dir.exists() or arch_dir.is_symlink():
        try:
            safe_arch_dir = require_within_root(
                root, arch_dir, ".architecture directory"
            )
            if not safe_arch_dir.is_dir():
                raise ArchitectureError(
                    f".architecture path is not a directory: {safe_arch_dir}"
                )
        except ArchitectureError as exc:
            safe_arch_dir = None
            arch_escape_error = str(exc)
    arch_exists = safe_arch_dir is not None and safe_arch_dir.is_dir()

    unresolved_gaps: list[dict[str, Any]] = []
    dirty_tree = False
    try:
        repository_head = current_git_commit(root)
        dirty_tree = not git_is_clean(root)
    except ArchitectureError as exc:
        repository_head = "unknown"
        unresolved_gaps.append(
            {
                "kind": "unknown-evidence",
                "status": "unknown",
                "subject": "repository_head",
                "detail": str(exc),
            }
        )
    if dirty_tree:
        unresolved_gaps.append(
            {
                "kind": "dirty-worktree",
                "status": "dirty",
                "subject": "working_tree",
                "detail": (
                    "Working tree has uncommitted changes relative to repository HEAD."
                ),
            }
        )

    project_meta: dict[str, Any] = {
        "id": "missing",
        "name": "missing",
        "lifecycle": "unknown",
        "criticality": "unknown",
        "product_mode": "unknown",
        "architecture_dir_exists": arch_exists,
    }
    hard_constraints: list[dict[str, str]] = []
    critical_flows: list[dict[str, str]] = []
    active_decisions: list[dict[str, Any]] = []
    active_exceptions: dict[str, list[dict[str, Any]]] = {
        "waivers": [],
        "risk_acceptances": [],
        "baselines": [],
    }
    freshness: dict[str, Any] = {
        "status": "missing",
        "strategy": "unknown",
        "dirty_tree": dirty_tree,
        "latest_review_id": None,
        "latest_review_path": None,
        "latest_review_performed_at": None,
        "review_age_days": None,
        "max_review_age_days": None,
        "head_matches_review": None,
        "changed_paths_since_review": None,
        "note": "No verified architecture review found.",
    }
    latest_review_commit = "missing"

    if arch_escape_error is not None:
        latest_review_commit = "unknown"
        freshness["status"] = "unknown"
        freshness["note"] = arch_escape_error
        unresolved_gaps.append(
            {
                "kind": "invalid-artifact",
                "status": "unknown",
                "subject": ".architecture",
                "detail": arch_escape_error,
            }
        )
        return {
            "schema_version": "1.0",
            "project": project_meta,
            "repository_head": repository_head,
            "latest_review_commit": latest_review_commit,
            "freshness": freshness,
            "active_decisions": active_decisions,
            "hard_constraints": hard_constraints,
            "critical_flows": critical_flows,
            "active_exceptions": active_exceptions,
            "unresolved_gaps": unresolved_gaps,
        }

    if not arch_exists or safe_arch_dir is None:
        unresolved_gaps.append(
            {
                "kind": "missing-artifact",
                "status": "missing",
                "subject": ".architecture",
                "detail": (
                    "Missing .architecture/ control plane; constraints, critical "
                    "flows, reviews, decisions, and exceptions are unavailable."
                ),
            }
        )
        return {
            "schema_version": "1.0",
            "project": project_meta,
            "repository_head": repository_head,
            "latest_review_commit": latest_review_commit,
            "freshness": freshness,
            "active_decisions": active_decisions,
            "hard_constraints": hard_constraints,
            "critical_flows": critical_flows,
            "active_exceptions": active_exceptions,
            "unresolved_gaps": unresolved_gaps,
        }

    arch_dir = safe_arch_dir
    constraints_path = arch_dir / "constraints.md"
    critical_flows_path = arch_dir / "critical-flows.md"
    reviews_dir = arch_dir / "reviews"
    constraints_rel = constraints_path.relative_to(root).as_posix()
    flows_rel = critical_flows_path.relative_to(root).as_posix()
    reviews_rel = reviews_dir.relative_to(root).as_posix()

    profile_path = arch_dir / "profile.yaml"
    profile_rel = profile_path.relative_to(root).as_posix()
    if profile_path.exists() or profile_path.is_symlink():
        try:
            safe_profile_path = _require_contained_file(root, profile_path, profile_rel)
            profile = _validate_file(safe_profile_path, "project-profile.schema.json")
            project = profile["project"]
            parsed_meta = {
                "id": str(project["id"]),
                "name": str(project["name"]),
                "lifecycle": str(project.get("lifecycle", "unknown")),
                "criticality": str(project.get("criticality", "unknown")),
            }
            parsed_constraints_path = resolve_from_root(
                root, project["constraints_file"]
            )
            parsed_constraints_rel = _configured_display_rel(
                root, project["constraints_file"], parsed_constraints_path
            )
            parsed_critical_flows_path = resolve_from_root(
                root, project["critical_flows_file"]
            )
            parsed_flows_rel = _configured_display_rel(
                root, project["critical_flows_file"], parsed_critical_flows_path
            )
            parsed_reviews_dir = resolve_from_root(root, project["review_output"])
            parsed_reviews_rel = _configured_display_rel(
                root, project["review_output"], parsed_reviews_dir
            )
            parsed_profile_constraints: list[dict[str, str]] = []
            business_context = project.get("business_context", {})
            if isinstance(business_context, dict):
                for field, label in (
                    ("required_stack", "profile.required_stack"),
                    ("prohibited_services", "profile.prohibited_services"),
                    ("regulatory_constraints", "profile.regulatory_constraints"),
                    ("migration_limits", "profile.migration_limits"),
                ):
                    raw_values = business_context.get(field, [])
                    if isinstance(raw_values, list):
                        for entry in raw_values:
                            text = str(entry).strip()
                            if text:
                                parsed_profile_constraints.append(
                                    {
                                        "source": profile_rel,
                                        "section": label,
                                        "text": text,
                                    }
                                )
                offline = business_context.get("offline_requirement")
                if isinstance(offline, str) and offline not in {"none", "unknown"}:
                    parsed_profile_constraints.append(
                        {
                            "source": profile_rel,
                            "section": "profile.offline_requirement",
                            "text": f"offline_requirement: {offline}",
                        }
                    )
        except ArchitectureError as exc:
            unresolved_gaps.append(
                {
                    "kind": "invalid-artifact",
                    "status": "unknown",
                    "subject": profile_rel,
                    "detail": str(exc),
                }
            )
        else:
            project_meta.update(parsed_meta)
            constraints_path = parsed_constraints_path
            constraints_rel = parsed_constraints_rel
            critical_flows_path = parsed_critical_flows_path
            flows_rel = parsed_flows_rel
            reviews_dir = parsed_reviews_dir
            reviews_rel = parsed_reviews_rel
            hard_constraints.extend(parsed_profile_constraints)
    else:
        unresolved_gaps.append(
            {
                "kind": "missing-artifact",
                "status": "missing",
                "subject": profile_rel,
                "detail": f"Missing {profile_rel}.",
            }
        )

    if constraints_path.exists() or constraints_path.is_symlink():
        try:
            safe_constraints_path = _require_contained_file(
                root, constraints_path, "constraints file"
            )
            constraints_text = safe_constraints_path.read_text(encoding="utf-8")
        except (ArchitectureError, UnicodeDecodeError, OSError) as exc:
            unresolved_gaps.append(
                {
                    "kind": "invalid-artifact",
                    "status": "unknown",
                    "subject": constraints_rel,
                    "detail": str(exc),
                }
            )
        else:
            parsed_constraints = _parse_constraints_markdown(
                constraints_text,
                constraints_rel,
            )
            hard_constraints = [*parsed_constraints, *hard_constraints]
            if not parsed_constraints:
                unresolved_gaps.append(
                    {
                        "kind": "missing-artifact",
                        "status": "missing",
                        "subject": constraints_rel,
                        "detail": (
                            f"No explicit constraints recorded in {constraints_rel}."
                        ),
                    }
                )
    else:
        unresolved_gaps.append(
            {
                "kind": "missing-artifact",
                "status": "missing",
                "subject": constraints_rel,
                "detail": f"Missing constraints file: {constraints_rel}.",
            }
        )

    if critical_flows_path.exists() or critical_flows_path.is_symlink():
        try:
            safe_flows_path = _require_contained_file(
                root, critical_flows_path, "critical flows file"
            )
            flows_text = safe_flows_path.read_text(encoding="utf-8")
        except (ArchitectureError, UnicodeDecodeError, OSError) as exc:
            unresolved_gaps.append(
                {
                    "kind": "invalid-artifact",
                    "status": "unknown",
                    "subject": flows_rel,
                    "detail": str(exc),
                }
            )
        else:
            critical_flows = _parse_critical_flows_markdown(
                flows_text,
                flows_rel,
            )
            if not critical_flows:
                unresolved_gaps.append(
                    {
                        "kind": "missing-artifact",
                        "status": "missing",
                        "subject": flows_rel,
                        "detail": f"No critical flows declared in {flows_rel}.",
                    }
                )
    else:
        unresolved_gaps.append(
            {
                "kind": "missing-artifact",
                "status": "missing",
                "subject": flows_rel,
                "detail": f"Missing critical flows file: {flows_rel}.",
            }
        )

    max_review_age_days: int | None = None
    authorized_decision_makers: set[str] | None = None
    risk_acceptances_path = arch_dir / "risk-acceptances.yaml"
    acceptances_rel = risk_acceptances_path.relative_to(root).as_posix()
    policy_path = arch_dir / "gate-policy.yaml"
    policy_rel = policy_path.relative_to(root).as_posix()
    if policy_path.exists() or policy_path.is_symlink():
        try:
            safe_policy_path = _require_contained_file(root, policy_path, policy_rel)
            policy = _validate_file(safe_policy_path, "gate-policy.schema.json")
            parsed_product_mode = str(policy.get("product_mode", "governed"))
            parsed_authorized: set[str] | None = None
            roles_cfg = policy.get("roles")
            if isinstance(roles_cfg, dict) and isinstance(
                roles_cfg.get("decision_makers"), list
            ):
                parsed_authorized = {
                    str(maker) for maker in roles_cfg["decision_makers"]
                }
            block_cfg = policy["block"]
            parsed_strategy = str(
                block_cfg.get(
                    "freshness_strategy",
                    "exact-commit"
                    if block_cfg.get("require_current_commit")
                    else "time-window",
                )
            )
            parsed_max_age = int(block_cfg["max_review_age_days"])
            parsed_risk_acceptances_path = risk_acceptances_path
            parsed_acceptances_rel = acceptances_rel
            if isinstance(policy.get("risk_acceptances_file"), str):
                parsed_risk_acceptances_path = resolve_from_root(
                    root, policy["risk_acceptances_file"]
                )
                parsed_acceptances_rel = _configured_display_rel(
                    root,
                    policy["risk_acceptances_file"],
                    parsed_risk_acceptances_path,
                )
            parsed_waivers: list[dict[str, Any]] = []
            parsed_waiver_gaps: list[dict[str, Any]] = []
            for waiver in policy.get("waivers", []):
                if active_until(waiver["expires_on"], evaluation_date):
                    parsed_waivers.append(
                        {
                            "finding_id": str(waiver["finding_id"]),
                            "owner": str(waiver["owner"]),
                            "approved_by": str(waiver.get("approved_by", "unknown")),
                            "expires_on": str(waiver["expires_on"]),
                            "reason": str(waiver["reason"]),
                            "finding_fingerprint": str(
                                waiver.get("finding_fingerprint", "unknown")
                            ),
                        }
                    )
                else:
                    parsed_waiver_gaps.append(
                        {
                            "kind": "expired-exception",
                            "status": "expired",
                            "subject": str(waiver["finding_id"]),
                            "detail": (
                                f"Waiver expired on {waiver['expires_on']} "
                                f"(owner: {waiver['owner']})."
                            ),
                        }
                    )
        except ArchitectureError as exc:
            authorized_decision_makers = set()
            unresolved_gaps.append(
                {
                    "kind": "invalid-artifact",
                    "status": "unknown",
                    "subject": policy_rel,
                    "detail": str(exc),
                }
            )
        else:
            project_meta["product_mode"] = parsed_product_mode
            authorized_decision_makers = parsed_authorized
            freshness["strategy"] = parsed_strategy
            max_review_age_days = parsed_max_age
            freshness["max_review_age_days"] = parsed_max_age
            risk_acceptances_path = parsed_risk_acceptances_path
            acceptances_rel = parsed_acceptances_rel
            active_exceptions["waivers"].extend(parsed_waivers)
            unresolved_gaps.extend(parsed_waiver_gaps)
    else:
        unresolved_gaps.append(
            {
                "kind": "missing-artifact",
                "status": "missing",
                "subject": policy_rel,
                "detail": f"Missing {policy_rel}.",
            }
        )

    if risk_acceptances_path.exists() or risk_acceptances_path.is_symlink():
        try:
            safe_acceptances_path = _require_contained_file(
                root, risk_acceptances_path, "risk acceptances file"
            )
            risk_registry = validate_risk_acceptances(safe_acceptances_path)
            parsed_acceptances: list[dict[str, Any]] = []
            parsed_acceptance_gaps: list[dict[str, Any]] = []
            for entry in risk_registry.get("acceptances", []):
                accepted_on = parse_timestamp(
                    str(entry["accepted_at"]),
                    f"{acceptances_rel}:{entry['finding_id']}.accepted_at",
                ).date()
                if accepted_on > evaluation_date:
                    parsed_acceptance_gaps.append(
                        {
                            "kind": "expired-exception",
                            "status": "unknown",
                            "subject": str(entry["finding_id"]),
                            "detail": (
                                "Risk acceptance starts in the future "
                                f"({accepted_on.isoformat()})."
                            ),
                        }
                    )
                elif active_until(entry["expires_on"], evaluation_date):
                    parsed_acceptances.append(
                        {
                            "finding_id": str(entry["finding_id"]),
                            "accepted_by": str(entry["accepted_by"]),
                            "approved_by": str(entry["approved_by"]),
                            "expires_on": str(entry["expires_on"]),
                            "reason": str(entry["reason"]),
                            "compensating_controls": [
                                str(ctrl)
                                for ctrl in entry.get("compensating_controls", [])
                            ],
                            "finding_fingerprint": str(entry["finding_fingerprint"]),
                        }
                    )
                else:
                    parsed_acceptance_gaps.append(
                        {
                            "kind": "expired-exception",
                            "status": "expired",
                            "subject": str(entry["finding_id"]),
                            "detail": (
                                f"Risk acceptance expired on {entry['expires_on']}."
                            ),
                        }
                    )
        except ArchitectureError as exc:
            unresolved_gaps.append(
                {
                    "kind": "invalid-artifact",
                    "status": "unknown",
                    "subject": acceptances_rel,
                    "detail": str(exc),
                }
            )
        else:
            active_exceptions["risk_acceptances"].extend(parsed_acceptances)
            unresolved_gaps.extend(parsed_acceptance_gaps)
    else:
        unresolved_gaps.append(
            {
                "kind": "missing-artifact",
                "status": "missing",
                "subject": acceptances_rel,
                "detail": f"Missing risk acceptances file: {acceptances_rel}.",
            }
        )

    baseline_path = arch_dir / "baseline.yaml"
    baseline_rel = baseline_path.relative_to(root).as_posix()
    if baseline_path.exists() or baseline_path.is_symlink():
        try:
            safe_baseline_path = _require_contained_file(
                root, baseline_path, "baseline file"
            )
            baseline = validate_baseline(safe_baseline_path)
            parsed_baselines: list[dict[str, Any]] = []
            parsed_baseline_gaps: list[dict[str, Any]] = []
            for entry in baseline.get("findings", []):
                recorded_on = parse_date(
                    str(entry["recorded_on"]),
                    f"{baseline_rel}:{entry['id']}.recorded_on",
                )
                if recorded_on > evaluation_date:
                    parsed_baseline_gaps.append(
                        {
                            "kind": "expired-exception",
                            "status": "unknown",
                            "subject": str(entry["id"]),
                            "detail": (
                                "Baseline entry starts in the future "
                                f"({recorded_on.isoformat()})."
                            ),
                        }
                    )
                elif active_until(entry.get("expires_on"), evaluation_date):
                    parsed_baselines.append(
                        {
                            "finding_id": str(entry["id"]),
                            "owner": str(entry.get("owner", "unknown")),
                            "recorded_on": str(entry["recorded_on"]),
                            "expires_on": (
                                str(entry["expires_on"])
                                if entry.get("expires_on") is not None
                                else None
                            ),
                            "reason": str(entry.get("reason", "")),
                            "finding_fingerprint": str(
                                entry.get("finding_fingerprint", "unknown")
                            ),
                        }
                    )
                else:
                    parsed_baseline_gaps.append(
                        {
                            "kind": "expired-exception",
                            "status": "expired",
                            "subject": str(entry["id"]),
                            "detail": (
                                f"Baseline entry expired on {entry['expires_on']}."
                            ),
                        }
                    )
        except ArchitectureError as exc:
            unresolved_gaps.append(
                {
                    "kind": "invalid-artifact",
                    "status": "unknown",
                    "subject": baseline_rel,
                    "detail": str(exc),
                }
            )
        else:
            active_exceptions["baselines"].extend(parsed_baselines)
            unresolved_gaps.extend(parsed_baseline_gaps)
    else:
        unresolved_gaps.append(
            {
                "kind": "missing-artifact",
                "status": "missing",
                "subject": baseline_rel,
                "detail": f"Missing {baseline_rel}.",
            }
        )

    if reviews_dir.exists() or reviews_dir.is_symlink():
        safe_reviews_dir: Path | None = None
        try:
            safe_reviews_dir = require_within_root(
                root, reviews_dir, "reviews directory"
            )
            if not safe_reviews_dir.is_dir():
                raise ArchitectureError(
                    f"Reviews path is not a directory: {safe_reviews_dir}"
                )
        except ArchitectureError as exc:
            safe_reviews_dir = None
            latest_review_commit = "unknown"
            freshness["status"] = "unknown"
            freshness["note"] = str(exc)
            unresolved_gaps.append(
                {
                    "kind": "invalid-artifact",
                    "status": "unknown",
                    "subject": reviews_rel,
                    "detail": str(exc),
                }
            )
        if safe_reviews_dir is not None:
            reviews_dir = safe_reviews_dir
            latest_review: dict[str, Any] | None = None
            latest_path: Path | None = None
            try:
                latest_path = find_latest_review(reviews_dir)
                latest_path = require_within_root(root, latest_path, "latest review")
                latest_review = _load_yaml(latest_path)
            except ArchitectureError as exc:
                is_missing = "No verified review found" in str(exc)
                if not is_missing:
                    latest_review_commit = "unknown"
                    freshness["status"] = "unknown"
                    freshness["note"] = str(exc)
                unresolved_gaps.append(
                    {
                        "kind": (
                            "missing-artifact" if is_missing else "invalid-artifact"
                        ),
                        "status": "missing" if is_missing else "unknown",
                        "subject": reviews_rel,
                        "detail": str(exc),
                    }
                )

            if latest_review is not None and latest_path is not None:
                review_meta = latest_review["review"]
                review_id = str(review_meta["id"])
                review_rel = latest_path.relative_to(root).as_posix()
                raw_commit = review_meta.get("commit")
                if (
                    isinstance(raw_commit, str)
                    and raw_commit
                    and raw_commit != "unknown"
                ):
                    latest_review_commit = raw_commit
                else:
                    latest_review_commit = "unknown"
                performed_at: datetime | None = None
                try:
                    performed_at = parse_timestamp(
                        str(review_meta["performed_at"]),
                        f"{review_rel}:review.performed_at",
                    )
                except ArchitectureError as exc:
                    freshness.update(
                        {
                            "status": "unknown",
                            "latest_review_id": review_id,
                            "latest_review_path": review_rel,
                            "latest_review_performed_at": str(
                                review_meta.get("performed_at", "")
                            ),
                            "note": str(exc),
                        }
                    )
                    unresolved_gaps.append(
                        {
                            "kind": "invalid-artifact",
                            "status": "unknown",
                            "subject": review_rel,
                            "detail": str(exc),
                        }
                    )
                if performed_at is not None:
                    review_age_days = (evaluation_date - performed_at.date()).days
                    head_matches: bool | None = None
                    changed_count: int | None = None
                    notes: list[str] = []
                    if (
                        repository_head != "unknown"
                        and latest_review_commit != "unknown"
                    ):
                        head_matches = repository_head == latest_review_commit
                        if head_matches:
                            changed_count = 0
                        else:
                            try:
                                if git_is_ancestor(
                                    root, latest_review_commit, repository_head
                                ):
                                    changed_count = len(
                                        git_changed_paths(
                                            root, latest_review_commit, repository_head
                                        )
                                    )
                                    notes.append(
                                        f"{changed_count} path(s) changed since "
                                        "reviewed commit"
                                    )
                                else:
                                    notes.append(
                                        "Reviewed commit is not an ancestor of "
                                        "repository HEAD"
                                    )
                            except ArchitectureError as exc:
                                notes.append(
                                    f"Unable to compare review commit with HEAD: {exc}"
                                )
                    else:
                        notes.append(
                            "Commit freshness cannot be verified (unknown commit)."
                        )

                    if dirty_tree:
                        notes.append("Working tree has uncommitted changes.")

                    age_stale = max_review_age_days is not None and (
                        review_age_days < 0 or review_age_days > max_review_age_days
                    )
                    if age_stale and max_review_age_days is not None:
                        notes.append(
                            f"Review age is {review_age_days} day(s) "
                            f"(policy limit: {max_review_age_days})."
                        )
                    commit_stale = head_matches is False
                    if head_matches is None:
                        freshness_status = "stale-age" if age_stale else "unknown"
                    elif commit_stale and age_stale:
                        freshness_status = "stale-commit-and-age"
                    elif commit_stale:
                        freshness_status = "stale-commit"
                    elif age_stale:
                        freshness_status = "stale-age"
                    elif dirty_tree:
                        freshness_status = "dirty-worktree"
                    else:
                        freshness_status = "current"

                    freshness.update(
                        {
                            "status": freshness_status,
                            "dirty_tree": dirty_tree,
                            "latest_review_id": review_id,
                            "latest_review_path": review_rel,
                            "latest_review_performed_at": str(
                                review_meta["performed_at"]
                            ),
                            "review_age_days": review_age_days,
                            "head_matches_review": head_matches,
                            "changed_paths_since_review": changed_count,
                            "note": (
                                "; ".join(notes)
                                if notes
                                else (
                                    "Verified review matches repository HEAD within "
                                    "age limit."
                                )
                            ),
                        }
                    )
                    if freshness_status not in {"current", "dirty-worktree"}:
                        unresolved_gaps.append(
                            {
                                "kind": (
                                    "stale-review"
                                    if freshness_status.startswith("stale")
                                    else "unknown-evidence"
                                ),
                                "status": (
                                    "stale"
                                    if freshness_status.startswith("stale")
                                    else "unknown"
                                ),
                                "subject": review_id,
                                "detail": freshness["note"],
                            }
                        )

                flow_coverage = {
                    str(item["id"]): str(item["status"])
                    for item in latest_review.get("critical_flow_coverage", [])
                    if isinstance(item, dict) and "id" in item and "status" in item
                }
                for flow in critical_flows:
                    status = flow_coverage.get(flow["id"], "unknown")
                    flow["coverage_status"] = status
                    if status in {"not_assessed", "unknown"}:
                        unresolved_gaps.append(
                            {
                                "kind": "unassessed-flow",
                                "status": "unknown",
                                "subject": flow["id"],
                                "detail": (
                                    f"Critical flow {flow['name']!r} has coverage "
                                    f"status {status!r} in latest review."
                                ),
                            }
                        )

                open_risks: list[dict[str, Any]] = []
                for finding in latest_review.get("findings", []):
                    if not isinstance(finding, dict):
                        continue
                    ver_status = finding.get("verification", {}).get("status")
                    finding_id = str(finding.get("id", "unknown"))
                    rule_id = str(finding.get("rule_id", "unknown"))
                    title = str(finding.get("title", ""))
                    eff_severity = effective_finding_severity(finding)
                    skey = stable_finding_key(finding)
                    if (
                        finding.get("kind") == "risk"
                        and ver_status == "confirmed"
                        and finding.get("status") in {"open", "planned", "in-progress"}
                    ):
                        open_risks.append(
                            {
                                "kind": "open-risk",
                                "status": "open",
                                "subject": finding_id,
                                "detail": (
                                    f"[{eff_severity.upper()}] ({rule_id}, "
                                    f"{finding['status']}) {title}"
                                ),
                                "finding_id": finding_id,
                                "rule_id": rule_id,
                                "severity": eff_severity,
                                "finding_status": str(finding["status"]),
                                "stable_key": skey,
                            }
                        )
                    elif ver_status == "needs-evidence":
                        unresolved_gaps.append(
                            {
                                "kind": "needs-evidence",
                                "status": "unknown",
                                "subject": finding_id,
                                "detail": f"({rule_id}) {title} — needs evidence",
                                "finding_id": finding_id,
                                "rule_id": rule_id,
                                "severity": eff_severity,
                                "stable_key": skey,
                            }
                        )
                open_risks.sort(
                    key=lambda item: (
                        -SEVERITY_ORDER.get(str(item["severity"]), -1),
                        str(item["finding_id"]),
                    )
                )
                unresolved_gaps.extend(open_risks)

                for unknown_entry in latest_review.get("unknowns", []):
                    text = str(unknown_entry).strip()
                    if text:
                        unresolved_gaps.append(
                            {
                                "kind": "review-unknown",
                                "status": "unknown",
                                "subject": review_id,
                                "detail": text,
                            }
                        )

            accepted_records: list[tuple[datetime, str, str, dict[str, Any]]] = []
            superseded_ids: set[str] = set()
            for artifact in sorted(reviews_dir.glob("*.yaml")):
                artifact_rel = artifact.relative_to(root).as_posix()
                try:
                    safe_artifact = _require_contained_file(
                        root, artifact, "review directory artifact"
                    )
                    require_within_root(
                        reviews_dir, safe_artifact, "review directory artifact"
                    )
                    payload = _load_yaml(safe_artifact)
                except ArchitectureError as exc:
                    unresolved_gaps.append(
                        {
                            "kind": "invalid-artifact",
                            "status": "unknown",
                            "subject": artifact_rel,
                            "detail": str(exc),
                        }
                    )
                    continue
                if "decision" not in payload:
                    continue
                try:
                    _validate_data(
                        payload, "architecture-decision.schema.json", safe_artifact
                    )
                except ArchitectureError as exc:
                    unresolved_gaps.append(
                        {
                            "kind": "invalid-artifact",
                            "status": "unknown",
                            "subject": artifact_rel,
                            "detail": str(exc),
                        }
                    )
                    continue
                decision_meta = payload["decision"]
                if decision_meta.get("status") != "accepted":
                    continue
                try:
                    decided_at = parse_timestamp(
                        str(decision_meta["decided_at"]),
                        f"{artifact_rel}:decision.decided_at",
                    )
                except ArchitectureError as exc:
                    unresolved_gaps.append(
                        {
                            "kind": "invalid-artifact",
                            "status": "unknown",
                            "subject": artifact_rel,
                            "detail": str(exc),
                        }
                    )
                    continue
                trust_errors = _validate_accepted_decision_trust(
                    payload,
                    authorized_decision_makers=authorized_decision_makers,
                )
                if trust_errors:
                    unresolved_gaps.append(
                        {
                            "kind": "untrusted-decision",
                            "status": "unknown",
                            "subject": str(decision_meta["id"]),
                            "detail": f"{artifact_rel}: " + "; ".join(trust_errors),
                        }
                    )
                    continue
                supersedes = decision_meta.get("supersedes")
                if isinstance(supersedes, str) and supersedes:
                    superseded_ids.add(supersedes)
                selected_option = str(payload["selected_option"])
                selected_title = next(
                    (
                        str(option.get("title", ""))
                        for option in payload.get("options", [])
                        if isinstance(option, dict)
                        and option.get("id") == selected_option
                    ),
                    "",
                )
                rel_path = safe_artifact.relative_to(root).as_posix()
                accepted_records.append(
                    (
                        decided_at,
                        str(decision_meta["id"]),
                        rel_path,
                        {
                            "id": str(decision_meta["id"]),
                            "decided_at": str(decision_meta["decided_at"]),
                            "decision_kind": str(
                                decision_meta.get("decision_kind", "remediation")
                            ),
                            "selected_option": selected_option,
                            "selected_option_title": selected_title,
                            "rationale": str(payload.get("rationale", "")).strip(),
                            "source": str(
                                decision_meta.get("source_review")
                                or decision_meta.get("source_context")
                                or "unknown"
                            ),
                            "revisit_triggers": [
                                str(item).strip()
                                for item in payload.get("revisit_triggers", [])
                                if str(item).strip()
                            ],
                            "path": rel_path,
                        },
                    )
                )
            accepted_records.sort(
                key=lambda item: (item[0], item[1], item[2]),
                reverse=True,
            )
            active_decisions = [
                record
                for _, decision_id, _, record in accepted_records
                if decision_id not in superseded_ids
            ]
    else:
        unresolved_gaps.append(
            {
                "kind": "missing-artifact",
                "status": "missing",
                "subject": reviews_rel,
                "detail": "Missing .architecture/reviews directory.",
            }
        )

    return {
        "schema_version": "1.0",
        "project": project_meta,
        "repository_head": repository_head,
        "latest_review_commit": latest_review_commit,
        "freshness": freshness,
        "active_decisions": active_decisions,
        "hard_constraints": hard_constraints,
        "critical_flows": critical_flows,
        "active_exceptions": active_exceptions,
        "unresolved_gaps": unresolved_gaps,
    }


def render_architecture_brief_markdown(brief: dict[str, Any]) -> str:
    """Render a compact, lossless Markdown architectural constraint brief."""
    project = brief["project"]
    freshness = brief["freshness"]
    age_text = (
        f"{freshness['review_age_days']}d"
        if freshness.get("review_age_days") is not None
        else "unknown"
    )
    max_age_text = (
        f"{freshness['max_review_age_days']}d"
        if freshness.get("max_review_age_days") is not None
        else "unknown"
    )
    worktree_text = "dirty" if freshness.get("dirty_tree") else "clean"
    lines: list[str] = [
        f"# Architecture Constraint Brief: {project['name']}",
        "",
        f"- **Schema Version**: `{brief['schema_version']}`",
        (
            f"- **Project**: `{project['id']}` "
            f"(lifecycle: `{project['lifecycle']}`, "
            f"criticality: `{project['criticality']}`, "
            f"mode: `{project['product_mode']}`)"
        ),
        f"- **Repository HEAD**: `{brief['repository_head']}`",
        f"- **Latest Review Commit**: `{brief['latest_review_commit']}`",
        (
            f"- **Freshness**: `{freshness['status']}` "
            f"(strategy: `{freshness['strategy']}`, "
            f"worktree: `{worktree_text}`, "
            f"review: `{freshness.get('latest_review_id') or 'missing'}`, "
            f"age: `{age_text}` / `{max_age_text}`) — {freshness['note']}"
        ),
        "",
        "## Hard Constraints",
        "",
    ]

    constraints = brief["hard_constraints"]
    if not constraints:
        lines.append(
            "- `missing`: No hard constraints found; inspect Unresolved Gaps below."
        )
        lines.append("")
    else:
        grouped: dict[tuple[str, str], list[str]] = {}
        for item in constraints:
            key = (str(item["section"]), str(item["source"]))
            grouped.setdefault(key, []).append(str(item["text"]))
        for (section, source), entries in grouped.items():
            lines.append(f"### {section} (`{source}`)")
            lines.append("")
            for entry in entries:
                lines.append(f"- {entry}")
            lines.append("")

    lines.extend(["## Critical Flows", ""])
    flows = brief["critical_flows"]
    if not flows:
        lines.append(
            "- `missing`: No critical flows declared; inspect Unresolved Gaps below."
        )
        lines.append("")
    else:
        lines.append("| Flow ID | Name | Owner | Latest Coverage |")
        lines.append("| --- | --- | --- | --- |")
        for flow in flows:
            lines.append(
                f"| `{flow['id']}` | {flow['name']} | {flow['owner']} | "
                f"`{flow['coverage_status']}` |"
            )
        lines.append("")

    lines.extend(["## Active Decisions", ""])
    decisions = brief["active_decisions"]
    if not decisions:
        lines.append("None active.")
        lines.append("")
    else:
        for decision in decisions:
            summary = decision["selected_option_title"] or decision["rationale"]
            lines.append(
                f"- **`{decision['id']}`** (`{decision['decided_at']}`, "
                f"`{decision['decision_kind']}`, selected: "
                f"`{decision['selected_option']}`) — {summary}"
            )
            if decision["revisit_triggers"]:
                triggers = "; ".join(decision["revisit_triggers"])
                lines.append(f"  - Revisit triggers: {triggers}")
            lines.append(f"  - Source: `{decision['path']}`")
        lines.append("")

    lines.extend(["## Active Exceptions", ""])
    exceptions = brief["active_exceptions"]
    waivers = exceptions.get("waivers", [])
    acceptances = exceptions.get("risk_acceptances", [])
    baselines = exceptions.get("baselines", [])
    if not waivers and not acceptances and not baselines:
        lines.append("None active.")
        lines.append("")
    else:
        if waivers:
            lines.append("### Waivers")
            lines.append("")
            for waiver in waivers:
                lines.append(
                    f"- **`{waiver['finding_id']}`** (owner: `{waiver['owner']}`, "
                    f"approved by: `{waiver['approved_by']}`, "
                    f"expires: `{waiver['expires_on']}`): {waiver['reason']}"
                )
            lines.append("")
        if acceptances:
            lines.append("### Risk Acceptances")
            lines.append("")
            for acceptance in acceptances:
                controls = ", ".join(acceptance.get("compensating_controls", []))
                lines.append(
                    f"- **`{acceptance['finding_id']}`** "
                    f"(accepted by: `{acceptance['accepted_by']}`, "
                    f"approved by: `{acceptance['approved_by']}`, "
                    f"expires: `{acceptance['expires_on']}`): {acceptance['reason']}"
                )
                if controls:
                    lines.append(f"  - Compensating controls: {controls}")
            lines.append("")
        if baselines:
            lines.append("### Baselines")
            lines.append("")
            for entry in baselines:
                expires = entry.get("expires_on") or "none"
                lines.append(
                    f"- **`{entry['finding_id']}`** (owner: `{entry['owner']}`, "
                    f"recorded: `{entry['recorded_on']}`, "
                    f"expires: `{expires}`): {entry['reason']}"
                )
            lines.append("")

    lines.extend(["## Unresolved Gaps", ""])
    gaps = brief["unresolved_gaps"]
    if not gaps:
        lines.append("None detected.")
        lines.append("")
    else:
        for gap in gaps:
            suffix = (
                f" [stable_key: `{gap['stable_key']}`]" if gap.get("stable_key") else ""
            )
            lines.append(
                f"- **[`{gap['status']}` / `{gap['kind']}`] `{gap['subject']}`**: "
                f"{gap['detail']}{suffix}"
            )
        lines.append("")

    return "\n".join(lines)


def _casefolded_parts(path: Path) -> tuple[str, ...]:
    return tuple(part.casefold() for part in path.parts)


def _path_equals_ci(left: Path, right: Path) -> bool:
    if _casefolded_parts(left) == _casefolded_parts(right):
        return True
    if left.exists() and right.exists():
        try:
            return left.samefile(right)
        except OSError:
            return False
    return False


def _relative_parts_ci(path: Path, directory: Path) -> tuple[str, ...] | None:
    path_parts = _casefolded_parts(path)
    dir_parts = _casefolded_parts(directory)
    if len(path_parts) >= len(dir_parts) and path_parts[: len(dir_parts)] == dir_parts:
        return path_parts[len(dir_parts) :]
    if directory.exists():
        for candidate in (path, *path.parents):
            if candidate.exists():
                try:
                    if candidate.samefile(directory):
                        return path_parts[len(_casefolded_parts(candidate)) :]
                except OSError:
                    continue
    return None


def _path_within_ci(path: Path, directory: Path) -> bool:
    return _relative_parts_ci(path, directory) is not None


def _profile_protected_paths(
    root: Path,
    arch_dir: Path,
) -> tuple[set[Path], set[Path]]:
    """Collect custom governance paths declared in .architecture/profile.yaml."""
    protected_files: set[Path] = set()
    protected_dirs: set[Path] = set()
    if not (arch_dir.exists() or arch_dir.is_symlink()):
        return protected_files, protected_dirs
    safe_arch_dir = require_within_root(root, arch_dir, ".architecture directory")
    profile_path = safe_arch_dir / "profile.yaml"
    if not (profile_path.exists() or profile_path.is_symlink()):
        return protected_files, protected_dirs
    safe_profile_path = require_within_root(
        root, profile_path, ".architecture/profile.yaml"
    )
    if not safe_profile_path.is_file():
        return protected_files, protected_dirs
    try:
        profile_data = _load_yaml(safe_profile_path)
    except ArchitectureError:
        return protected_files, protected_dirs
    project_cfg = profile_data.get("project")
    if not isinstance(project_cfg, dict):
        return protected_files, protected_dirs
    for key in ("constraints_file", "critical_flows_file"):
        configured = project_cfg.get(key)
        if isinstance(configured, str) and configured.strip():
            protected_files.add(resolve_from_root(root, configured))
    configured_reviews = project_cfg.get("review_output")
    if isinstance(configured_reviews, str) and configured_reviews.strip():
        protected_dirs.add(resolve_from_root(root, configured_reviews))
    return protected_files, protected_dirs


def write_architecture_brief(
    project_root: Path,
    output_path: Path,
    content: str,
    *,
    output_format: str = "markdown",
    force: bool = False,
) -> Path:
    """Atomically write an exported brief without overwriting canonical artifacts."""
    try:
        root = _expand_user_path(project_root, "project directory").resolve()
        candidate = _expand_user_path(output_path, "brief output")
        target = candidate if candidate.is_absolute() else root / candidate
        resolved = require_within_root(root, target, "brief output")
        is_symlink_target = target.is_symlink() or (
            target.name not in {"", ".", ".."}
            and (target.parent.resolve() / target.name).is_symlink()
        )
    except ArchitectureError as exc:
        if str(exc).startswith("Cannot resolve brief output"):
            raise ArchitectureError(
                f"Cannot write brief output {output_path}: {exc}"
            ) from exc
        raise
    except (OSError, RuntimeError) as exc:
        raise ArchitectureError(
            f"Cannot write brief output {output_path}: {exc}"
        ) from exc
    if is_symlink_target:
        raise ArchitectureError(
            f"Refusing to write brief output through symlink: {target}"
        )
    if resolved.suffix.lower() in {".yaml", ".yml"}:
        raise ArchitectureError(
            f"Refusing to overwrite YAML governance artifact: {resolved}"
        )
    allowed_suffixes = {".json"} if output_format == "json" else {".md", ".markdown"}
    if resolved.suffix.lower() not in allowed_suffixes:
        expected = ", ".join(sorted(allowed_suffixes))
        raise ArchitectureError(
            f"Brief output for format {output_format!r} must use extension "
            f"{expected}, got: {resolved}"
        )
    arch_dir = root / ".architecture"
    if arch_dir.exists() or arch_dir.is_symlink():
        safe_arch_dir = require_within_root(root, arch_dir, ".architecture directory")
    else:
        safe_arch_dir = arch_dir
    arch_roots = (
        (safe_arch_dir,) if safe_arch_dir == arch_dir else (safe_arch_dir, arch_dir)
    )
    for protected_arch in arch_roots:
        rel_parts = _relative_parts_ci(resolved, protected_arch)
        if rel_parts is not None and (
            not rel_parts
            or rel_parts[0] in _PROTECTED_GOVERNANCE_DIRS
            or (len(rel_parts) == 1 and rel_parts[0] in _PROTECTED_GOVERNANCE_FILES)
        ):
            raise ArchitectureError(
                f"Refusing to overwrite canonical governance artifact: {resolved}"
            )
    protected_files, protected_dirs = _profile_protected_paths(root, safe_arch_dir)
    if any(_path_equals_ci(resolved, pfile) for pfile in protected_files) or any(
        _path_within_ci(resolved, pdir) for pdir in protected_dirs
    ):
        raise ArchitectureError(
            f"Refusing to overwrite canonical governance artifact: {resolved}"
        )
    if resolved.exists() and resolved.is_dir():
        raise ArchitectureError(
            f"Refusing to write brief output to directory: {resolved}"
        )
    default_outputs = (
        safe_arch_dir / "brief.md",
        safe_arch_dir / "brief.json",
    )
    is_default_output = any(
        not default_path.is_symlink()
        and _casefolded_parts(resolved) == _casefolded_parts(default_path)
        for default_path in default_outputs
    )
    if not is_default_output and resolved.exists() and not force:
        raise ArchitectureError(
            f"Refusing to overwrite existing non-default file without --force: "
            f"{resolved}"
        )
    temp_path: Path | None = None
    try:
        resolved.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=".brief-",
            suffix=resolved.suffix,
            dir=resolved.parent,
        )
        os.close(fd)
        temp_path = Path(temp_name)
        temp_path.write_text(content, encoding="utf-8")
        temp_path.replace(resolved)
    except OSError as exc:
        raise ArchitectureError(f"Cannot write brief output {resolved}: {exc}") from exc
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    return resolved
