from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "resources" / "scripts"))

import architecture_tool  # noqa: E402


class P1WorkflowsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name).resolve()
        subprocess.run(["git", "-C", str(self.root), "init", "-q"], check=True)
        subprocess.run(
            ["git", "-C", str(self.root), "config", "user.name", "Test User"],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(self.root), "config", "user.email", "test@example.com"],
            check=True,
        )
        (self.root / "README.md").write_text("# Demo\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "add", "README.md"], check=True)
        subprocess.run(
            ["git", "-C", str(self.root), "commit", "-qm", "Initial commit"],
            check=True,
        )

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_doctor_is_read_only_and_handles_uninitialized_healthy_and_invalid(
        self,
    ) -> None:
        # 1. Uninitialized repo -> exit 1, MUST NOT create .architecture/
        args = architecture_tool.build_parser().parse_args(
            ["doctor", "--project", str(self.root)]
        )
        out = io.StringIO()
        with redirect_stdout(out):
            code = architecture_tool.run(args)
        self.assertEqual(code, 1)
        self.assertFalse((self.root / ".architecture").exists())
        payload = json.loads(out.getvalue())
        self.assertFalse(payload["architecture_dir_exists"])
        self.assertFalse(payload["healthy"])
        self.assertEqual(
            payload["providers"], {"configured": 0, "enabled": 0, "ready": 0}
        )
        self.assertIsNone(payload["latest_verified_review_age_days"])

        # 2. Invalid path -> ArchitectureError (CLI exit 2)
        with self.assertRaises(architecture_tool.ArchitectureError):
            architecture_tool.doctor_project(self.root / "nonexistent-dir")

        # 3. Initialized repo with fresh verified review -> healthy (exit 0)
        init_args = architecture_tool.build_parser().parse_args(
            [
                "init-project",
                "--repo",
                str(self.root),
                "--name",
                "demo",
                "--type",
                "backend-api",
                "--quality",
                "reliability",
                "--review",
                "project-architecture",
            ]
        )
        architecture_tool.init_project(init_args)
        review = architecture_tool.load_yaml(
            ROOT
            / ".architecture"
            / "reviews"
            / "2026-11-29-deps-maintenance-project-verified.yaml"
        )
        review["schema_version"] = "1.1"
        review["review"]["performed_at"] = datetime.now(UTC).isoformat()
        review["review"]["commit"] = architecture_tool.current_git_commit(self.root)
        review["review"]["subject"] = {"id": "demo", "name": "demo", "repository": "."}
        review["review"]["repository_identity"] = "demo"
        review["review"]["profile_sha256"] = architecture_tool.file_sha256(
            self.root / ".architecture" / "profile.yaml"
        )
        review.pop("repository_facts", None)
        review.pop("knowledge_selection", None)
        review.pop("critical_flow_coverage", None)
        review_path = (
            self.root / ".architecture" / "reviews" / "2026-project-verified.yaml"
        )
        architecture_tool.write_yaml(review_path, review)

        out2 = io.StringIO()
        with redirect_stdout(out2):
            code2 = architecture_tool.run(args)
        healthy_payload = json.loads(out2.getvalue())
        self.assertEqual(code2, 0, healthy_payload)
        self.assertTrue(healthy_payload["healthy"])
        self.assertEqual(healthy_payload["latest_verified_review_age_days"], 0)
        self.assertGreater(healthy_payload["providers"]["configured"], 0)

        # 4. Enabled-but-unready provider must fail health check (healthy=False)
        providers_path = self.root / ".architecture" / "evidence-providers.yaml"
        providers_cfg = architecture_tool.load_yaml(providers_path)
        providers_cfg["providers"][0]["enabled"] = True
        providers_cfg["providers"][0]["command"] = [
            "nonexistent-provider-binary-xyz-99999"
        ]
        providers_cfg["providers"][0]["dependency_inputs"] = [
            ".architecture/evidence-providers.yaml"
        ]
        providers_cfg["providers"][0]["cache_mode"] = "isolated"
        architecture_tool.write_yaml(providers_path, providers_cfg)
        unready = architecture_tool.doctor_project(self.root)
        self.assertFalse(unready["healthy"])
        self.assertTrue(
            any("not ready" in msg for msg in unready["issues"]),
            unready["issues"],
        )

        providers_cfg["providers"][0]["command"] = [sys.executable, "--version"]
        providers_cfg["providers"][0]["allow_without_detection"] = True
        architecture_tool.write_yaml(providers_path, providers_cfg)
        ready = architecture_tool.doctor_project(self.root)
        self.assertTrue(ready["healthy"], ready["issues"])
        self.assertEqual(ready["providers"]["ready"], 1)

    def test_init_design_brief_creates_valid_draft_without_faking_approval(
        self,
    ) -> None:
        args = architecture_tool.build_parser().parse_args(
            [
                "init-design-brief",
                "--project",
                str(self.root),
                "--id",
                "BRIEF-DEMO-001",
                "--objective",
                "Design a reliable single-deployable checkout service.",
                "--mode",
                "open",
                "--author",
                "platform-lead",
            ]
        )
        out = io.StringIO()
        with redirect_stdout(out):
            code = architecture_tool.run(args)
        self.assertEqual(code, 0)
        brief_path = self.root / "architecture-design-brief.yaml"
        self.assertFalse((self.root / ".architecture").exists())
        self.assertTrue(brief_path.is_file())
        brief = architecture_tool.load_yaml(brief_path)
        self.assertEqual(brief["brief"]["status"], "draft")
        self.assertNotIn("approval", brief["brief"])
        self.assertEqual(brief["design_mode"], "open")
        self.assertEqual(brief["architecture_constraints"], [])
        self.assertEqual(brief["brief"]["authors"], ["platform-lead"])

        # Refuses overwrite without --force
        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError, "Refusing to overwrite"
        ):
            architecture_tool.init_design_brief(
                self.root,
                brief_id="BRIEF-DEMO-002",
                objective="Overwrite attempt",
            )

        # Constrained mode preserves architecture_constraints
        constrained_path = architecture_tool.init_design_brief(
            self.root,
            brief_id="BRIEF-DEMO-002",
            objective="Constrained checkout target",
            design_mode="constrained",
            force=True,
        )
        constrained = architecture_tool.load_yaml(constrained_path)
        self.assertEqual(constrained["design_mode"], "constrained")
        self.assertIn("architecture_constraints", constrained)

        # Draft passes draft validation, but flipping status without approval fails
        architecture_tool.validate_design_brief(
            constrained_path, repository_root=self.root
        )
        constrained["brief"]["status"] = "approved"
        architecture_tool.write_yaml(constrained_path, constrained)
        with self.assertRaises(architecture_tool.ArchitectureError):
            architecture_tool.validate_design_brief(
                constrained_path, repository_root=self.root
            )

    def test_draft_cannot_break_initialization_or_overwrite_governance(self) -> None:
        params = {"brief_id": "BRIEF-DEMO-001", "objective": "Review design inputs"}
        arch = self.root / ".architecture"
        with self.assertRaisesRegex(architecture_tool.ArchitectureError, "prepare"):
            architecture_tool.init_design_brief(
                self.root, **params, output_path=arch / "brief.yaml"
            )
        architecture_tool.init_design_brief(self.root, **params)
        args = architecture_tool.build_parser().parse_args(
            ["prepare-project-audit", "--repo", str(self.root)]
        )
        _, initialized = architecture_tool.prepare_project_audit(args)
        self.assertTrue(initialized)
        brief = architecture_tool.init_design_brief(self.root, **params)
        self.assertEqual(brief.parent, arch)
        policy = arch / "gate-policy.yaml"
        original = policy.read_bytes()
        with self.assertRaises(architecture_tool.ArchitectureError):
            architecture_tool.init_design_brief(
                self.root, **params, output_path=policy, force=True
            )
        self.assertEqual(policy.read_bytes(), original)

    def test_render_report_folds_machine_coverage_and_provenance(self) -> None:
        sample_review = (
            ROOT
            / ".architecture"
            / "reviews"
            / "2026-11-29-deps-maintenance-project-verified.yaml"
        )
        report_out = self.root / "report.md"
        args = architecture_tool.build_parser().parse_args(
            [
                "render-report",
                "--review",
                str(sample_review),
                "--output",
                str(report_out),
            ]
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = architecture_tool.run(args)
        self.assertEqual(code, 0)
        text = report_out.read_text(encoding="utf-8")
        self.assertIn("## Executive Summary", text)
        self.assertIn("## Confirmed Risks", text)
        self.assertIn("<details>", text)
        self.assertIn("Machine coverage & provenance", text)

        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError, "Refusing to overwrite"
        ):
            architecture_tool.render_review_report(
                sample_review, output_path=report_out
            )

        source = self.root / "review.yaml"
        source.write_bytes(sample_review.read_bytes())
        for target in (source, self.root / "other-verified.yaml"):
            target.write_bytes(sample_review.read_bytes())
            with self.assertRaisesRegex(
                architecture_tool.ArchitectureError, "overwrite"
            ):
                architecture_tool.render_review_report(
                    source, output_path=target, force=True
                )
            self.assertEqual(target.read_bytes(), sample_review.read_bytes())
        architecture_tool.render_review_report(
            source, output_path=report_out, force=True
        )
        self.assertIn("## Executive Summary", report_out.read_text(encoding="utf-8"))

    def test_summarize_selection_losslessly_compresses_exclusions(self) -> None:
        sample_selection = (
            ROOT
            / ".architecture"
            / "reviews"
            / "inputs"
            / "2026-11-29-deps-maintenance-knowledge-selection.yaml"
        )
        args = architecture_tool.build_parser().parse_args(
            ["summarize-selection", "--selection", str(sample_selection)]
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = architecture_tool.run(args)
        self.assertEqual(code, 0)
        summary = json.loads(buf.getvalue())
        self.assertEqual(
            summary["excluded_count"],
            sum(group["count"] for group in summary["exclusion_groups"]),
        )
        self.assertGreater(summary["storage_metrics"]["reduction_ratio"], 0.5)

    def test_doctor_reports_corrupt_configs_stale_review_and_selector_drift(
        self,
    ) -> None:
        arch = self.root / ".architecture"
        arch.mkdir()
        # Missing gate-policy.yaml and missing reviews/
        report = architecture_tool.doctor_project(self.root)
        self.assertFalse(report["healthy"])
        self.assertTrue(any("gate-policy.yaml" in msg for msg in report["issues"]))
        self.assertTrue(any("reviews directory" in msg for msg in report["issues"]))

        # Corrupt gate-policy.yaml, evidence-providers.yaml, and selector-source.json
        (arch / "gate-policy.yaml").write_text("invalid: true\n", encoding="utf-8")
        (arch / "evidence-providers.yaml").write_text(
            "invalid: true\n", encoding="utf-8"
        )
        (arch / "reviews").mkdir()
        (self.root / "resources").mkdir()
        (self.root / "resources" / "selector-source.json").write_text(
            "{}\n", encoding="utf-8"
        )
        report2 = architecture_tool.doctor_project(self.root)
        self.assertTrue(
            any("Invalid gate-policy.yaml" in msg for msg in report2["issues"])
        )
        self.assertTrue(
            any("Invalid evidence-providers.yaml" in msg for msg in report2["issues"])
        )
        self.assertTrue(
            any("No valid verified review" in msg for msg in report2["issues"])
        )
        self.assertTrue(
            any(
                "Invalid resources/selector-source.json" in msg
                for msg in report2["issues"]
            )
        )

        # Real dogfood repo exercises selector_anchor_drifted_inputs branch
        dogfood_report = architecture_tool.doctor_project(ROOT)
        self.assertTrue(dogfood_report["architecture_dir_exists"])
        self.assertIsInstance(dogfood_report["selector_anchor_drifted_inputs"], list)

    def test_doctor_flags_stale_review_and_brief_validation_and_risk_rendering(
        self,
    ) -> None:
        # Invalid init_design_brief inputs
        with self.assertRaises(architecture_tool.ArchitectureError):
            architecture_tool.init_design_brief(
                self.root, brief_id="B1", objective="Obj", design_mode="invalid"
            )
        with self.assertRaises(architecture_tool.ArchitectureError):
            architecture_tool.init_design_brief(
                self.root, brief_id="   ", objective="Obj"
            )
        with self.assertRaises(architecture_tool.ArchitectureError):
            architecture_tool.init_design_brief(
                self.root, brief_id="B1", objective="   "
            )
        with self.assertRaises(architecture_tool.ArchitectureError):
            architecture_tool.init_design_brief(
                self.root / "missing-dir", brief_id="B1", objective="Obj"
            )

        # Render report with confirmed risk + confirmed strength and stale review check
        init_args = architecture_tool.build_parser().parse_args(
            [
                "init-project",
                "--repo",
                str(self.root),
                "--name",
                "demo",
                "--type",
                "backend-api",
                "--quality",
                "reliability",
                "--review",
                "project-architecture",
            ]
        )
        architecture_tool.init_project(init_args)
        review = architecture_tool.load_yaml(
            ROOT
            / ".architecture"
            / "reviews"
            / "2026-11-29-deps-maintenance-project-verified.yaml"
        )
        review["schema_version"] = "1.1"
        review["review"]["performed_at"] = "2020-01-01T00:00:00+00:00"
        review["review"]["commit"] = architecture_tool.current_git_commit(self.root)
        review["review"]["subject"] = {"id": "demo", "name": "demo", "repository": "."}
        review["review"]["repository_identity"] = "demo"
        review["review"]["profile_sha256"] = architecture_tool.file_sha256(
            self.root / ".architecture" / "profile.yaml"
        )
        review.pop("repository_facts", None)
        review.pop("knowledge_selection", None)
        review.pop("critical_flow_coverage", None)
        review_path = (
            self.root / ".architecture" / "reviews" / "2020-stale-verified.yaml"
        )
        architecture_tool.write_yaml(review_path, review)

        stale_report = architecture_tool.doctor_project(self.root)
        self.assertFalse(stale_report["healthy"])
        self.assertTrue(
            any("max_review_age_days" in msg for msg in stale_report["issues"]),
            stale_report["issues"],
        )

        # Render real verified reviews containing confirmed risks and strengths
        risk_report = architecture_tool.render_review_report(
            ROOT
            / ".architecture"
            / "reviews"
            / "2026-08-06-review-capability-refresh-project-verified.yaml"
        )
        self.assertIn("## Confirmed Risks", risk_report)
        self.assertIn("Impact:", risk_report)
        self.assertIn("Verification:", risk_report)

        strength_report = architecture_tool.render_review_report(
            ROOT
            / ".architecture"
            / "reviews"
            / "2026-07-29-context-precision-v2-verified.yaml"
        )
        self.assertIn("## Confirmed Strengths", strength_report)


if __name__ == "__main__":
    unittest.main()
