from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import yaml

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "evaluate_ci_gate.py"
SPEC = importlib.util.spec_from_file_location("evaluate_ci_gate", SCRIPT)
assert SPEC and SPEC.loader
evaluate_ci_gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(evaluate_ci_gate)
PLAN_SCRIPT = ROOT / "scripts" / "ci_plan.py"
PLAN_SPEC = importlib.util.spec_from_file_location("ci_plan", PLAN_SCRIPT)
assert PLAN_SPEC and PLAN_SPEC.loader
ci_plan = importlib.util.module_from_spec(PLAN_SPEC)
PLAN_SPEC.loader.exec_module(ci_plan)


class CiGateTests(unittest.TestCase):
    def test_event_and_result_table(self) -> None:
        cases = (
            ("pull_request", "success", "success", True),
            ("pull_request", "success", "skipped", False),
            ("pull_request", "success", "failure", False),
            ("pull_request", "success", "cancelled", False),
            ("push", "success", "skipped", True),
            ("push", "success", "success", True),
            ("push", "success", "failure", False),
            ("push", "success", "cancelled", False),
        )
        for event, quality, dependency, expected in cases:
            with self.subTest(
                event=event,
                quality=quality,
                dependency=dependency,
            ):
                passed, _ = evaluate_ci_gate.evaluate(event, quality, dependency)
                self.assertEqual(passed, expected)

    def test_workflow_has_exact_eight_lanes_and_release_uses_summary_gate(self) -> None:
        workflow = yaml.load(
            (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"),
            Loader=yaml.BaseLoader,
        )
        self.assertEqual(
            set(ci_plan.FULL_LANES),
            {
                ("ubuntu-latest", "3.11"),
                ("ubuntu-latest", "3.12"),
                ("ubuntu-latest", "3.13"),
                ("ubuntu-latest", "3.14"),
                ("macos-latest", "3.11"),
                ("macos-latest", "3.14"),
                ("windows-latest", "3.11"),
                ("windows-latest", "3.14"),
            },
        )
        for event in ("push", "schedule", "workflow_dispatch"):
            self.assertEqual(
                len(ci_plan.build_matrix(event)["include"]),
                len(ci_plan.FULL_LANES),
            )
        self.assertEqual(
            {
                (i["os"], i["python-version"])
                for i in ci_plan.build_matrix("pull_request")["include"]
            },
            set(ci_plan.PULL_REQUEST_LANES),
        )
        self.assertIn(("ubuntu-latest", "3.13"), ci_plan.PULL_REQUEST_LANES)
        quality = workflow["jobs"]["quality"]
        self.assertEqual(
            quality["strategy"]["matrix"],
            "${{ fromJSON(needs.plan.outputs.matrix) }}",
        )
        self.assertEqual(quality["needs"], "plan")
        self.assertNotIn("if", quality)
        for name, job in workflow["jobs"].items():
            if name != "release":
                self.assertIn("timeout-minutes", job, name)
        summary = workflow["jobs"]["quality-gate"]
        self.assertEqual(summary["if"], "always()")
        self.assertEqual(summary["needs"], ["plan", "quality", "dependency-review"])
        release = workflow["jobs"]["release"]
        self.assertEqual(release["needs"], ["quality-gate"])
        self.assertEqual(
            release["if"],
            "${{ !cancelled() && needs.quality-gate.result == 'success' "
            "&& startsWith(github.ref, 'refs/tags/v') }}",
        )

    def test_ci_deduplicates_os_independent_steps_and_pins_lock_caches(self) -> None:
        ci = yaml.load(
            (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"),
            Loader=yaml.BaseLoader,
        )
        release = yaml.load(
            (ROOT / ".github" / "workflows" / "release.yml").read_text(
                encoding="utf-8"
            ),
            Loader=yaml.BaseLoader,
        )
        freshness = yaml.load(
            (ROOT / ".github" / "workflows" / "knowledge-freshness.yml").read_text(
                encoding="utf-8"
            ),
            Loader=yaml.BaseLoader,
        )

        primary_condition = (
            "matrix.os == 'ubuntu-latest' && matrix.python-version == '3.13'"
        )
        quality_steps = ci["jobs"]["quality"]["steps"]
        by_name = {step["name"]: step for step in quality_steps}
        step_order = [step["name"] for step in quality_steps]

        for name in (
            "Lint",
            "Check formatting",
            "Run strict type checking",
            "Validate repository contracts",
            "Validate architecture knowledge",
            "Audit runtime dependency licenses",
            "Validate dogfood architecture profile",
            "Validate governance history anchors",
            "Run layered architecture change gate",
            "Generate SPDX SBOM",
        ):
            self.assertEqual(by_name[name].get("if"), primary_condition, name)

        # Fail fast on static checks before running the full coverage suite.
        test_index = step_order.index("Run tests with branch coverage")
        for fast_step in (
            "Lint",
            "Check formatting",
            "Run strict type checking",
            "Validate repository contracts",
        ):
            self.assertLess(step_order.index(fast_step), test_index, fast_step)

        for name in (
            "Build deterministic Codex plugin archive",
            "Build deterministic Agent Plugins archive",
            "Smoke test Codex archive",
            "Smoke test Agent Plugins archive",
            "Verify archive checksum",
        ):
            condition = by_name[name].get("if", "")
            self.assertIn("matrix.os == 'ubuntu-latest'", condition, name)
            self.assertIn("matrix.os != 'ubuntu-latest'", condition, name)

        for job_name in ("plan", "quality-gate"):
            checkout = ci["jobs"][job_name]["steps"][0]
            self.assertEqual(checkout["with"]["sparse-checkout"], "scripts", job_name)

        self.assertEqual(
            by_name["Set up Python"]["with"]["cache-dependency-path"],
            "requirements-dev.lock",
        )
        release_setup = {
            step["name"]: step for step in release["jobs"]["release"]["steps"]
        }["Set up Python"]
        self.assertEqual(
            release_setup["with"]["cache-dependency-path"],
            "requirements-dev.lock",
        )
        freshness_setup = {
            step["name"]: step for step in freshness["jobs"]["freshness"]["steps"]
        }["Set up Python"]
        self.assertEqual(
            freshness_setup["with"]["cache-dependency-path"],
            "requirements-runtime.lock",
        )
        self.assertEqual(freshness["concurrency"]["group"], "knowledge-freshness")

    def test_plan_main_writes_event_matrix_to_github_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "github-output"
            for event, lanes in (
                ("pull_request", ci_plan.PULL_REQUEST_LANES),
                ("push", ci_plan.FULL_LANES),
            ):
                target.write_text("", encoding="utf-8")
                stdout = io.StringIO()
                with (
                    patch.dict(os.environ, {"GITHUB_OUTPUT": str(target)}),
                    redirect_stdout(stdout),
                ):
                    self.assertEqual(ci_plan.main(["--event", event]), 0)
                written = target.read_text(encoding="utf-8")
                self.assertEqual(written, stdout.getvalue())
                key, _, value = written.strip().partition("=")
                self.assertEqual(key, "matrix")
                self.assertEqual(
                    [
                        (lane["os"], lane["python-version"])
                        for lane in json.loads(value)["include"]
                    ],
                    list(lanes),
                )
        stdout = io.StringIO()
        with patch.dict(os.environ, {}, clear=True), redirect_stdout(stdout):
            self.assertEqual(ci_plan.main(["--event", "workflow_dispatch"]), 0)
        self.assertTrue(stdout.getvalue().startswith("matrix="))

    def test_release_guard_truth_table(self) -> None:
        cases = (
            (False, "success", "refs/tags/v1.1.1", True),
            (False, "failure", "refs/tags/v1.1.1", False),
            (False, "cancelled", "refs/tags/v1.1.1", False),
            (False, "skipped", "refs/tags/v1.1.1", False),
            (True, "success", "refs/tags/v1.1.1", False),
            (False, "success", "refs/heads/main", False),
            (False, "success", "refs/tags/1.1.1", False),
        )
        for workflow_cancelled, gate_result, ref, expected in cases:
            with self.subTest(
                workflow_cancelled=workflow_cancelled,
                gate_result=gate_result,
                ref=ref,
            ):
                actual = (
                    not workflow_cancelled
                    and gate_result == "success"
                    and ref.startswith("refs/tags/v")
                )
                self.assertEqual(actual, expected)

    def test_main_reports_table_outcomes(self) -> None:
        cases = (
            ("push", "success", "skipped", 0, "passed"),
            ("pull_request", "success", "failure", 2, "failed"),
        )
        for event, quality, dependency, expected, message in cases:
            with self.subTest(event=event, dependency=dependency):
                stdout = io.StringIO()
                stderr = io.StringIO()
                with (
                    patch.object(
                        sys,
                        "argv",
                        [
                            str(SCRIPT),
                            "--event",
                            event,
                            "--quality",
                            quality,
                            "--dependency-review",
                            dependency,
                        ],
                    ),
                    redirect_stdout(stdout),
                    redirect_stderr(stderr),
                ):
                    self.assertEqual(evaluate_ci_gate.main(), expected)
                self.assertIn(message, (stdout.getvalue() + stderr.getvalue()).lower())


if __name__ == "__main__":
    unittest.main()
