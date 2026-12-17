#!/usr/bin/env python3
"""Run one benchmark case through Codex with a structured observation contract."""

from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, TypeGuard, cast

import yaml
from jsonschema import Draft202012Validator, FormatChecker

CODEX_FALLBACK_TOOL_ITEM_TYPES = frozenset(
    {"command_execution", "mcp_tool_call", "web_search", "file_change"}
)

CANONICAL_TRADEOFFS = (
    "availability",
    "client-complexity",
    "consistency",
    "cost",
    "delivery-semantics",
    "deployment-independence",
    "evaluation",
    "implementation-complexity",
    "latency",
    "maintainability",
    "migration-risk",
    "offline-capability",
    "operational-complexity",
    "recovery",
    "reliability",
    "reversibility",
    "routing-complexity",
    "safety",
    "security",
    "team-ownership",
)


def within(root: Path, value: Path, label: str) -> Path:
    resolved = value.resolve()
    try:
        resolved.relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError(f"{label} escapes repository root: {resolved}") from exc
    return resolved


def load_context_manifest(root: Path, value: Path) -> dict[str, Any]:
    path = within(
        root,
        value if value.is_absolute() else root / value,
        "context manifest",
    )
    if not path.is_file():
        raise ValueError(f"Context manifest is missing: {path}")
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Context manifest must contain a mapping")
    schema_path = within(
        root,
        root / "resources" / "schemas" / "benchmark-context-manifest.schema.json",
        "context manifest schema",
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    errors = sorted(
        Draft202012Validator(schema).iter_errors(payload),
        key=lambda error: list(error.path),
    )
    if errors:
        raise ValueError(
            "Context manifest is invalid: "
            + "; ".join(error.message for error in errors)
        )
    return payload


def treatment_for(
    manifest: dict[str, Any],
    *,
    condition: str,
    skill: str,
) -> dict[str, Any]:
    matches = [
        item
        for item in manifest["treatments"]
        if item["condition"] == condition and item["skill"] == skill
    ]
    if len(matches) != 1:
        raise ValueError(
            f"Context manifest must define one {condition!r} treatment for {skill!r}"
        )
    return cast(dict[str, Any], matches[0])


def resolve_treatment_paths(
    root: Path,
    treatment: dict[str, Any],
    category: str,
) -> list[Path]:
    result = []
    for relative in treatment[category]:
        path = within(root, root / relative, f"context {category}")
        if not path.is_file():
            raise ValueError(f"Context {category} input is missing: {relative}")
        result.append(path)
    return result


def build_prompt(
    *,
    skill_path: Path,
    knowledge_root: Path,
    fixture: Path,
    task: str,
    condition: str = "full",
    compact_skill_paths: list[Path] | None = None,
    reference_paths: list[Path] | None = None,
    knowledge_paths: list[Path] | None = None,
    tool_description_paths: list[Path] | None = None,
) -> str:
    solution_output = ""
    if skill_path.parent.name == "architecture-solution-advisor":
        tradeoffs = ", ".join(CANONICAL_TRADEOFFS)
        solution_output = f"""
This is a solution-advisor case. Also return observed_decision with:
- selected_option: the canonical selected knowledge ID without its kind prefix
  (style.web-queue-worker becomes web-queue-worker), or the exact slug of a
  Decision Guide option heading (Single agent with tools becomes
  single-agent-with-tools). Never add keep, retain, adopt, current, display,
  or another synonym;
- compared_tradeoffs: atomic IDs from this canonical vocabulary only:
  {tradeoffs}. Record each dimension separately; never combine dimensions into
  an A-vs-B identifier;
- knowledge_ids: only IDs from knowledge entries you actually used;
- rejected_options: at least two viable options with evidence-backed reasons;
- migration_slices: concrete reversible slices, even when retaining the design.
"""
    else:
        solution_output = """
This is not a solution-advisor case. Return observed_decision with
selected_option set to "not-applicable" and all four array fields empty.
"""
    if condition == "full":
        treatment_instructions = f"""Read and follow the Skill completely:
{skill_path}
"""
        if reference_paths:
            treatment_instructions += (
                "\nRead these declared references before reaching a conclusion:\n"
                + "\n".join(f"- {path}" for path in reference_paths)
                + "\n"
            )
        if knowledge_paths:
            treatment_instructions += (
                "\nUse only these declared knowledge entries when needed:\n"
                + "\n".join(f"- {path}" for path in knowledge_paths)
                + "\n"
            )
    elif condition == "compressed":
        compact_skill_paths = compact_skill_paths or []
        reference_paths = reference_paths or []
        knowledge_paths = knowledge_paths or []
        if not compact_skill_paths:
            raise ValueError("Compressed benchmark treatment requires a compact Skill")
        treatment_instructions = (
            "Read and follow these compact benchmark instructions:\n"
        )
        treatment_instructions += "\n".join(f"- {path}" for path in compact_skill_paths)
        if reference_paths:
            treatment_instructions += (
                "\n\nRead these declared references only when needed:\n"
            )
            treatment_instructions += "\n".join(f"- {path}" for path in reference_paths)
        if knowledge_paths:
            treatment_instructions += (
                "\n\nUse only these declared knowledge entries when needed:\n"
            )
            treatment_instructions += "\n".join(f"- {path}" for path in knowledge_paths)
    elif condition == "base":
        treatment_instructions = "Use only the fixture evidence and task below.\n"
    else:
        raise ValueError(f"Unsupported benchmark condition: {condition}")
    tool_text = "\n\n".join(
        path.read_text(encoding="utf-8").strip()
        for path in (tool_description_paths or [])
    )
    return f"""{treatment_instructions}

Inspect only this benchmark fixture and its files:
{fixture}

Task:
{task}

{tool_text}
{solution_output}
"""


def allowed_rule_ids(root: Path) -> list[str]:
    result: set[str] = set()
    for path in sorted((root / "resources" / "rules").glob("*.yaml")):
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        result.update(rule["id"] for rule in payload["rules"])
    if not result:
        raise RuntimeError("No machine Rule Pack IDs are available")
    return sorted(result)


def evidence_errors(observation: dict[str, Any], fixture: Path) -> list[str]:
    errors: list[str] = []
    fixture = fixture.resolve()
    for finding in observation["observed_findings"]:
        for index, evidence in enumerate(finding["evidence"], start=1):
            relative = Path(evidence["path"])
            label = f"{finding['rule_id']} evidence {index}"
            if relative.is_absolute() or ".." in relative.parts:
                errors.append(f"{label} path is not fixture-relative")
                continue
            source = (fixture / relative).resolve()
            try:
                source.relative_to(fixture)
                lines = source.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeDecodeError, ValueError):
                errors.append(f"{label} path cannot be read")
                continue
            line_start = evidence["line_start"]
            line_end = evidence["line_end"]
            if line_end < line_start or line_end > len(lines):
                errors.append(f"{label} line range is invalid")
                continue
            selected = "\n".join(lines[line_start - 1 : line_end])
            if evidence["excerpt"] not in selected:
                errors.append(f"{label} excerpt is not verbatim in its line range")
    return errors


def validate_observation(observation: dict[str, Any], schema: dict[str, Any]) -> None:
    errors = sorted(
        Draft202012Validator(
            schema,
            format_checker=FormatChecker(),
        ).iter_errors(observation),
        key=lambda error: list(error.path),
    )
    if errors:
        raise ValueError(
            "Codex observation failed schema validation: "
            + "; ".join(error.message for error in errors)
        )


def _is_nonneg_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_nonneg_number(value: Any) -> TypeGuard[int | float]:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


def parse_codex_jsonl_usage(stdout_text: str) -> dict[str, int]:
    """Extract token and deduplicated tool-call telemetry from Codex JSONL."""
    input_tokens = 0
    output_tokens = 0
    saw_input_tokens = False
    saw_output_tokens = False
    saw_turn_completed = False
    tool_call_items = 0
    fallback_tool_items = 0
    for line in stdout_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        event_type = event.get("type")
        if event_type == "turn.completed":
            saw_turn_completed = True
            raw_usage = event.get("usage")
            if isinstance(raw_usage, dict):
                raw_input = raw_usage.get("input_tokens")
                if _is_nonneg_int(raw_input):
                    input_tokens += raw_input
                    saw_input_tokens = True
                raw_output = raw_usage.get("output_tokens")
                if _is_nonneg_int(raw_output):
                    output_tokens += raw_output
                    saw_output_tokens = True
        elif event_type == "item.completed":
            item = event.get("item")
            if isinstance(item, dict):
                item_type = item.get("type")
                if item_type == "tool_call":
                    tool_call_items += 1
                elif item_type in CODEX_FALLBACK_TOOL_ITEM_TYPES:
                    fallback_tool_items += 1
    usage: dict[str, int] = {}
    if saw_input_tokens:
        usage["input_tokens"] = input_tokens
    if saw_output_tokens:
        usage["output_tokens"] = output_tokens
    if tool_call_items > 0:
        usage["tool_calls"] = tool_call_items
    elif fallback_tool_items > 0:
        usage["tool_calls"] = fallback_tool_items
    elif saw_turn_completed:
        usage["tool_calls"] = 0
    return usage


def merge_usage(
    acc: Mapping[str, int | float],
    delta: Mapping[str, int | float],
) -> dict[str, int | float]:
    """Merge non-negative telemetry counters across bounded retry attempts."""
    merged: dict[str, int | float] = dict(acc)
    for key in ("input_tokens", "output_tokens", "tool_calls"):
        value = delta.get(key)
        if _is_nonneg_int(value):
            existing = merged.get(key)
            base = existing if _is_nonneg_int(existing) else 0
            merged[key] = base + value
    cost = delta.get("cost_usd")
    if _is_nonneg_number(cost):
        existing_cost = merged.get("cost_usd")
        base_cost = float(existing_cost) if _is_nonneg_number(existing_cost) else 0.0
        merged["cost_usd"] = round(base_cost + float(cost), 8)
    return merged


def execute_codex(
    *,
    codex: str,
    model: str,
    fixture: Path,
    schema_path: Path,
    output_path: Path,
    prompt: str,
    timeout: int,
) -> tuple[dict[str, Any], dict[str, int]]:
    command = [
        codex,
        "exec",
        "--json",
        "--model",
        model,
        "--cd",
        str(fixture),
        "--sandbox",
        "read-only",
        "--skip-git-repo-check",
        "--ephemeral",
        "--ignore-user-config",
        "--ignore-rules",
        "--output-schema",
        str(schema_path),
        "--output-last-message",
        str(output_path),
        prompt,
    ]
    process = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if process.returncode != 0:
        detail = process.stderr.strip() or process.stdout.strip()
        raise RuntimeError(
            f"Codex benchmark case failed ({process.returncode}): {detail}"
        )
    if not output_path.is_file():
        raise RuntimeError("Codex did not write a structured observation")
    payload = json.loads(output_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError("Codex structured observation must be an object")
    usage = parse_codex_jsonl_usage(process.stdout)
    return payload, usage


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).parent.parent)
    parser.add_argument("--model", required=True)
    parser.add_argument("--skill", required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--codex", default="codex")
    parser.add_argument(
        "--condition",
        choices=["base", "full", "compressed"],
        default="full",
    )
    parser.add_argument(
        "--context-manifest",
        type=Path,
        default=Path("benchmarks/ablation/context-manifest.yaml"),
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    root = args.root.resolve()
    fixture = within(root, args.fixture, "fixture")
    skill_path = within(
        root,
        root / "skills" / args.skill / "SKILL.md",
        "Skill",
    )
    if not fixture.is_dir():
        raise ValueError(f"Fixture is not a directory: {fixture}")
    if not skill_path.is_file():
        raise ValueError(f"Skill is missing: {skill_path}")
    context_manifest = load_context_manifest(root, args.context_manifest)
    treatment = treatment_for(
        context_manifest,
        condition=args.condition,
        skill=args.skill,
    )
    schema_path = within(
        root,
        root / "resources" / "schemas" / "benchmark-observation.schema.json",
        "observation schema",
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    schema["properties"]["observed_findings"]["items"]["properties"]["rule_id"] = {
        "type": "string",
        "enum": allowed_rule_ids(root),
    }
    codex = shutil.which(args.codex)
    if codex is None:
        raise RuntimeError(f"Codex executable is unavailable: {args.codex}")
    prompt = build_prompt(
        skill_path=skill_path,
        knowledge_root=root / "resources" / "knowledge",
        fixture=fixture,
        task=args.prompt,
        condition=args.condition,
        compact_skill_paths=resolve_treatment_paths(root, treatment, "skill_body"),
        reference_paths=resolve_treatment_paths(root, treatment, "references"),
        knowledge_paths=resolve_treatment_paths(root, treatment, "knowledge"),
        tool_description_paths=resolve_treatment_paths(
            root,
            treatment,
            "tool_descriptions",
        ),
    )
    with tempfile.TemporaryDirectory(prefix="architecture-benchmark-") as temporary:
        temporary_root = Path(temporary)
        runtime_schema_path = temporary_root / "observation.schema.json"
        runtime_schema_path.write_text(
            json.dumps(schema, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        observation: dict[str, Any] = {}
        total_usage: dict[str, int | float] = {}
        for attempt in range(2):
            output_path = temporary_root / f"observation-{attempt + 1}.json"
            observation, attempt_usage = execute_codex(
                codex=codex,
                model=args.model,
                fixture=fixture,
                schema_path=runtime_schema_path,
                output_path=output_path,
                prompt=prompt,
                timeout=args.timeout,
            )
            total_usage = merge_usage(total_usage, attempt_usage)
            validate_observation(observation, schema)
            invalid_evidence = evidence_errors(observation, fixture)
            if not invalid_evidence:
                break
            if attempt == 1:
                detail = "; ".join(invalid_evidence)
                raise RuntimeError(
                    "Codex could not produce exact fixture evidence after one "
                    f"bounded correction: {detail}"
                )
            prompt = f"""Reread the fixture and correct only the invalid evidence
in this prior observation:

{json.dumps(observation, ensure_ascii=False)}

Validation errors:
{chr(10).join(f"- {error}" for error in invalid_evidence)}

Return the complete JSON observation again. Preserve a finding only when a
fixture-relative, contiguous line range contains its excerpt byte-for-byte.
Prefer a one-line excerpt and copy leading indentation exactly.
"""
    if total_usage:
        observation["usage"] = total_usage
    print(json.dumps(observation, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
