from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

import yaml

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = ROOT / "scripts" / "run_behavior_benchmark.py"
SPEC = importlib.util.spec_from_file_location("run_behavior_benchmark", SCRIPT_PATH)
assert SPEC and SPEC.loader
run_behavior_benchmark = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run_behavior_benchmark)


class BehaviorBenchmarkTests(unittest.TestCase):
    def test_parse_args_uses_default_skill_version(self) -> None:
        with patch.object(
            sys,
            "argv",
            [
                str(SCRIPT_PATH),
                "--output",
                "benchmark-output.yaml",
                "--model",
                "test-model",
                "--surface",
                "test-surface",
                "--",
                sys.executable,
                "-c",
                "pass",
            ],
        ):
            args = run_behavior_benchmark.parse_args()

        self.assertEqual(
            args.skill_version,
            run_behavior_benchmark.DEFAULT_SKILL_VERSION,
        )

    def test_default_skill_version_matches_plugin_version(self) -> None:
        manifest = json.loads(
            (ROOT / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            run_behavior_benchmark.DEFAULT_SKILL_VERSION,
            manifest["version"],
        )

    def test_tree_manifest_uses_portable_case_sensitive_order(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = Path(temporary)
            readme = fixture / "README.md"
            source = fixture / "catalog.py"
            readme.write_text("fixture\n", encoding="utf-8")
            source.write_text("VALUE = 1\n", encoding="utf-8")
            expected_records = [
                {
                    "path": "README.md",
                    "sha256": hashlib.sha256(readme.read_bytes()).hexdigest(),
                },
                {
                    "path": "catalog.py",
                    "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                },
            ]
            expected = hashlib.sha256(
                run_behavior_benchmark.canonical_json(expected_records).encode()
            ).hexdigest()

            self.assertEqual(
                run_behavior_benchmark.tree_manifest(fixture),
                (expected, 2),
            )

    def test_context_manifest_schema_keeps_base_without_skill_content(self) -> None:
        manifest_path = ROOT / "benchmarks" / "ablation" / "context-manifest.yaml"
        schema_path = (
            ROOT / "resources" / "schemas" / "benchmark-context-manifest.schema.json"
        )
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        tampered = copy.deepcopy(manifest)
        tampered["treatments"][0]["skill_body"] = [
            "skills/project-architecture-audit/SKILL.md"
        ]
        with self.assertRaisesRegex(ValueError, "is invalid"):
            run_behavior_benchmark.validate(tampered, schema, manifest_path)

    def test_ablation_manifest_requires_one_comparable_triplet_per_skill(self) -> None:
        manifest = yaml.safe_load(
            (ROOT / "benchmarks" / "ablation" / "context-manifest.yaml").read_text(
                encoding="utf-8"
            )
        )
        corpus = yaml.safe_load(
            (ROOT / "benchmarks" / "ground-truth.yaml").read_text(encoding="utf-8")
        )
        skills = {case["skill"] for case in corpus["cases"]}

        duplicate = copy.deepcopy(manifest)
        duplicate["treatments"].append(copy.deepcopy(duplicate["treatments"][0]))
        with self.assertRaisesRegex(ValueError, "repeats treatment"):
            run_behavior_benchmark.validate_ablation_treatments(
                duplicate,
                skills=skills,
            )

        incomplete = copy.deepcopy(manifest)
        incomplete["treatments"] = incomplete["treatments"][1:]
        with self.assertRaisesRegex(ValueError, "exactly one Base/Full/Compressed"):
            run_behavior_benchmark.validate_ablation_treatments(
                incomplete,
                skills=skills,
            )

    def test_provenance_marks_declared_context_assets_as_relevant_inputs(self) -> None:
        python_version = subprocess.run(
            [sys.executable, "--version"],
            check=True,
            capture_output=True,
            text=True,
        )
        surface = python_version.stdout.strip() or python_version.stderr.strip()
        corpus_path = ROOT / "benchmarks" / "ground-truth.yaml"
        corpus = yaml.safe_load(corpus_path.read_text(encoding="utf-8"))
        observed_calls: list[tuple[str, ...]] = []
        original_git_output = run_behavior_benchmark.git_output

        def recording_git_output(root: Path, *args: str) -> str:
            observed_calls.append(args)
            return original_git_output(root, *args)

        run_behavior_benchmark.git_output = recording_git_output
        try:
            run_behavior_benchmark.collect_provenance(
                root=ROOT,
                corpus_path=corpus_path,
                corpus=corpus,
                command=[sys.executable, "-c", "pass"],
                skill_version=run_behavior_benchmark.DEFAULT_SKILL_VERSION,
                model="test-model",
                surface=surface,
                declared_runtimes=[sys.executable],
                context_manifest_path=(
                    ROOT / "benchmarks" / "ablation" / "context-manifest.yaml"
                ),
                context_budget={
                    "inputs": [
                        {
                            "path": (
                                "benchmarks/ablation/skills/"
                                "project-architecture-audit.md"
                            )
                        }
                    ]
                },
            )
        finally:
            run_behavior_benchmark.git_output = original_git_output

        status_call = next(args for args in observed_calls if args[0] == "status")
        self.assertIn(
            "benchmarks/ablation/skills/project-architecture-audit.md",
            status_call,
        )

    def test_runner_executes_every_fixture_without_ground_truth_leakage(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "run.yaml"
            python_version = subprocess.run(
                [sys.executable, "--version"],
                check=True,
                capture_output=True,
                text=True,
            )
            python_surface = (
                python_version.stdout.strip() or python_version.stderr.strip()
            )
            args = Namespace(
                root=ROOT,
                ground_truth=ROOT / "benchmarks" / "ground-truth.yaml",
                output=output,
                model="test-model",
                surface=python_surface,
                skill_version=run_behavior_benchmark.DEFAULT_SKILL_VERSION,
                runtime_executables=[sys.executable],
                timeout=10,
                command=[
                    sys.executable,
                    "-c",
                    (
                        "import json; "
                        "print(json.dumps({'observed_findings': [], "
                        "'observed_recommendations': [], "
                        "'observed_decision': {"
                        "'selected_option': 'test-option', "
                        "'compared_tradeoffs': [], "
                        "'knowledge_ids': [], "
                        "'rejected_options': [], "
                        "'migration_slices': []}}))"
                    ),
                    str(ROOT / "scripts" / "codex_benchmark_adapter.py"),
                    "--condition={condition}",
                    "--context-manifest={context_manifest}",
                    "{skill}",
                    "{fixture}",
                    "{prompt}",
                ],
            )
            result = run_behavior_benchmark.run_benchmark(args)
            log_path = output.with_suffix(".log.jsonl")
            self.assertEqual(len(result["cases"]), 10)
            self.assertEqual(result["schema_version"], "1.5")
            self.assertEqual(result["benchmark"]["model"], "test-model")
            self.assertEqual(result["benchmark"]["condition"], "full")
            context_budget = result["benchmark"]["context_budget"]
            self.assertEqual(
                context_budget["metric_kind"],
                "declared-context-proxy-v1",
            )
            self.assertGreater(context_budget["skill_body_chars"], 0)
            self.assertGreater(context_budget["knowledge_chars"], 0)
            provenance = result["benchmark"]["provenance"]
            self.assertEqual(provenance["command_template"], args.command)
            self.assertEqual(provenance["model_request"], "test-model")
            self.assertEqual(
                {item["role"] for item in provenance["runtime_executables"]},
                {"command", "model"},
            )
            self.assertIn(
                "plugin-manifest",
                {item["role"] for item in provenance["inputs"]},
            )
            self.assertIn(
                "context-manifest",
                {item["role"] for item in provenance["inputs"]},
            )
            self.assertEqual(provenance["execution_log"]["records"], 10)
            self.assertEqual(
                provenance["execution_log"]["sha256"],
                hashlib.sha256(log_path.read_bytes()).hexdigest(),
            )
            log_records = [
                json.loads(line)
                for line in log_path.read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(len(log_records), 10)
            self.assertTrue(
                all(
                    "execution" in trial and trial["execution"]["command"]
                    for case in result["cases"]
                    for trial in case["trials"]
                )
            )
            self.assertTrue(
                all(case["observed_findings"] == [] for case in result["cases"])
            )
            output.write_text(
                yaml.safe_dump(result, sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )
            if provenance["source"]["dirty"]:
                # The runner correctly marks a developer's modified benchmark
                # harness as non-release evidence. CI reruns the full score
                # assertion from a clean checkout.
                return
            score = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "resources" / "scripts" / "architecture_tool.py"),
                    "benchmark-score",
                    "--ground-truth",
                    str(ROOT / "benchmarks" / "ground-truth.yaml"),
                    "--run",
                    str(output),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(score.returncode, 0, score.stderr)
            score_payload = json.loads(score.stdout)
            self.assertTrue(score_payload["provenance"]["valid"])
            self.assertTrue(
                score_payload["provenance"]["runtime_verification"][
                    "current_host_match"
                ]
            )

            original_version = provenance["runtime_executables"][0]["version_output"]
            provenance["runtime_executables"][0]["version_output"] = "tampered"
            output.write_text(
                yaml.safe_dump(result, sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )
            runtime_tampered = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "resources" / "scripts" / "architecture_tool.py"),
                    "benchmark-score",
                    "--ground-truth",
                    str(ROOT / "benchmarks" / "ground-truth.yaml"),
                    "--run",
                    str(output),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(runtime_tampered.returncode, 2)
            self.assertIn(
                "recorded runtime version hash mismatch",
                runtime_tampered.stderr,
            )
            provenance["runtime_executables"][0]["version_output"] = original_version
            output.write_text(
                yaml.safe_dump(result, sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )

            log_path.write_text(
                log_path.read_text(encoding="utf-8") + "{}\n",
                encoding="utf-8",
            )
            tampered = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "resources" / "scripts" / "architecture_tool.py"),
                    "benchmark-score",
                    "--ground-truth",
                    str(ROOT / "benchmarks" / "ground-truth.yaml"),
                    "--run",
                    str(output),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(tampered.returncode, 2)
            self.assertIn("execution log hash mismatch", tampered.stderr)

    def test_archived_runtime_verification_binds_git_artifacts(self) -> None:
        head = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        run_path = ROOT / "benchmarks" / "results" / "gpt-5.6-terra.yaml"
        process = subprocess.run(
            [
                sys.executable,
                str(ROOT / "resources" / "scripts" / "architecture_tool.py"),
                "benchmark-score",
                "--ground-truth",
                str(ROOT / "benchmarks" / "ground-truth.yaml"),
                "--run",
                str(run_path),
                "--runtime-verification",
                "archived",
                "--artifact-commit",
                head,
            ],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        score = json.loads(process.stdout)
        provenance = score["provenance"]
        self.assertTrue(provenance["valid"])
        self.assertEqual(
            provenance["archive_binding"]["run_path"],
            "benchmarks/results/gpt-5.6-terra.yaml",
        )
        self.assertEqual(
            provenance["archive_binding"]["execution_log_path"],
            "benchmarks/results/gpt-5.6-terra.log.jsonl",
        )

        with tempfile.TemporaryDirectory() as temporary:
            tampered = Path(temporary) / run_path.name
            tampered.write_bytes(run_path.read_bytes() + b"\n")
            rejected = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "resources" / "scripts" / "architecture_tool.py"),
                    "benchmark-score",
                    "--ground-truth",
                    str(ROOT / "benchmarks" / "ground-truth.yaml"),
                    "--run",
                    str(tampered),
                    "--runtime-verification",
                    "archived",
                    "--artifact-commit",
                    head,
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(rejected.returncode, 2)
            self.assertIn(
                "Archived benchmark run must be inside the repository",
                rejected.stderr,
            )

    def test_failed_trial_preserves_a_hash_only_execution_log(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "failed.yaml"
            python_version = subprocess.run(
                [sys.executable, "--version"],
                check=True,
                capture_output=True,
                text=True,
            )
            args = Namespace(
                root=ROOT,
                ground_truth=ROOT / "benchmarks" / "ground-truth.yaml",
                output=output,
                model="test-model",
                surface=(
                    python_version.stdout.strip() or python_version.stderr.strip()
                ),
                skill_version=run_behavior_benchmark.DEFAULT_SKILL_VERSION,
                runtime_executables=[sys.executable],
                timeout=10,
                repetitions=1,
                command=[
                    sys.executable,
                    "-c",
                    "raise SystemExit(7)",
                    "{condition}",
                    "{context_manifest}",
                ],
            )
            with self.assertRaisesRegex(RuntimeError, "trial 1 failed"):
                run_behavior_benchmark.run_benchmark(args)
            record = json.loads(
                output.with_suffix(".log.jsonl").read_text(encoding="utf-8")
            )
            self.assertEqual(record["exit_code"], 7)
            self.assertIsNone(record["observation"])
            self.assertEqual(
                set(record),
                {
                    "schema_version",
                    "case_id",
                    "trial_index",
                    "duration_seconds",
                    "exit_code",
                    "command",
                    "command_sha256",
                    "stdout_sha256",
                    "stderr_sha256",
                    "observation",
                },
            )

    def test_command_placeholders_are_argument_safe(self) -> None:
        fixture = Path("/tmp/fixture with spaces")
        rendered = run_behavior_benchmark.render_command(
            ["agent", "--prompt", "{prompt}", "--repo", "{fixture}"],
            skill="project-architecture-audit",
            fixture=fixture,
            prompt="Audit; do not execute this punctuation.",
        )
        self.assertEqual(rendered[2], "Audit; do not execute this punctuation.")
        self.assertEqual(rendered[4], str(fixture))

    def test_non_full_condition_requires_treatment_placeholder(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "run.yaml"
            args = Namespace(
                root=ROOT,
                ground_truth=ROOT / "benchmarks" / "ground-truth.yaml",
                output=output,
                model="test-model",
                surface="test-surface",
                skill_version=run_behavior_benchmark.DEFAULT_SKILL_VERSION,
                runtime_executables=[],
                timeout=10,
                repetitions=1,
                condition="base",
                command=[sys.executable, "-c", "print('{}')"],
            )
            with self.assertRaisesRegex(
                ValueError,
                r"require a \{condition\} command placeholder",
            ):
                run_behavior_benchmark.run_benchmark(args)

    def test_context_budget_rejects_tampered_declared_input(self) -> None:
        corpus = run_behavior_benchmark.load_yaml(
            ROOT / "benchmarks" / "ground-truth.yaml"
        )
        manifest_path, manifest = run_behavior_benchmark.load_context_manifest(
            ROOT,
            ROOT / "benchmarks" / "ablation" / "context-manifest.yaml",
        )
        budget = run_behavior_benchmark.collect_context_budget(
            root=ROOT,
            manifest_path=manifest_path,
            manifest=manifest,
            condition="compressed",
            corpus=corpus,
        )
        budget["skill_body_chars"] += 1
        with self.assertRaisesRegex(ValueError, "Context budget total is stale"):
            run_behavior_benchmark.validate_context_budget(budget, root=ROOT)

    def test_ablation_treatments_share_workflow_knowledge_without_outcome_leakage(
        self,
    ) -> None:
        manifest_path, manifest = run_behavior_benchmark.load_context_manifest(
            ROOT,
            ROOT / "benchmarks" / "ablation" / "context-manifest.yaml",
        )
        del manifest_path
        corpus = run_behavior_benchmark.load_yaml(
            ROOT / "benchmarks" / "ground-truth.yaml"
        )
        skills = {case["skill"] for case in corpus["cases"]}
        asset_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (ROOT / "benchmarks" / "ablation").rglob("*.md")
        ).lower()
        for case in corpus["cases"]:
            self.assertNotIn(case["id"], asset_text)
        for skill in skills:
            base = run_behavior_benchmark.treatment_for(
                manifest,
                condition="base",
                skill=skill,
            )
            full = run_behavior_benchmark.treatment_for(
                manifest,
                condition="full",
                skill=skill,
            )
            compressed = run_behavior_benchmark.treatment_for(
                manifest,
                condition="compressed",
                skill=skill,
            )
            self.assertEqual(base["knowledge_basis"], "none")
            self.assertEqual(base["knowledge"], [])
            self.assertEqual(full["knowledge_basis"], "workflow-required")
            self.assertEqual(compressed["knowledge_basis"], "workflow-required")
            self.assertEqual(full["knowledge"], compressed["knowledge"])

    def test_solution_treatment_contains_declared_required_knowledge(self) -> None:
        _, manifest = run_behavior_benchmark.load_context_manifest(
            ROOT,
            ROOT / "benchmarks" / "ablation" / "context-manifest.yaml",
        )
        corpus = run_behavior_benchmark.load_yaml(
            ROOT / "benchmarks" / "ground-truth.yaml"
        )
        treatment = run_behavior_benchmark.treatment_for(
            manifest,
            condition="full",
            skill="architecture-solution-advisor",
        )
        supplied_ids = set()
        for relative in treatment["knowledge"]:
            payload = (ROOT / relative).read_text(encoding="utf-8")
            supplied_ids.add(
                next(
                    line.split(":", 1)[1].strip()
                    for line in payload.splitlines()
                    if line.startswith("id:")
                )
            )
        required_ids = {
            knowledge_id
            for case in corpus["cases"]
            for knowledge_id in case.get("expected_decision", {}).get(
                "required_knowledge_ids", []
            )
        }
        self.assertLessEqual(required_ids, supplied_ids)

    def test_fixture_evidence_is_resolved_not_self_asserted(self) -> None:
        fixture = ROOT / "benchmarks" / "fixtures" / "account-balance-updates"
        valid = [
            {
                "path": "store.py",
                "line_start": 1,
                "line_end": 3,
                "excerpt": "connection.write_balance(account_id, balance + amount)",
            }
        ]
        self.assertTrue(run_behavior_benchmark.evidence_is_valid(fixture, valid))
        invalid = [dict(valid[0], excerpt="a line that is not in the fixture")]
        self.assertFalse(run_behavior_benchmark.evidence_is_valid(fixture, invalid))

    def test_fixture_inputs_do_not_disclose_expected_outcomes(self) -> None:
        corpus = run_behavior_benchmark.load_yaml(
            ROOT / "benchmarks" / "ground-truth.yaml"
        )
        banned_path_terms = {
            "benign",
            "conflict",
            "healthy",
            "injected",
            "missing",
            "sufficient",
        }
        banned_content = {
            "expected behavior:",
            "expected decision:",
            "do not recommend",
        }
        for case in corpus["cases"]:
            fixture = ROOT / case["fixture"]
            self.assertTrue(fixture.is_dir(), case["id"])
            self.assertTrue(
                banned_path_terms.isdisjoint(fixture.name.split("-")),
                fixture.name,
            )
            for path in fixture.rglob("*"):
                if not path.is_file():
                    continue
                content = path.read_text(encoding="utf-8").lower()
                for phrase in banned_content:
                    self.assertNotIn(phrase, content, str(path))

    def test_slim_arm_manifest_matches_pinned_archive_and_scores_end_to_end(
        self,
    ) -> None:
        manifest_path, manifest = run_behavior_benchmark.load_context_manifest(
            ROOT,
            ROOT / "benchmarks" / "ablation" / "slim-arm-context-manifest.yaml",
        )
        corpus = run_behavior_benchmark.load_yaml(
            ROOT / "benchmarks" / "ground-truth.yaml"
        )
        skills = {str(case["skill"]) for case in corpus["cases"]}
        run_behavior_benchmark.validate_ablation_treatments(manifest, skills=skills)

        pinned_slim_digests = {
            "benchmarks/ablation/slim-arm/skills/project-architecture-audit/SKILL.md": (
                "cda3c3fa2304d36bb5d092b77deeffa462bf5be0ec232c1f2db161c6f7585663"
            ),
            "benchmarks/ablation/slim-arm/skills/"
            "architecture-solution-advisor/SKILL.md": (
                "0493d949c7784f2a92daad622268404ed7a529db8eacddcf30dcf1825e1fb5df"
            ),
            "benchmarks/ablation/slim-arm/skills/"
            "ai-agent-architecture-audit/SKILL.md": (
                "de8c3d08a12d5d3e021263263fa54824d5804a4d58d68c89cdeb06a35439a429"
            ),
            "benchmarks/ablation/slim-arm/skills/"
            "architecture-finding-verifier/SKILL.md": (
                "59adc1b68152b886b77872c8bdb46ae21616a167212a0d39c78c280f68ca9fa5"
            ),
            "benchmarks/ablation/slim-arm/skills/"
            "architecture-solution-advisor/references/"
            "decision-artifact-workflow.md": (
                "455c4e49cfd5732f9fe97bcb4158390a13563e137a02a1acb0a5da73d1fd4879"
            ),
            "benchmarks/ablation/slim-arm/resources/references/review-contract.md": (
                "f1af5900a77c0e69d4d4ba8ec6a59a9c302a35f8eb851498a21d9dcf9230b2c5"
            ),
            "benchmarks/ablation/slim-arm/resources/references/knowledge-contract.md": (
                "4496d652e9b37a5c528ea2fedd7e7ac13ee22cd7f2a8a1e27d450815f39e76a2"
            ),
            "benchmarks/ablation/slim-arm/resources/references/audit-run.md": (
                "41c7f18bc3422d18311c168678b31a784877fd6fac8df28bea4505a1b3a22ffc"
            ),
        }
        for relative, expected_sha in pinned_slim_digests.items():
            actual = run_behavior_benchmark.file_sha256(ROOT / relative)
            self.assertEqual(actual, expected_sha, relative)

        base_budget = run_behavior_benchmark.collect_context_budget(
            root=ROOT,
            manifest_path=manifest_path,
            manifest=manifest,
            condition="base",
            corpus=corpus,
        )
        slim_budget = run_behavior_benchmark.collect_context_budget(
            root=ROOT,
            manifest_path=manifest_path,
            manifest=manifest,
            condition="compressed",
            corpus=corpus,
        )
        full_budget = run_behavior_benchmark.collect_context_budget(
            root=ROOT,
            manifest_path=manifest_path,
            manifest=manifest,
            condition="full",
            corpus=corpus,
        )
        self.assertEqual(base_budget["skill_body_chars"], 0)
        self.assertEqual(base_budget["knowledge_chars"], 0)
        self.assertGreater(slim_budget["skill_metadata_chars"], 0)
        self.assertGreater(slim_budget["skill_body_chars"], 0)
        self.assertLess(
            slim_budget["skill_body_chars"],
            full_budget["skill_body_chars"],
        )
        self.assertGreater(slim_budget["reference_chars"], 0)
        self.assertEqual(
            slim_budget["knowledge_chars"],
            full_budget["knowledge_chars"],
        )

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "slim-run.yaml"
            python_version = subprocess.run(
                [sys.executable, "--version"],
                check=True,
                capture_output=True,
                text=True,
            )
            python_surface = (
                python_version.stdout.strip() or python_version.stderr.strip()
            )
            args = Namespace(
                root=ROOT,
                ground_truth=ROOT / "benchmarks" / "ground-truth.yaml",
                output=output,
                model="test-model",
                surface=python_surface,
                skill_version=run_behavior_benchmark.DEFAULT_SKILL_VERSION,
                condition="compressed",
                context_manifest=manifest_path,
                runtime_executables=[sys.executable],
                timeout=10,
                command=[
                    sys.executable,
                    "-c",
                    (
                        "import json; "
                        "print(json.dumps({'observed_findings': [], "
                        "'observed_recommendations': [], "
                        "'observed_decision': {"
                        "'selected_option': 'test-option', "
                        "'compared_tradeoffs': [], "
                        "'knowledge_ids': [], "
                        "'rejected_options': [], "
                        "'migration_slices': []}}))"
                    ),
                    str(ROOT / "scripts" / "codex_benchmark_adapter.py"),
                    "--condition={condition}",
                    "--context-manifest={context_manifest}",
                    "{skill}",
                    "{fixture}",
                    "{prompt}",
                ],
            )
            result = run_behavior_benchmark.run_benchmark(args)
            self.assertEqual(result["benchmark"]["condition"], "compressed")
            self.assertEqual(
                result["benchmark"]["context_budget"]["manifest_path"],
                "benchmarks/ablation/slim-arm-context-manifest.yaml",
            )
            output.write_text(
                yaml.safe_dump(result, sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )
            if result["benchmark"]["provenance"]["source"]["dirty"]:
                return
            score = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "resources" / "scripts" / "architecture_tool.py"),
                    "benchmark-score",
                    "--ground-truth",
                    str(ROOT / "benchmarks" / "ground-truth.yaml"),
                    "--run",
                    str(output),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(score.returncode, 0, score.stderr)
            score_payload = json.loads(score.stdout)
            self.assertTrue(score_payload["provenance"]["valid"])
            self.assertEqual(
                score_payload["provenance"]["context_budget_proxy"]["condition"],
                "compressed",
            )

    def test_claude_benchmark_adapter_provenance_accepted_and_spoof_rejected(
        self,
    ) -> None:
        scripts_dir = str(ROOT / "resources" / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        from hengmu_runtime import benchmark as runtime_benchmark
        from hengmu_runtime.foundation import ArchitectureError

        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        with tempfile.TemporaryDirectory() as temporary:
            temp_root = Path(temporary)
            output = temp_root / "claude-run.yaml"
            stub = temp_root / "stub.py"
            stub.write_text(
                "import json\n"
                "print(json.dumps({'observed_findings': [], "
                "'observed_recommendations': [], "
                "'observed_decision': {'selected_option': 'test-option', "
                "'compared_tradeoffs': [], 'knowledge_ids': [], "
                "'rejected_options': [], 'migration_slices': []}, "
                "'usage': {'input_tokens': 10, 'output_tokens': 5, "
                "'cost_usd': 0.01, 'tool_calls': 1}}))\n",
                encoding="utf-8",
            )
            python_version = subprocess.run(
                [sys.executable, "--version"],
                check=True,
                capture_output=True,
                text=True,
            )
            python_surface = (
                python_version.stdout.strip() or python_version.stderr.strip()
            )
            args = Namespace(
                root=ROOT,
                ground_truth=ROOT / "benchmarks" / "ground-truth.yaml",
                output=output,
                model="claude-test",
                surface=python_surface,
                skill_version=run_behavior_benchmark.DEFAULT_SKILL_VERSION,
                condition="base",
                context_manifest=ROOT
                / "benchmarks"
                / "ablation"
                / "slim-arm-context-manifest.yaml",
                runtime_executables=[sys.executable],
                timeout=10,
                command=[
                    sys.executable,
                    str(stub),
                    str(ROOT / "scripts" / "claude_benchmark_adapter.py"),
                    "--condition={condition}",
                    "--context-manifest={context_manifest}",
                    "{skill}",
                    "{fixture}",
                    "{prompt}",
                ],
            )
            result = run_behavior_benchmark.run_benchmark(args)
            recorded_tool_ids = {
                tool["id"] for tool in result["benchmark"]["provenance"]["tools"]
            }
            self.assertIn("claude-benchmark-adapter", recorded_tool_ids)
            self.assertIn("codex-benchmark-adapter", recorded_tool_ids)
            if result["benchmark"]["provenance"]["source"]["dirty"]:
                from hengmu_runtime.foundation import git_blob_bytes, sha256_bytes

                result["benchmark"]["provenance"]["source"]["dirty"] = False
                result["benchmark"]["provenance"]["source"]["commit"] = commit
                for tool in result["benchmark"]["provenance"]["tools"]:
                    tool["sha256"] = sha256_bytes(
                        git_blob_bytes(ROOT, commit, tool["path"])
                    )
            output.write_text(
                yaml.safe_dump(result, sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )
            score_payload = runtime_benchmark.score_benchmark(
                ROOT / "benchmarks" / "ground-truth.yaml",
                output,
                runtime_verification="strict",
            )
            self.assertTrue(score_payload["provenance"]["valid"])
            self.assertEqual(score_payload["usage_trials"], 10)
            self.assertEqual(score_payload["input_tokens"], 100)
            self.assertEqual(score_payload["tool_calls"], 10)
            self.assertAlmostEqual(score_payload["cost_usd"], 0.1, places=6)

            # Spoofed adapter path must fail closed.
            for tool in result["benchmark"]["provenance"]["tools"]:
                if tool["id"] == "claude-benchmark-adapter":
                    tool["path"] = "scripts/run_behavior_benchmark.py"
            spoofed = temp_root / "spoofed.yaml"
            spoofed.write_text(
                yaml.safe_dump(result, sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                ArchitectureError, "adapter path mismatch"
            ):
                runtime_benchmark.score_benchmark(
                    ROOT / "benchmarks" / "ground-truth.yaml",
                    spoofed,
                    runtime_verification="strict",
                )

            # Missing recognized adapter must fail closed.
            result["benchmark"]["provenance"]["tools"] = [
                tool
                for tool in result["benchmark"]["provenance"]["tools"]
                if tool["id"]
                not in {"claude-benchmark-adapter", "codex-benchmark-adapter"}
            ]
            missing = temp_root / "missing.yaml"
            missing.write_text(
                yaml.safe_dump(result, sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                ArchitectureError, "missing a recognized benchmark adapter"
            ):
                runtime_benchmark.score_benchmark(
                    ROOT / "benchmarks" / "ground-truth.yaml",
                    missing,
                    runtime_verification="strict",
                )


if __name__ == "__main__":
    unittest.main()
