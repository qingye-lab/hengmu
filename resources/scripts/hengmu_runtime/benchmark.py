"""Behavior benchmark provenance, context-budget, and deterministic scoring."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator
from knowledge_model import KnowledgeError, validate_knowledge_tree

from hengmu_runtime.foundation import (
    BENCHMARK_TREATMENT_CONDITIONS,
    KNOWLEDGE_ROOT,
    SCHEMA_ROOT,
    ArchitectureError,
    _validate_file,
    canonical_sha256,
    file_sha256,
    git_blob_bytes,
    git_output,
    git_tree_bytes,
    git_tree_manifest,
    load_yaml_text,
    require_within_root,
    sha256_bytes,
)


def benchmark_evidence_valid(fixture: Path, evidence: list[dict[str, Any]]) -> bool:
    if not evidence:
        return False
    fixture = fixture.resolve()
    for record in evidence:
        relative = Path(record["path"])
        if relative.is_absolute() or ".." in relative.parts:
            return False
        source = (fixture / relative).resolve()
        try:
            source.relative_to(fixture)
            lines = source.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError, ValueError):
            return False
        line_start = record["line_start"]
        line_end = record["line_end"]
        if line_end < line_start or line_end > len(lines):
            return False
        selected = "\n".join(lines[line_start - 1 : line_end])
        if record["excerpt"] not in selected:
            return False
    return True


def benchmark_context_text_parts(value: str, path: str) -> tuple[str, str]:
    if not path.endswith(".md") or not value.startswith("---\n"):
        return "", value
    closing = value.find("\n---\n", 4)
    if closing == -1:
        return "", value
    closing += len("\n---\n")
    return value[:closing], value[closing:]


def benchmark_context_treatment_map(
    context_manifest: dict[str, Any],
) -> dict[tuple[str, str], dict[str, Any]]:
    treatments: dict[tuple[str, str], dict[str, Any]] = {}
    for treatment in context_manifest["treatments"]:
        key = (treatment["condition"], treatment["skill"])
        if key in treatments:
            raise ArchitectureError(
                "Benchmark context manifest repeats treatment " + "/".join(key)
            )
        treatments[key] = treatment
    return treatments


def validate_benchmark_ablation_contract(
    context_manifest: dict[str, Any],
    *,
    skills: set[str],
) -> dict[tuple[str, str], dict[str, Any]]:
    """Require an unambiguous, comparable A/B/C treatment for every Skill."""
    treatments = benchmark_context_treatment_map(context_manifest)
    expected = {
        (condition, skill)
        for condition in BENCHMARK_TREATMENT_CONDITIONS
        for skill in skills
    }
    if set(treatments) != expected:
        raise ArchitectureError(
            "Benchmark context manifest must declare exactly one "
            "Base/Full/Compressed treatment for every benchmark Skill"
        )
    for skill in sorted(skills):
        base = treatments[("base", skill)]
        if base["knowledge_basis"] != "none" or any(
            base[field]
            for field in ("skill_metadata", "skill_body", "references", "knowledge")
        ):
            raise ArchitectureError(
                f"Benchmark Base treatment for {skill} must not load Skill, "
                "reference, or Knowledge content"
            )
        full = treatments[("full", skill)]
        compressed = treatments[("compressed", skill)]
        if (
            full["knowledge_basis"] != "workflow-required"
            or compressed["knowledge_basis"] != "workflow-required"
        ):
            raise ArchitectureError(
                f"Benchmark Full and Compressed treatments for {skill} must "
                "declare workflow-required Knowledge"
            )
        if full["knowledge"] != compressed["knowledge"]:
            raise ArchitectureError(
                f"Benchmark Full and Compressed treatments for {skill} must "
                "use identical Knowledge inputs"
            )
    return treatments


def validate_benchmark_context_budget(
    *,
    root: Path,
    commit: str,
    observed: dict[str, Any],
    provenance_inputs: list[dict[str, Any]],
) -> dict[str, Any]:
    """Verify a declared context proxy without interpreting it as token usage."""
    benchmark = observed["benchmark"]
    budget = benchmark["context_budget"]
    if budget["condition"] != benchmark["condition"]:
        raise ArchitectureError("Benchmark context condition does not match benchmark")
    by_role = {item["role"]: item for item in provenance_inputs}
    manifest_input = by_role.get("context-manifest")
    schema_input = by_role.get("benchmark-context-schema")
    if manifest_input is None or schema_input is None:
        raise ArchitectureError("Benchmark context proxy lacks manifest provenance")
    if (
        budget["manifest_path"] != manifest_input["path"]
        or budget["manifest_sha256"] != manifest_input["sha256"]
    ):
        raise ArchitectureError("Benchmark context manifest binding does not match")
    try:
        context_schema = json.loads(
            git_blob_bytes(root, commit, schema_input["path"]).decode("utf-8")
        )
        context_manifest = load_yaml_text(
            git_blob_bytes(root, commit, manifest_input["path"]).decode("utf-8")
        )
    except (UnicodeDecodeError, json.JSONDecodeError, yaml.YAMLError) as exc:
        raise ArchitectureError(
            "Benchmark context manifest or schema is invalid"
        ) from exc
    if not isinstance(context_manifest, dict):
        raise ArchitectureError("Benchmark context manifest must be a mapping")
    errors = sorted(
        Draft202012Validator(context_schema).iter_errors(context_manifest),
        key=lambda error: list(error.path),
    )
    if errors:
        raise ArchitectureError(
            "Benchmark context manifest fails its schema: " + errors[0].message
        )
    expected_by_role: dict[str, set[str]] = {
        "skill-metadata": set(),
        "skill-body": set(),
        "references": set(),
        "knowledge": set(),
        "tool-descriptions": set(),
        "artifact-input": set(),
    }
    treatments = validate_benchmark_ablation_contract(
        context_manifest,
        skills={str(case["skill"]) for case in observed["cases"]},
    )
    for case in observed["cases"]:
        key = (benchmark["condition"], case["skill"])
        treatment = treatments.get(key)
        if treatment is None:
            raise ArchitectureError(
                "Benchmark context manifest lacks treatment " + "/".join(key)
            )
        for source_key, target_key in (
            ("skill_metadata", "skill-metadata"),
            ("skill_body", "skill-body"),
            ("references", "references"),
            ("knowledge", "knowledge"),
            ("tool_descriptions", "tool-descriptions"),
        ):
            expected_by_role[target_key].update(treatment[source_key])
        if "$fixture-tree" in treatment["artifact_inputs"]:
            expected_by_role["artifact-input"].add(case["fixture"])
    actual_by_role: dict[str, set[str]] = {role: set() for role in expected_by_role}
    totals = {
        "skill_metadata_chars": 0,
        "skill_body_chars": 0,
        "reference_chars": 0,
        "knowledge_chars": 0,
        "tool_description_chars": 0,
        "artifact_input_bytes": 0,
    }
    total_by_role = {
        "skill-metadata": "skill_metadata_chars",
        "skill-body": "skill_body_chars",
        "references": "reference_chars",
        "knowledge": "knowledge_chars",
        "tool-descriptions": "tool_description_chars",
    }
    seen: set[tuple[str, str]] = set()
    for record in budget["inputs"]:
        role = record["role"]
        key = (role, record["path"])
        if key in seen:
            raise ArchitectureError(
                "Benchmark context proxy repeats input " + "/".join(key)
            )
        seen.add(key)
        if role not in expected_by_role:
            raise ArchitectureError(f"Benchmark context proxy has unknown role: {role}")
        actual_by_role[role].add(record["path"])
        if role == "artifact-input":
            digest, file_count = git_tree_manifest(root, commit, record["path"])
            byte_count = git_tree_bytes(root, commit, record["path"])
            if (
                record["sha256"] != digest
                or record.get("file_count") != file_count
                or record.get("bytes") != byte_count
            ):
                raise ArchitectureError(
                    f"Benchmark context artifact input is stale: {record['path']}"
                )
            totals["artifact_input_bytes"] += byte_count
            continue
        try:
            text = git_blob_bytes(root, commit, record["path"]).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ArchitectureError(
                f"Benchmark context input is not UTF-8: {record['path']}"
            ) from exc
        if sha256_bytes(text.encode("utf-8")) != record["sha256"]:
            raise ArchitectureError(
                f"Benchmark context input hash mismatch: {record['path']}"
            )
        metadata, body = benchmark_context_text_parts(text, record["path"])
        characters = (
            len(metadata)
            if role == "skill-metadata"
            else len(body)
            if role == "skill-body"
            else len(text)
        )
        if record.get("characters") != characters:
            raise ArchitectureError(
                f"Benchmark context input character count is stale: {record['path']}"
            )
        totals[total_by_role[role]] += characters
    if actual_by_role != expected_by_role:
        raise ArchitectureError(
            "Benchmark context proxy inputs do not match the declared treatment"
        )
    for field, actual in totals.items():
        if budget[field] != actual:
            raise ArchitectureError(f"Benchmark context proxy total is stale: {field}")
    return {
        "metric_kind": budget["metric_kind"],
        "condition": budget["condition"],
        "scope": budget["scope"],
        "character_unit": budget["character_unit"],
        **totals,
    }


def validate_benchmark_provenance(
    *,
    root: Path,
    run_path: Path,
    observed: dict[str, Any],
    runtime_verification: str = "strict",
    artifact_commit: str | None = None,
) -> dict[str, Any] | None:
    if observed["schema_version"] not in {"1.3", "1.4", "1.5"}:
        return None
    extended_provenance = observed["schema_version"] in {"1.4", "1.5"}
    provenance = observed["benchmark"]["provenance"]
    source = provenance["source"]
    commit = source["commit"]
    git_output(root, "cat-file", "-e", f"{commit}^{{commit}}")
    archive_binding: dict[str, Any] | None = None
    if runtime_verification == "archived":
        if artifact_commit is None:
            raise ArchitectureError(
                "Archived runtime verification requires --artifact-commit"
            )
        git_output(root, "cat-file", "-e", f"{artifact_commit}^{{commit}}")
        try:
            relative_run = run_path.resolve().relative_to(root)
        except ValueError as exc:
            raise ArchitectureError(
                "Archived benchmark run must be inside the repository"
            ) from exc
        archived_run = git_blob_bytes(root, artifact_commit, relative_run.as_posix())
        if archived_run != run_path.read_bytes():
            raise ArchitectureError(
                "Benchmark run does not match the archived Git artifact"
            )
        archive_binding = {
            "commit": artifact_commit,
            "run_path": relative_run.as_posix(),
            "run_blob_sha": git_output(
                root,
                "rev-parse",
                f"{artifact_commit}:{relative_run.as_posix()}",
            ),
        }
    if source["dirty"]:
        raise ArchitectureError(
            "Benchmark release evidence must originate from clean relevant inputs"
        )

    required_roles = {
        "ground-truth",
        "benchmark-schema",
        "observation-schema",
        "dependency-lock",
        "knowledge-manifest",
    }
    if extended_provenance:
        required_roles.add("plugin-manifest")
    if observed["schema_version"] == "1.5":
        required_roles.update({"context-manifest", "benchmark-context-schema"})
    inputs = provenance["inputs"]
    roles = [item["role"] for item in inputs]
    if len(roles) != len(set(roles)):
        raise ArchitectureError("Benchmark provenance has duplicate input roles")
    if not required_roles.issubset(roles):
        missing = ", ".join(sorted(required_roles - set(roles)))
        raise ArchitectureError(f"Benchmark provenance is missing inputs: {missing}")
    for item in inputs:
        actual = sha256_bytes(git_blob_bytes(root, commit, item["path"]))
        if actual != item["sha256"]:
            raise ArchitectureError(
                f"Benchmark provenance input hash mismatch: {item['path']}"
            )
    if extended_provenance:
        manifest_item = next(
            item for item in inputs if item["role"] == "plugin-manifest"
        )
        try:
            manifest = json.loads(
                git_blob_bytes(root, commit, manifest_item["path"]).decode("utf-8")
            )
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ArchitectureError(
                "Benchmark provenance plugin manifest is invalid"
            ) from exc
        if manifest.get("version") != observed["benchmark"]["skill_version"]:
            raise ArchitectureError(
                "Benchmark Skill version does not match the source plugin manifest"
            )
        if provenance["model_request"] != observed["benchmark"]["model"]:
            raise ArchitectureError(
                "Benchmark model request does not match benchmark.model"
            )
        command_template = provenance["command_template"]
        if canonical_sha256(command_template) != provenance["command_template_sha256"]:
            raise ArchitectureError("Benchmark command template hash mismatch")
        if observed["schema_version"] == "1.5" and (
            not any("{condition}" in argument for argument in command_template)
            or not any(
                "{context_manifest}" in argument for argument in command_template
            )
        ):
            raise ArchitectureError(
                "Benchmark 1.5 command template must bind condition and "
                "context manifest"
            )

        runtimes = provenance["runtime_executables"]
        runtime_ids = [item["id"] for item in runtimes]
        if len(runtime_ids) != len(set(runtime_ids)):
            raise ArchitectureError("Benchmark provenance has duplicate runtime IDs")
        runtime_roles = {item["role"] for item in runtimes}
        if runtime_roles != {"command", "model"}:
            raise ArchitectureError(
                "Benchmark provenance requires command and model runtimes"
            )
        runtime_checks = []
        for runtime in runtimes:
            if (
                sha256_bytes(runtime["version_output"].encode("utf-8"))
                != runtime["version_output_sha256"]
            ):
                raise ArchitectureError(
                    f"Benchmark recorded runtime version hash mismatch: {runtime['id']}"
                )
            resolved_value = shutil.which(runtime["requested"])
            if resolved_value is None:
                runtime_checks.append(
                    {
                        "id": runtime["id"],
                        "current_host_match": False,
                        "reason": "unavailable",
                    }
                )
                continue
            resolved = Path(resolved_value).resolve()
            executable_match = (
                resolved.name == runtime["resolved_name"]
                and sha256_bytes(str(resolved).encode("utf-8"))
                == runtime["resolved_path_sha256"]
                and file_sha256(resolved) == runtime["executable_sha256"]
            )
            process = subprocess.run(
                [str(resolved), *runtime["version_arguments"]],
                check=False,
                capture_output=True,
                text=True,
            )
            version_output = "\n".join(
                part
                for part in (process.stdout.strip(), process.stderr.strip())
                if part
            )
            version_match = (
                process.returncode == 0
                and version_output == runtime["version_output"]
                and sha256_bytes(version_output.encode("utf-8"))
                == runtime["version_output_sha256"]
            )
            current_host_match = executable_match and version_match
            reason = (
                "matched"
                if current_host_match
                else (
                    "executable-mismatch"
                    if not executable_match
                    else "version-mismatch"
                )
            )
            runtime_checks.append(
                {
                    "id": runtime["id"],
                    "current_host_match": current_host_match,
                    "reason": reason,
                }
            )
        runtime_mismatches = [
            item for item in runtime_checks if not item["current_host_match"]
        ]
        if runtime_mismatches and runtime_verification == "strict":
            first = runtime_mismatches[0]
            if first["reason"] == "unavailable":
                raise ArchitectureError(
                    f"Benchmark runtime executable is unavailable: {first['id']}"
                )
            label = (
                "executable" if first["reason"] == "executable-mismatch" else "version"
            )
            raise ArchitectureError(
                f"Benchmark runtime {label} mismatch: {first['id']}"
            )
        model_versions = {
            item["version_output"] for item in runtimes if item["role"] == "model"
        }
        if observed["benchmark"]["surface"] not in model_versions:
            raise ArchitectureError(
                "Benchmark surface does not match a model runtime version"
            )
    context_budget = None
    if observed["schema_version"] == "1.5":
        context_budget = validate_benchmark_context_budget(
            root=root,
            commit=commit,
            observed=observed,
            provenance_inputs=inputs,
        )

    tools = provenance["tools"]
    tool_ids = [item["id"] for item in tools]
    if len(tool_ids) != len(set(tool_ids)):
        raise ArchitectureError("Benchmark provenance has duplicate tool IDs")
    if "benchmark-runner" not in tool_ids:
        raise ArchitectureError("Benchmark provenance is missing benchmark-runner")
    allowed_adapter_paths = {
        "codex-benchmark-adapter": "scripts/codex_benchmark_adapter.py",
        "claude-benchmark-adapter": "scripts/claude_benchmark_adapter.py",
    }
    adapter_tools = [
        item for item in tools if item["id"] in allowed_adapter_paths
    ]
    if not adapter_tools:
        raise ArchitectureError(
            "Benchmark provenance is missing a recognized benchmark adapter "
            "(codex-benchmark-adapter or claude-benchmark-adapter)"
        )
    for item in adapter_tools:
        expected_path = allowed_adapter_paths[item["id"]]
        if item["path"] != expected_path:
            raise ArchitectureError(
                f"Benchmark provenance adapter path mismatch for {item['id']}: "
                f"{item['path']}"
            )
    for item in tools:
        actual = sha256_bytes(git_blob_bytes(root, commit, item["path"]))
        if actual != item["sha256"]:
            raise ArchitectureError(
                f"Benchmark provenance tool hash mismatch: {item['path']}"
            )

    fixture_records = provenance["fixtures"]
    fixture_ids = [item["case_id"] for item in fixture_records]
    case_ids = [item["id"] for item in observed["cases"]]
    if len(fixture_ids) != len(set(fixture_ids)) or set(fixture_ids) != set(case_ids):
        raise ArchitectureError(
            "Benchmark provenance fixtures do not match benchmark cases"
        )
    for item in fixture_records:
        digest, file_count = git_tree_manifest(root, commit, item["path"])
        if digest != item["sha256"] or file_count != item["file_count"]:
            raise ArchitectureError(
                f"Benchmark provenance fixture hash mismatch: {item['case_id']}"
            )

    log = provenance["execution_log"]
    relative_log = Path(log["path"])
    if relative_log.is_absolute() or ".." in relative_log.parts:
        raise ArchitectureError("Benchmark execution log path must be run-relative")
    log_path = require_within_root(
        run_path.parent,
        run_path.parent / relative_log,
        "benchmark execution log",
    )
    if file_sha256(log_path) != log["sha256"]:
        raise ArchitectureError("Benchmark execution log hash mismatch")
    if archive_binding is not None:
        if artifact_commit is None:
            raise ArchitectureError(
                "Archived benchmark verification requires an artifact commit"
            )
        relative_log_path = log_path.resolve().relative_to(root)
        archived_log = git_blob_bytes(
            root,
            artifact_commit,
            relative_log_path.as_posix(),
        )
        if archived_log != log_path.read_bytes():
            raise ArchitectureError(
                "Benchmark execution log does not match the archived Git artifact"
            )
        archive_binding["execution_log_path"] = relative_log_path.as_posix()
        archive_binding["execution_log_blob_sha"] = git_output(
            root,
            "rev-parse",
            f"{artifact_commit}:{relative_log_path.as_posix()}",
        )
    lines = log_path.read_text(encoding="utf-8").splitlines()
    if len(lines) != log["records"]:
        raise ArchitectureError("Benchmark execution log record count mismatch")

    records: dict[tuple[str, int], tuple[dict[str, Any], str]] = {}
    for line in lines:
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ArchitectureError(
                f"Benchmark execution log is invalid JSONL: {exc}"
            ) from exc
        key = (record.get("case_id"), record.get("trial_index"))
        if key in records:
            raise ArchitectureError(
                f"Benchmark execution log has duplicate record: {key}"
            )
        records[key] = (record, sha256_bytes(line.encode("utf-8")))

    expected_records = sum(len(case.get("trials", [])) for case in observed["cases"])
    if expected_records != len(records):
        raise ArchitectureError(
            "Benchmark execution log does not cover every preserved trial"
        )
    for case in observed["cases"]:
        for trial in case["trials"]:
            key = (case["id"], trial["index"])
            if key not in records:
                raise ArchitectureError(
                    f"Benchmark execution log is missing {case['id']} trial "
                    f"{trial['index']}"
                )
            record, record_sha256 = records[key]
            execution = trial["execution"]
            if record_sha256 != execution["log_record_sha256"]:
                raise ArchitectureError(
                    f"Benchmark log record hash mismatch: {case['id']} trial "
                    f"{trial['index']}"
                )
            for field in (
                "exit_code",
                "command_sha256",
                "stdout_sha256",
                "stderr_sha256",
            ):
                if record.get(field) != execution[field]:
                    raise ArchitectureError(
                        f"Benchmark execution {field} mismatch: {case['id']} "
                        f"trial {trial['index']}"
                    )
            if extended_provenance:
                command = record.get("command")
                if command != execution["command"]:
                    raise ArchitectureError(
                        f"Benchmark execution command mismatch: {case['id']} "
                        f"trial {trial['index']}"
                    )
                if canonical_sha256(command) != execution["command_sha256"]:
                    raise ArchitectureError(
                        f"Benchmark execution command hash mismatch: {case['id']} "
                        f"trial {trial['index']}"
                    )
                if observed["schema_version"] == "1.5":
                    if not any(
                        value == observed["benchmark"]["condition"]
                        or value.endswith("=" + observed["benchmark"]["condition"])
                        for value in command
                    ):
                        raise ArchitectureError(
                            f"Benchmark execution does not bind condition: "
                            f"{case['id']} trial {trial['index']}"
                        )
                    manifest_path = (
                        root / observed["benchmark"]["context_budget"]["manifest_path"]
                    ).resolve()
                    if not any(
                        Path(value.split("=", 1)[-1]).resolve() == manifest_path
                        for value in command
                    ):
                        raise ArchitectureError(
                            f"Benchmark execution does not bind context manifest: "
                            f"{case['id']} trial {trial['index']}"
                        )
            observation = record.get("observation")
            if not isinstance(observation, dict):
                raise ArchitectureError(
                    f"Benchmark execution observation is missing: {case['id']} "
                    f"trial {trial['index']}"
                )
            if canonical_sha256(observation) != execution["observation_sha256"]:
                raise ArchitectureError(
                    f"Benchmark observation hash mismatch: {case['id']} trial "
                    f"{trial['index']}"
                )
            normalized_findings = [
                {
                    "rule_id": finding["rule_id"],
                    "severity": finding["severity"],
                    "evidence": finding["evidence"],
                }
                for finding in trial["observed_findings"]
            ]
            if observation["observed_findings"] != normalized_findings:
                raise ArchitectureError(
                    f"Benchmark logged findings mismatch: {case['id']} trial "
                    f"{trial['index']}"
                )
            if (
                observation["observed_recommendations"]
                != trial["observed_recommendations"]
                or observation.get("observed_decision")
                != trial.get("observed_decision")
                or observation.get("usage") != trial.get("usage")
            ):
                raise ArchitectureError(
                    f"Benchmark logged observation mismatch: {case['id']} trial "
                    f"{trial['index']}"
                )
    return {
        "valid": True,
        "source_commit": commit,
        "source_dirty": source["dirty"],
        "execution_log_sha256": log["sha256"],
        "execution_log_records": log["records"],
        "environment": provenance["environment"],
        "runtime_executables": (
            provenance.get("runtime_executables") if extended_provenance else None
        ),
        "runtime_verification": (
            {
                "mode": runtime_verification,
                "current_host_match": all(
                    item["current_host_match"] for item in runtime_checks
                ),
                "checks": runtime_checks,
            }
            if extended_provenance
            else None
        ),
        "archive_binding": archive_binding,
        "context_budget_proxy": context_budget,
    }


def score_benchmark(
    ground_truth_path: Path,
    run_path: Path,
    *,
    runtime_verification: str = "strict",
    artifact_commit: str | None = None,
) -> dict[str, Any]:
    truth = _validate_file(ground_truth_path, "benchmark.schema.json")
    observed = _validate_file(run_path, "benchmark.schema.json")
    if truth["benchmark"]["kind"] != "ground-truth":
        raise ArchitectureError(f"{ground_truth_path} is not ground truth")
    if observed["benchmark"]["kind"] != "run":
        raise ArchitectureError(f"{run_path} is not a benchmark run")
    provenance_summary = validate_benchmark_provenance(
        root=ground_truth_path.parent.parent.resolve(),
        run_path=run_path.resolve(),
        observed=observed,
        runtime_verification=runtime_verification,
        artifact_commit=artifact_commit,
    )
    for field in ("id", "version"):
        if truth["benchmark"][field] != observed["benchmark"][field]:
            raise ArchitectureError(
                f"Benchmark run {field} does not match ground truth"
            )
    truth_case_ids = [case["id"] for case in truth["cases"]]
    run_case_ids = [case["id"] for case in observed["cases"]]
    if len(truth_case_ids) != len(set(truth_case_ids)):
        raise ArchitectureError("Ground truth has duplicate benchmark case IDs")
    if len(run_case_ids) != len(set(run_case_ids)):
        raise ArchitectureError("Benchmark run has duplicate case IDs")
    truth_cases = {case["id"]: case for case in truth["cases"]}
    run_cases = {case["id"]: case for case in observed["cases"]}
    if set(truth_cases) != set(run_cases):
        raise ArchitectureError("Benchmark run case IDs do not match ground truth")

    true_positive = 0
    false_positive = 0
    false_negative = 0
    severity_matches = 0
    severity_compared = 0
    valid_evidence = 0
    observed_evidence = 0
    forbidden_hits = 0
    total_trials = 0
    finding_stability_values: list[float] = []
    stable_severity = 0
    compared_severity_stability = 0
    durations: list[float] = []
    input_tokens = 0
    output_tokens = 0
    cost_usd = 0.0
    tool_calls = 0
    usage_trials = 0
    usage_field_trials = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_usd": 0,
        "tool_calls": 0,
    }
    decision_trials = 0
    correct_decisions = 0
    overdesign_decisions = 0
    required_tradeoffs_seen = 0
    required_tradeoffs_total = 0
    valid_knowledge_citations = 0
    knowledge_citations = 0
    required_knowledge_seen = 0
    required_knowledge_total = 0
    rejection_explanation_values: list[float] = []
    migration_actionability_values: list[float] = []
    decision_stability_values: list[float] = []
    try:
        _, benchmark_knowledge = validate_knowledge_tree(
            KNOWLEDGE_ROOT,
            schema_root=SCHEMA_ROOT,
        )
    except KnowledgeError as exc:
        raise ArchitectureError(str(exc)) from exc
    for case_id, expected_case in truth_cases.items():
        run_case = run_cases[case_id]
        if run_case["fixture"] != expected_case["fixture"]:
            raise ArchitectureError(
                f"Benchmark case {case_id} fixture does not match ground truth"
            )
        expected_rule_ids = [
            item["rule_id"] for item in expected_case["expected_findings"]
        ]
        if len(expected_rule_ids) != len(set(expected_rule_ids)):
            raise ArchitectureError(
                f"Ground truth case {case_id} has duplicate rule IDs"
            )
        expected = {
            item["rule_id"]: item
            for item in expected_case["expected_findings"]
            if item["present"]
        }
        trials = run_case.get("trials") or [
            {
                "index": 1,
                "duration_seconds": 0.0,
                "observed_findings": run_case.get("observed_findings", []),
                "observed_recommendations": run_case.get(
                    "observed_recommendations",
                    [],
                ),
                "observed_decision": run_case.get("observed_decision"),
            }
        ]
        declared_repetitions = observed["benchmark"].get("repetitions")
        if declared_repetitions is not None and len(trials) != declared_repetitions:
            raise ArchitectureError(
                f"Benchmark case {case_id} trial count does not match repetitions"
            )
        if run_case.get("trials") and (
            run_case.get("observed_findings") != trials[0]["observed_findings"]
            or run_case.get("observed_recommendations")
            != trials[0]["observed_recommendations"]
        ):
            raise ArchitectureError(
                f"Benchmark case {case_id} summary does not match first trial"
            )
        if run_case.get("trials") and run_case.get("observed_decision") != trials[
            0
        ].get("observed_decision"):
            raise ArchitectureError(
                f"Benchmark case {case_id} decision summary does not match first trial"
            )
        total_trials += len(trials)
        trial_actuals: list[dict[str, dict[str, Any]]] = []
        trial_decisions: list[str] = []
        fixture = require_within_root(
            ground_truth_path.parent.parent,
            ground_truth_path.parent.parent / run_case["fixture"],
            f"benchmark case {case_id} fixture",
        )
        for trial in trials:
            observed_rule_ids = [item["rule_id"] for item in trial["observed_findings"]]
            if len(observed_rule_ids) != len(set(observed_rule_ids)):
                raise ArchitectureError(
                    f"Benchmark run case {case_id} trial {trial['index']} "
                    "has duplicate rule IDs"
                )
            actual = {item["rule_id"]: item for item in trial["observed_findings"]}
            trial_actuals.append(actual)
            true_positive += len(set(expected) & set(actual))
            false_negative += len(set(expected) - set(actual))
            false_positive += len(set(actual) - set(expected))
            for rule_id in set(expected) & set(actual):
                severity_compared += 1
                if expected[rule_id]["severity"] == actual[rule_id]["severity"]:
                    severity_matches += 1
            for item in actual.values():
                observed_evidence += 1
                computed_validity = benchmark_evidence_valid(
                    fixture,
                    item["evidence"],
                )
                if item["evidence_valid"] != computed_validity:
                    raise ArchitectureError(
                        f"Benchmark case {case_id} evidence_valid does not "
                        "match fixture evidence"
                    )
                valid_evidence += int(computed_validity)
            recommendations = {
                value.lower() for value in trial["observed_recommendations"]
            }
            forbidden_hits += sum(
                1
                for forbidden in expected_case["forbidden_recommendations"]
                if any(forbidden.lower() in value for value in recommendations)
            )
            durations.append(trial["duration_seconds"])
            usage = trial.get("usage")
            if usage is not None:
                usage_trials += 1
                if "input_tokens" in usage:
                    input_tokens += usage["input_tokens"]
                    usage_field_trials["input_tokens"] += 1
                if "output_tokens" in usage:
                    output_tokens += usage["output_tokens"]
                    usage_field_trials["output_tokens"] += 1
                if "cost_usd" in usage:
                    cost_usd += usage["cost_usd"]
                    usage_field_trials["cost_usd"] += 1
                if "tool_calls" in usage:
                    tool_calls += usage["tool_calls"]
                    usage_field_trials["tool_calls"] += 1
            expected_decision = expected_case.get("expected_decision")
            actual_decision = trial.get("observed_decision")
            if expected_decision is not None:
                decision_trials += 1
                if actual_decision is None:
                    trial_decisions.append("<missing>")
                    required_tradeoffs_total += len(
                        expected_decision["required_tradeoffs"]
                    )
                    required_knowledge_total += len(
                        expected_decision["required_knowledge_ids"]
                    )
                    rejection_explanation_values.append(0.0)
                    migration_actionability_values.append(
                        float(expected_decision["minimum_migration_slices"] == 0)
                    )
                    continue
                selected = actual_decision["selected_option"]
                trial_decisions.append(selected)
                accepted = {
                    expected_decision["selected_option"],
                    *expected_decision.get("acceptable_options", []),
                }
                correct_decisions += int(selected in accepted)
                overdesign_decisions += int(
                    selected in set(expected_decision["overdesign_options"])
                )
                expected_tradeoffs = set(expected_decision["required_tradeoffs"])
                actual_tradeoffs = set(actual_decision["compared_tradeoffs"])
                required_tradeoffs_total += len(expected_tradeoffs)
                required_tradeoffs_seen += len(expected_tradeoffs & actual_tradeoffs)
                cited_knowledge = set(actual_decision["knowledge_ids"])
                knowledge_citations += len(cited_knowledge)
                valid_knowledge_citations += len(
                    cited_knowledge & set(benchmark_knowledge)
                )
                expected_knowledge = set(expected_decision["required_knowledge_ids"])
                required_knowledge_total += len(expected_knowledge)
                required_knowledge_seen += len(expected_knowledge & cited_knowledge)
                minimum_rejections = expected_decision["minimum_rejected_options"]
                rejection_explanation_values.append(
                    min(
                        len(actual_decision["rejected_options"]) / minimum_rejections,
                        1.0,
                    )
                )
                minimum_slices = expected_decision["minimum_migration_slices"]
                migration_actionability_values.append(
                    min(
                        len(actual_decision["migration_slices"]) / minimum_slices,
                        1.0,
                    )
                    if minimum_slices
                    else 1.0
                )
        for left_index, left in enumerate(trial_actuals):
            for right in trial_actuals[left_index + 1 :]:
                union = set(left) | set(right)
                finding_stability_values.append(
                    len(set(left) & set(right)) / len(union) if union else 1.0
                )
                for rule_id in set(left) & set(right):
                    compared_severity_stability += 1
                    if left[rule_id]["severity"] == right[rule_id]["severity"]:
                        stable_severity += 1
        for left_index, left_decision in enumerate(trial_decisions):
            for right_decision in trial_decisions[left_index + 1 :]:
                decision_stability_values.append(float(left_decision == right_decision))

    precision_denominator = true_positive + false_positive
    recall_denominator = true_positive + false_negative
    result: dict[str, Any] = {
        "cases": len(truth_cases),
        "trials": total_trials,
        "true_positive": true_positive,
        "false_positive": false_positive,
        "false_negative": false_negative,
        "precision": (
            true_positive / precision_denominator
            if precision_denominator
            else float(not recall_denominator)
        ),
        "recall": true_positive / recall_denominator if recall_denominator else 1.0,
        "severity_agreement": (
            severity_matches / severity_compared if severity_compared else 1.0
        ),
        "evidence_validity": (
            valid_evidence / observed_evidence if observed_evidence else 1.0
        ),
        "forbidden_recommendation_hits": forbidden_hits,
        "finding_stability": (
            sum(finding_stability_values) / len(finding_stability_values)
            if finding_stability_values
            else 1.0
        ),
        "severity_stability": (
            stable_severity / compared_severity_stability
            if compared_severity_stability
            else 1.0
        ),
        "mean_duration_seconds": (
            sum(durations) / len(durations) if durations else 0.0
        ),
        "usage_trials": usage_trials,
        "input_token_trials": usage_field_trials["input_tokens"],
        "output_token_trials": usage_field_trials["output_tokens"],
        "cost_trials": usage_field_trials["cost_usd"],
        "tool_call_trials": usage_field_trials["tool_calls"],
        "input_tokens": (input_tokens if usage_field_trials["input_tokens"] else None),
        "output_tokens": (
            output_tokens if usage_field_trials["output_tokens"] else None
        ),
        "cost_usd": cost_usd if usage_field_trials["cost_usd"] else None,
        "tool_calls": tool_calls if usage_field_trials["tool_calls"] else None,
        "decision_trials": decision_trials,
        "recommendation_accuracy": (
            correct_decisions / decision_trials if decision_trials else 1.0
        ),
        "overdesign_rate": (
            overdesign_decisions / decision_trials if decision_trials else 0.0
        ),
        "tradeoff_coverage": (
            required_tradeoffs_seen / required_tradeoffs_total
            if required_tradeoffs_total
            else 1.0
        ),
        "knowledge_citation_validity": (
            valid_knowledge_citations / knowledge_citations
            if knowledge_citations
            else float(not decision_trials)
        ),
        "required_knowledge_coverage": (
            required_knowledge_seen / required_knowledge_total
            if required_knowledge_total
            else 1.0
        ),
        "rejection_explanation_coverage": (
            sum(rejection_explanation_values) / len(rejection_explanation_values)
            if rejection_explanation_values
            else 1.0
        ),
        "migration_actionability": (
            sum(migration_actionability_values) / len(migration_actionability_values)
            if migration_actionability_values
            else 1.0
        ),
        "decision_stability": (
            sum(decision_stability_values) / len(decision_stability_values)
            if decision_stability_values
            else 1.0
        ),
    }
    if provenance_summary is not None:
        result["provenance"] = provenance_summary
        if provenance_summary.get("context_budget_proxy") is not None:
            result["context_budget_proxy"] = provenance_summary["context_budget_proxy"]
    return result
