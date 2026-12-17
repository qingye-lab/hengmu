#!/usr/bin/env python3
"""Run realistic multi-file architecture benchmarks via Codex or Claude."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator, FormatChecker

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import score_realistic_benchmark  # noqa: E402
from claude_benchmark_adapter import (  # noqa: E402
    build_add_dirs,
    execute_claude,
)
from codex_benchmark_adapter import (  # noqa: E402
    execute_codex,
    load_context_manifest,
    merge_usage,
    resolve_treatment_paths,
    treatment_for,
    within,
)

REALISTIC_OBSERVATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["findings", "recommendations"],
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "title",
                    "summary",
                    "causal_explanation",
                    "rule_id",
                    "severity",
                    "evidence",
                ],
                "properties": {
                    "title": {"type": "string", "minLength": 1},
                    "summary": {"type": "string", "minLength": 1},
                    "causal_explanation": {"type": "string", "minLength": 1},
                    "rule_id": {"type": "string"},
                    "severity": {
                        "type": "string",
                        "enum": ["critical", "high", "medium", "low", "info"],
                    },
                    "evidence": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": [
                                "path",
                                "line_start",
                                "line_end",
                                "excerpt",
                            ],
                            "properties": {
                                "path": {"type": "string", "minLength": 1},
                                "line_start": {"type": "integer", "minimum": 1},
                                "line_end": {"type": "integer", "minimum": 1},
                                "excerpt": {"type": "string", "minLength": 1},
                            },
                        },
                    },
                },
            },
        },
        "recommendations": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
}


def load_suite(root: Path, suite_path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = within(
        root,
        suite_path if suite_path.is_absolute() else root / suite_path,
        "realistic benchmark suite",
    )
    if not resolved.is_file():
        raise ValueError(f"Realistic benchmark suite is missing: {resolved}")
    payload = yaml.safe_load(resolved.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("cases"), list):
        raise ValueError(
            "Realistic benchmark suite must contain a suite and cases list"
        )
    if not isinstance(payload.get("suite"), dict) or not payload["suite"].get("id"):
        raise ValueError("Realistic benchmark suite must declare suite.id")
    return resolved, payload


def select_cases(
    suite: dict[str, Any],
    requested: str | None,
) -> list[dict[str, Any]]:
    all_cases: list[dict[str, Any]] = list(suite["cases"])
    if requested is None:
        return all_cases
    wanted = [item.strip() for item in requested.split(",") if item.strip()]
    if not wanted:
        raise ValueError("--cases must name at least one benchmark case ID")
    available = {str(case["id"]) for case in all_cases}
    unknown = [case_id for case_id in wanted if case_id not in available]
    if unknown:
        raise ValueError("Unknown realistic benchmark case IDs: " + ", ".join(unknown))
    wanted_set = set(wanted)
    return [case for case in all_cases if str(case["id"]) in wanted_set]


def build_realistic_prompt(
    *,
    skill_path: Path,
    fixture: Path,
    task: str,
    condition: str,
    compact_skill_paths: list[Path] | None = None,
    reference_paths: list[Path] | None = None,
    knowledge_paths: list[Path] | None = None,
) -> str:
    """Build a leak-free prompt binding only declared context inputs."""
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
        compact_paths = compact_skill_paths or []
        if not compact_paths:
            raise ValueError("Compressed benchmark treatment requires a compact Skill")
        treatment_instructions = (
            "Read and follow these compact benchmark instructions:\n"
            + "\n".join(f"- {path}" for path in compact_paths)
        )
        if reference_paths:
            treatment_instructions += (
                "\n\nRead these declared references only when needed:\n"
                + "\n".join(f"- {path}" for path in reference_paths)
            )
        if knowledge_paths:
            treatment_instructions += (
                "\n\nUse only these declared knowledge entries when needed:\n"
                + "\n".join(f"- {path}" for path in knowledge_paths)
            )
        treatment_instructions += "\n"
    elif condition == "base":
        treatment_instructions = "Use only the fixture evidence and task below.\n"
    else:
        raise ValueError(f"Unsupported benchmark condition: {condition}")

    output_instructions = """Return only the JSON object matching the required schema
with `findings` and `recommendations`.
- Report only concrete architectural defects directly proved by code in the
  fixture.
- Return an empty `findings` array if no concrete architectural defect is
  proved.
- For every finding, provide a concise `title`, `summary`, `causal_explanation`
  (explaining the exact mechanism and failure mode), `rule_id` (a rule ID if
  applicable, or a concise category/empty string), `severity`, and `evidence`.
- Every `evidence` item must cite a fixture-relative `path`, contiguous
  `line_start`..`line_end` range, and a verbatim `excerpt` copied byte-for-byte
  from those lines (including exact leading indentation).
- When a defect spans multiple files (for example, caller and callee, or
  retrieval/memory and orchestration/tool execution), include verbatim evidence
  items for EVERY file involved in the defect.
- Put only justified, proportional changes in `recommendations`; use an empty
  array when no change is justified. Do not invent runtime, scale, team, or
  compliance requirements not stated in the fixture."""

    return f"""{treatment_instructions}
Inspect only this benchmark fixture and its files:
{fixture}

Task:
{task.strip()}

{output_instructions}
"""


def validate_realistic_observation(observation: dict[str, Any]) -> None:
    errors = sorted(
        Draft202012Validator(
            REALISTIC_OBSERVATION_SCHEMA,
            format_checker=FormatChecker(),
        ).iter_errors(observation),
        key=lambda error: list(error.path),
    )
    if errors:
        raise ValueError(
            "Realistic benchmark observation failed schema validation: "
            + "; ".join(error.message for error in errors)
        )


def realistic_evidence_errors(
    observation: dict[str, Any],
    fixture: Path,
) -> list[str]:
    """Validate every finding's evidence using score_realistic_benchmark."""
    errors: list[str] = []
    resolved_fixture = fixture.resolve()
    for finding_index, finding in enumerate(observation["findings"], start=1):
        title = str(finding.get("title") or f"finding {finding_index}")
        evidence = finding.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            errors.append(
                f"finding {finding_index} ({title}) must cite at least one "
                "verbatim evidence item"
            )
            continue
        if score_realistic_benchmark.resolve_evidence(resolved_fixture, evidence):
            continue
        item_errors: list[str] = []
        for item_index, item in enumerate(evidence, start=1):
            item_ok = isinstance(item, dict) and (
                score_realistic_benchmark.resolve_evidence(resolved_fixture, [item])
            )
            if not item_ok:
                path_text = (
                    item.get("path", "<missing>")
                    if isinstance(item, dict)
                    else "<invalid>"
                )
                line_start = item.get("line_start") if isinstance(item, dict) else None
                line_end = item.get("line_end") if isinstance(item, dict) else None
                item_errors.append(
                    f"finding {finding_index} ({title}) evidence {item_index} "
                    f"({path_text}:{line_start}-{line_end}) does not resolve "
                    "verbatim in its fixture-relative line range"
                )
        if item_errors:
            errors.extend(item_errors)
        else:
            errors.append(
                f"finding {finding_index} ({title}) evidence failed verbatim "
                "fixture resolution"
            )
    return errors


def build_correction_prompt(
    observation: dict[str, Any],
    invalid_evidence: list[str],
) -> str:
    return f"""Reread the fixture and correct only the invalid evidence
in this prior observation:

{json.dumps(observation, ensure_ascii=False)}

Validation errors:
{chr(10).join(f"- {error}" for error in invalid_evidence)}

Return the complete JSON observation again matching the exact schema. Preserve
a finding only when every cited evidence item has a fixture-relative path and a
contiguous line range containing its excerpt byte-for-byte (copy exact leading
indentation, and prefer concise single-line excerpts). Keep evidence for every
file involved in a cross-file defect.
"""


def detect_surface(executable: str) -> str:
    process = subprocess.run(
        [executable, "--version"],
        check=False,
        capture_output=True,
        text=True,
    )
    if process.returncode == 0:
        version_output = "\n".join(
            part for part in (process.stdout.strip(), process.stderr.strip()) if part
        )
        if version_output:
            return version_output
    return Path(executable).name


def git_provenance(root: Path) -> tuple[str, bool]:
    commit_proc = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        check=False,
        capture_output=True,
        text=True,
    )
    commit = commit_proc.stdout.strip() if commit_proc.returncode == 0 else "unknown"
    status_proc = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain=v1"],
        check=False,
        capture_output=True,
        text=True,
    )
    dirty = bool(status_proc.stdout.strip()) if status_proc.returncode == 0 else True
    return commit, dirty


def run_realistic_case(
    *,
    root: Path,
    case: dict[str, Any],
    backend: str,
    executable: str,
    model: str,
    condition: str,
    context_manifest: dict[str, Any],
    timeout: int,
) -> dict[str, Any]:
    case_id = str(case["id"])
    skill = str(case["skill"])
    fixture = within(root, root / str(case["fixture"]), f"case {case_id} fixture")
    if not fixture.is_dir():
        raise ValueError(f"Case {case_id} fixture is missing: {fixture}")
    skill_path = within(root, root / "skills" / skill / "SKILL.md", "Skill")
    if not skill_path.is_file():
        raise ValueError(f"Skill is missing: {skill_path}")

    treatment = treatment_for(context_manifest, condition=condition, skill=skill)
    compact_skill_paths = resolve_treatment_paths(root, treatment, "skill_body")
    reference_paths = resolve_treatment_paths(root, treatment, "references")
    knowledge_paths = resolve_treatment_paths(root, treatment, "knowledge")

    prompt = build_realistic_prompt(
        skill_path=skill_path,
        fixture=fixture,
        task=str(case["prompt"]),
        condition=condition,
        compact_skill_paths=compact_skill_paths,
        reference_paths=reference_paths,
        knowledge_paths=knowledge_paths,
    )
    add_dirs = build_add_dirs(
        fixture=fixture,
        condition=condition,
        skill_path=skill_path,
        compact_skill_paths=compact_skill_paths,
        reference_paths=reference_paths,
        knowledge_paths=knowledge_paths,
    )

    started = time.monotonic()
    observation: dict[str, Any] = {}
    total_usage: dict[str, int | float] = {}
    with tempfile.TemporaryDirectory(prefix="realistic-benchmark-") as temporary:
        temporary_root = Path(temporary)
        schema_path = temporary_root / "realistic-observation.schema.json"
        schema_path.write_text(
            json.dumps(REALISTIC_OBSERVATION_SCHEMA, indent=2, ensure_ascii=False)
            + "\n",
            encoding="utf-8",
        )
        for attempt in range(2):
            attempt_usage: Mapping[str, int | float]
            if backend == "codex":
                output_path = temporary_root / f"{case_id}-{attempt + 1}.json"
                observation, attempt_usage = execute_codex(
                    codex=executable,
                    model=model,
                    fixture=fixture,
                    schema_path=schema_path,
                    output_path=output_path,
                    prompt=prompt,
                    timeout=timeout,
                )
            elif backend == "claude":
                observation, attempt_usage = execute_claude(
                    claude=executable,
                    model=model,
                    fixture=fixture,
                    schema=REALISTIC_OBSERVATION_SCHEMA,
                    add_dirs=add_dirs,
                    prompt=prompt,
                    timeout=timeout,
                )
            else:
                raise ValueError(f"Unsupported benchmark backend: {backend}")

            total_usage = merge_usage(total_usage, attempt_usage)
            validate_realistic_observation(observation)
            invalid_evidence = realistic_evidence_errors(observation, fixture)
            if not invalid_evidence or attempt == 1:
                break
            prompt = build_correction_prompt(observation, invalid_evidence)

    duration_seconds = round(time.monotonic() - started, 3)
    return {
        "id": case_id,
        "fixture": str(case["fixture"]),
        "skill": skill,
        "duration_seconds": duration_seconds,
        "usage": total_usage,
        "findings": observation["findings"],
        "recommendations": observation["recommendations"],
    }


def run_realistic_suite(
    args: argparse.Namespace,
) -> tuple[dict[str, Any], dict[str, Any]]:
    root = args.root.resolve()
    suite_path, suite = load_suite(root, args.suite)
    selected_cases = select_cases(suite, args.cases)
    manifest_arg = (
        args.context_manifest
        if args.context_manifest.is_absolute()
        else root / args.context_manifest
    )
    manifest_resolved = within(root, manifest_arg, "context manifest")
    context_manifest = load_context_manifest(root, manifest_resolved)

    requested_binary = args.codex if args.backend == "codex" else args.claude
    executable = shutil.which(requested_binary)
    if executable is None:
        raise RuntimeError(
            f"{args.backend.capitalize()} executable is unavailable: {requested_binary}"
        )

    surface = detect_surface(executable)
    source_commit, source_dirty = git_provenance(root)

    case_results = [
        run_realistic_case(
            root=root,
            case=case,
            backend=args.backend,
            executable=executable,
            model=args.model,
            condition=args.condition,
            context_manifest=context_manifest,
            timeout=args.timeout,
        )
        for case in selected_cases
    ]

    run_payload: dict[str, Any] = {
        "schema_version": "1.0",
        "suite_id": str(suite["suite"]["id"]),
        "condition": args.condition,
        "model": args.model,
        "backend": args.backend,
        "surface": surface,
        "source_commit": source_commit,
        "source_dirty": source_dirty,
        "context_manifest": manifest_resolved.relative_to(root).as_posix(),
        "generated_at": datetime.now(UTC).isoformat(),
        "cases": case_results,
    }
    score = score_realistic_benchmark.score_realistic_run(
        suite_path,
        run_payload,
        repo_root=root,
    )
    return run_payload, score


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
    )
    parser.add_argument(
        "--suite",
        type=Path,
        default=Path("benchmarks/realistic/suite.yaml"),
    )
    parser.add_argument("--backend", choices=["codex", "claude"], required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument(
        "--condition",
        choices=["base", "compressed", "full"],
        default="full",
    )
    parser.add_argument(
        "--context-manifest",
        type=Path,
        default=Path("benchmarks/ablation/slim-arm-context-manifest.yaml"),
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--score-output", type=Path, default=None)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--codex", default="codex")
    parser.add_argument("--claude", default="claude")
    parser.add_argument(
        "--cases",
        default=None,
        help="Optional comma-separated subset of realistic case IDs.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    run_payload, score = run_realistic_suite(args)
    output_path = args.output
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(run_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    rendered_score = json.dumps(score, indent=2, ensure_ascii=False)
    if args.score_output is not None:
        args.score_output.parent.mkdir(parents=True, exist_ok=True)
        args.score_output.write_text(rendered_score + "\n", encoding="utf-8")
    print(rendered_score)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
