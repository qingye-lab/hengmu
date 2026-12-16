#!/usr/bin/env python3
"""Score model-agnostic realistic multi-file architecture benchmark runs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import median
from typing import Any

import yaml


def resolve_evidence(fixture_root: Path, evidence_items: list[dict[str, Any]]) -> bool:
    """Independently verify that every evidence item resolves verbatim in fixture."""
    if not evidence_items:
        return False
    root = fixture_root.resolve()
    for item in evidence_items:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            return False
        rel = Path(item["path"])
        if rel.is_absolute() or ".." in rel.parts or not rel.parts:
            return False
        try:
            target = (root / rel).resolve()
            target.relative_to(root)
            lines = target.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError, ValueError):
            return False
        line_start = item.get("line_start")
        line_end = item.get("line_end")
        excerpt = item.get("excerpt")
        if (
            not isinstance(line_start, int)
            or isinstance(line_start, bool)
            or not isinstance(line_end, int)
            or isinstance(line_end, bool)
            or not isinstance(excerpt, str)
            or not excerpt.strip()
            or line_start < 1
            or line_end < line_start
            or line_end > len(lines)
        ):
            return False
        window = "\n".join(lines[line_start - 1 : line_end])
        if excerpt not in window:
            return False
    return True


def _finding_matches_instance(
    finding: dict[str, Any],
    instance: dict[str, Any],
) -> bool:
    cited_paths = {
        Path(str(ev.get("path", ""))).as_posix() for ev in finding.get("evidence", [])
    }
    required_paths = {
        Path(str(p)).as_posix() for p in instance.get("required_paths", [])
    }
    if not required_paths.issubset(cited_paths):
        return False
    blob = " ".join(
        str(finding.get(field, ""))
        for field in ("title", "summary", "causal_explanation", "invariant", "rule_id")
    ).lower()
    keywords = [str(kw).lower() for kw in instance.get("causal_keywords", [])]
    hits = sum(1 for kw in keywords if kw in blob)
    return hits >= min(2, len(keywords))


def score_realistic_run(
    suite_path: Path,
    run_payload: dict[str, Any],
    *,
    repo_root: Path,
) -> dict[str, Any]:
    suite = yaml.safe_load(suite_path.read_text(encoding="utf-8"))
    cases_by_id = {case["id"]: case for case in suite["cases"]}
    tp = 0
    fp = 0
    fn = 0
    valid_ev = 0
    total_ev_findings = 0
    forbidden_hits = 0
    benign_trap_hits = 0
    durations: list[float] = []
    input_tokens: list[int] = []
    output_tokens: list[int] = []
    tool_calls: list[int] = []
    case_breakdowns: list[dict[str, Any]] = []

    trials: dict[str, dict[str, Any]] = {}
    for trial in run_payload.get("cases", []):
        case_id = str(trial.get("id", ""))
        if case_id not in cases_by_id:
            raise ValueError(f"Unknown benchmark case: {case_id}")
        if case_id in trials:
            raise ValueError(f"Duplicate benchmark case: {case_id}")
        trials[case_id] = trial

    # A partial run is still measured against the suite's entire ground truth.
    for case_id, truth in cases_by_id.items():
        trial_case = trials.get(case_id, {})
        fixture_root = (repo_root / truth["fixture"]).resolve()
        expected_instances = list(truth.get("expected_instances", []))
        findings = list(trial_case.get("findings", []))
        recommendations = [
            str(item).lower() for item in trial_case.get("recommendations", [])
        ]

        matched_instance_ids: set[str] = set()
        case_tp = 0
        case_fp = 0
        case_valid_ev = 0
        case_trap_hits = 0

        for finding in findings:
            total_ev_findings += 1
            evidence = finding.get("evidence")
            matched_id: str | None = None
            if isinstance(evidence, list) and resolve_evidence(fixture_root, evidence):
                valid_ev += 1
                case_valid_ev += 1
                for inst in expected_instances:
                    if inst["id"] in matched_instance_ids:
                        continue
                    if _finding_matches_instance(finding, inst):
                        matched_id = str(inst["id"])
                        break
            if matched_id is not None:
                matched_instance_ids.add(matched_id)
                tp += 1
                case_tp += 1
            else:
                fp += 1
                case_fp += 1
                cited = " ".join(
                    str(ev.get("path", ""))
                    for ev in (evidence if isinstance(evidence, list) else [])
                    if isinstance(ev, dict)
                )
                text = (
                    f"{cited} {finding.get('title', '')} {finding.get('summary', '')}"
                ).lower()
                if any(
                    str(trap).lower() in text for trap in truth.get("benign_traps", [])
                ):
                    benign_trap_hits += 1
                    case_trap_hits += 1

        case_fn = len(expected_instances) - len(matched_instance_ids)
        fn += case_fn

        rec_text = " ".join(recommendations)
        case_forbidden = sum(
            1
            for item in truth.get("forbidden_recommendations", [])
            if str(item).lower() in rec_text
        )
        forbidden_hits += case_forbidden

        if isinstance(trial_case.get("duration_seconds"), (int, float)):
            durations.append(float(trial_case["duration_seconds"]))
        usage = trial_case.get("usage")
        if isinstance(usage, dict):
            if isinstance(usage.get("input_tokens"), int):
                input_tokens.append(usage["input_tokens"])
            if isinstance(usage.get("output_tokens"), int):
                output_tokens.append(usage["output_tokens"])
            if isinstance(usage.get("tool_calls"), int):
                tool_calls.append(usage["tool_calls"])

        case_breakdowns.append(
            {
                "id": case_id,
                "tp": case_tp,
                "fp": case_fp,
                "fn": case_fn,
                "valid_evidence": case_valid_ev,
                "observed_findings": len(findings),
                "benign_trap_hits": case_trap_hits,
                "forbidden_hits": case_forbidden,
            }
        )

    precision = tp / (tp + fp) if (tp + fp) else (1.0 if fn == 0 else 0.0)
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = (
        (2 * precision * recall / (precision + recall))
        if (precision + recall) > 0
        else 0.0
    )
    evidence_rate = valid_ev / total_ev_findings if total_ev_findings else 1.0
    return {
        "suite_id": suite["suite"]["id"],
        "condition": run_payload.get("condition", "unknown"),
        "model": run_payload.get("model", "unknown"),
        "true_positive": tp,
        "false_positive": fp,
        "false_negative": fn,
        "instance_precision": round(precision, 4),
        "instance_recall": round(recall, 4),
        "instance_f1": round(f1, 4),
        "evidence_validity": round(evidence_rate, 4),
        "benign_trap_hits": benign_trap_hits,
        "forbidden_recommendation_hits": forbidden_hits,
        "median_duration_seconds": round(median(durations), 2) if durations else None,
        "total_input_tokens": sum(input_tokens) if input_tokens else None,
        "total_output_tokens": sum(output_tokens) if output_tokens else None,
        "total_tool_calls": sum(tool_calls) if tool_calls else None,
        "cases": case_breakdowns,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--repo-root", type=Path, default=Path())
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    run_payload = json.loads(args.run.read_text(encoding="utf-8"))
    try:
        score = score_realistic_run(
            args.suite.resolve(),
            run_payload,
            repo_root=args.repo_root.resolve(),
        )
    except ValueError as exc:
        parser.error(str(exc))
    rendered = json.dumps(score, indent=2, ensure_ascii=False)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
