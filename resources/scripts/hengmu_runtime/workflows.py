"""Daily developer-ergonomics workflows built on the deterministic trust kernel."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from hengmu_runtime.foundation import (
    TEMPLATE_ROOT,
    ArchitectureError,
    _load_yaml,
    _validate_data,
    _validate_file,
    parse_timestamp,
    require_within_root,
    write_yaml,
)
from hengmu_runtime.providers import evidence_provider_status
from hengmu_runtime.reviews import find_latest_review, validate_review
from hengmu_runtime.selector_provenance import verify_selector_source_inputs


def doctor_project(project_root: Path) -> dict[str, Any]:
    """Perform a strictly read-only health check of a repository's governance setup."""
    raw = project_root.expanduser()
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
            severity_label = str(item["severity"]).upper()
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
