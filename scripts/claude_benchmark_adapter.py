#!/usr/bin/env python3
"""Run one benchmark case through Claude Code with a structured observation."""

from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, TypeGuard

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from codex_benchmark_adapter import (  # noqa: E402
    CANONICAL_TRADEOFFS,
    allowed_rule_ids,
    build_prompt,
    evidence_errors,
    load_context_manifest,
    merge_usage,
    resolve_treatment_paths,
    treatment_for,
    validate_observation,
    within,
)

__all__ = [
    "CANONICAL_TRADEOFFS",
    "allowed_rule_ids",
    "build_add_dirs",
    "build_claude_command",
    "build_prompt",
    "evidence_errors",
    "execute_claude",
    "load_context_manifest",
    "main",
    "merge_usage",
    "parse_args",
    "parse_claude_stream_json",
    "resolve_treatment_paths",
    "treatment_for",
    "validate_observation",
    "within",
]


def _is_nonneg_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_nonneg_number(value: Any) -> TypeGuard[int | float]:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


def build_add_dirs(
    *,
    fixture: Path,
    condition: str,
    skill_path: Path | None = None,
    compact_skill_paths: list[Path] | None = None,
    reference_paths: list[Path] | None = None,
    knowledge_paths: list[Path] | None = None,
) -> list[Path]:
    """Return minimal unique directories Claude may read for this treatment."""
    resolved_fixture = fixture.resolve()
    if condition == "base":
        return [resolved_fixture]
    declared_files: list[Path] = []
    if condition == "full":
        if skill_path is not None:
            declared_files.append(skill_path)
        declared_files.extend(reference_paths or [])
        declared_files.extend(knowledge_paths or [])
    elif condition == "compressed":
        declared_files.extend(compact_skill_paths or [])
        declared_files.extend(reference_paths or [])
        declared_files.extend(knowledge_paths or [])
    else:
        raise ValueError(f"Unsupported benchmark condition: {condition}")
    directories: list[Path] = [resolved_fixture]
    seen: set[Path] = {resolved_fixture}
    for file_path in declared_files:
        parent = file_path.resolve().parent
        if parent not in seen:
            seen.add(parent)
            directories.append(parent)
    return directories


def _claude_cli_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Strip meta-schema keywords rejected by Claude Code's JSON Schema parser."""
    return {
        key: value for key, value in schema.items() if key not in {"$schema", "$id"}
    }


def build_claude_command(
    *,
    claude: str,
    model: str,
    schema: dict[str, Any],
    add_dirs: list[Path],
    prompt: str,
) -> list[str]:
    add_dir_args: list[str] = []
    for directory in add_dirs:
        add_dir_args.extend(["--add-dir", str(directory)])
    cli_schema = _claude_cli_schema(schema)
    return [
        claude,
        "-p",
        "--model",
        model,
        "--output-format",
        "stream-json",
        "--verbose",
        "--json-schema",
        json.dumps(cli_schema, separators=(",", ":")),
        "--no-session-persistence",
        "--restricted",
        "--strict-mcp-config",
        "--tools",
        "Read,Glob,Grep",
        "--permission-prompts",
        "none",
        *add_dir_args,
        "--",
        prompt,
    ]


def parse_claude_stream_json(
    stdout_text: str,
) -> tuple[dict[str, Any], dict[str, int | float]]:
    """Extract structured observation and real usage from Claude stream-json."""
    result_event: dict[str, Any] | None = None
    tool_calls = 0
    seen_tool_ids: set[str] = set()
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
        if event_type == "assistant":
            message = event.get("message")
            content = (
                message.get("content")
                if isinstance(message, dict)
                else event.get("content")
            )
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") != "tool_use":
                        continue
                    if block.get("name") == "StructuredOutput":
                        continue
                    tool_id = block.get("id")
                    if isinstance(tool_id, str) and tool_id:
                        if tool_id in seen_tool_ids:
                            continue
                        seen_tool_ids.add(tool_id)
                    tool_calls += 1
        elif event_type == "result":
            result_event = event

    if result_event is None:
        raise RuntimeError("Claude stream-json output did not contain a result event")
    if bool(result_event.get("is_error")):
        detail = (
            result_event.get("result")
            or result_event.get("errors")
            or result_event.get("subtype")
            or "unknown error"
        )
        raise RuntimeError(f"Claude benchmark case returned an error: {detail}")

    observation: dict[str, Any] | None = None
    structured = result_event.get("structured_output")
    if isinstance(structured, dict):
        observation = structured
    else:
        raw_result = result_event.get("result")
        if isinstance(raw_result, dict):
            observation = raw_result
        elif isinstance(raw_result, str) and raw_result.strip():
            try:
                parsed = json.loads(raw_result)
            except json.JSONDecodeError as exc:
                raise RuntimeError(
                    "Claude result did not include a structured JSON object"
                ) from exc
            if isinstance(parsed, dict):
                observation = parsed

    if observation is None:
        raise RuntimeError("Claude result did not include a structured JSON object")

    usage: dict[str, int | float] = {}
    raw_usage = result_event.get("usage")
    if isinstance(raw_usage, dict):
        input_values = [
            raw_usage.get(key)
            for key in (
                "input_tokens",
                "cache_creation_input_tokens",
                "cache_read_input_tokens",
            )
        ]
        valid_inputs = [val for val in input_values if _is_nonneg_int(val)]
        if valid_inputs:
            usage["input_tokens"] = sum(valid_inputs)
        raw_output = raw_usage.get("output_tokens")
        if _is_nonneg_int(raw_output):
            usage["output_tokens"] = raw_output

    total_cost = result_event.get("total_cost_usd")
    if _is_nonneg_number(total_cost):
        usage["cost_usd"] = round(float(total_cost), 8)
    usage["tool_calls"] = tool_calls
    return observation, usage


def execute_claude(
    *,
    claude: str,
    model: str,
    fixture: Path,
    schema: dict[str, Any],
    add_dirs: list[Path],
    prompt: str,
    timeout: int,
) -> tuple[dict[str, Any], dict[str, int | float]]:
    command = build_claude_command(
        claude=claude,
        model=model,
        schema=schema,
        add_dirs=add_dirs,
        prompt=prompt,
    )
    process = subprocess.run(
        command,
        cwd=str(fixture),
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if process.returncode != 0:
        detail = process.stderr.strip() or process.stdout.strip()
        raise RuntimeError(
            f"Claude benchmark case failed ({process.returncode}): {detail}"
        )
    return parse_claude_stream_json(process.stdout)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).parent.parent)
    parser.add_argument("--model", required=True)
    parser.add_argument("--skill", required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--claude", default="claude")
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
    claude = shutil.which(args.claude)
    if claude is None:
        raise RuntimeError(f"Claude executable is unavailable: {args.claude}")
    compact_skill_paths = resolve_treatment_paths(root, treatment, "skill_body")
    reference_paths = resolve_treatment_paths(root, treatment, "references")
    knowledge_paths = resolve_treatment_paths(root, treatment, "knowledge")
    tool_description_paths = resolve_treatment_paths(
        root,
        treatment,
        "tool_descriptions",
    )
    prompt = build_prompt(
        skill_path=skill_path,
        knowledge_root=root / "resources" / "knowledge",
        fixture=fixture,
        task=args.prompt,
        condition=args.condition,
        compact_skill_paths=compact_skill_paths,
        reference_paths=reference_paths,
        knowledge_paths=knowledge_paths,
        tool_description_paths=tool_description_paths,
    )
    add_dirs = build_add_dirs(
        fixture=fixture,
        condition=args.condition,
        skill_path=skill_path,
        compact_skill_paths=compact_skill_paths,
        reference_paths=reference_paths,
        knowledge_paths=knowledge_paths,
    )
    observation: dict[str, Any] = {}
    total_usage: dict[str, int | float] = {}
    for attempt in range(2):
        observation, attempt_usage = execute_claude(
            claude=claude,
            model=args.model,
            fixture=fixture,
            schema=schema,
            add_dirs=add_dirs,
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
                "Claude could not produce exact fixture evidence after one "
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
