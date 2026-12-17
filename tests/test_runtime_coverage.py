from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "resources" / "scripts"))

import architecture_tool  # noqa: E402
import select_knowledge  # noqa: E402
from hengmu_runtime import (  # noqa: E402
    benchmark,
    cli,
    control_plane,
    decisions,
    foundation,
    gate,
    providers,
    reviews,
    selector_provenance,
)


def _load_script(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run_test_evidence = _load_script(
    "run_test_evidence", ROOT / "scripts" / "run_test_evidence.py"
)


class RuntimeCoverageTests(unittest.TestCase):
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
        (self.root / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "add", "app.py"], check=True)
        subprocess.run(
            ["git", "-C", str(self.root), "commit", "-qm", "Initial commit"],
            check=True,
        )

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _init_project(self, name: str = "demo-app") -> Path:
        args = architecture_tool.build_parser().parse_args(
            [
                "init-project",
                "--repo",
                str(self.root),
                "--name",
                name,
                "--type",
                "api-service",
                "--rule-pack",
                "project-core",
            ]
        )
        return architecture_tool.init_project(args)

    def _run_cli(self, argv: list[str]) -> tuple[int, str]:
        args = architecture_tool.build_parser().parse_args(argv)
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.run(args)
        return code, buf.getvalue()

    def test_cli_dispatch_covers_commands_and_error_guards(self) -> None:
        parser = architecture_tool.build_parser()
        # prepare-project-audit + init-project
        with patch.object(
            cli,
            "prepare_project_audit",
            side_effect=[
                (self.root / ".architecture", True),
                (self.root / ".architecture", False),
            ],
        ):
            code, out = self._run_cli(
                ["prepare-project-audit", "--repo", str(self.root)]
            )
            self.assertEqual(code, 0)
            self.assertIn("Initialized", out)
            code, out = self._run_cli(
                ["prepare-project-audit", "--repo", str(self.root)]
            )
            self.assertEqual(code, 0)
            self.assertIn("Validated existing", out)

        with patch.object(
            cli, "init_project", return_value=self.root / ".architecture"
        ):
            code, out = self._run_cli(
                ["init-project", "--repo", str(self.root), "--name", "demo"]
            )
            self.assertEqual(code, 0)
            self.assertIn("Initialized project", out)

        # init-portfolio valid & invalid horizon
        with self.assertRaisesRegex(foundation.ArchitectureError, "between 1 and 60"):
            self._run_cli(
                [
                    "init-portfolio",
                    "--root",
                    str(self.root),
                    "--name",
                    "Port",
                    "--review-horizon-months",
                    "0",
                ]
            )
        with patch.object(
            cli, "init_portfolio", return_value=self.root / ".architecture-portfolio"
        ):
            code, out = self._run_cli(
                ["init-portfolio", "--root", str(self.root), "--name", "Port"]
            )
            self.assertEqual(code, 0)
            self.assertIn("Initialized portfolio", out)

        # inspect-repository, build-profile, select-knowledge overwrite guards
        facts_out = self.root / "facts.yaml"
        with patch.object(cli, "inspect_repository", return_value={"ok": True}):
            code, _ = self._run_cli(
                [
                    "inspect-repository",
                    "--repo",
                    str(self.root),
                    "--output",
                    str(facts_out),
                ]
            )
            self.assertEqual(code, 0)
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "Refusing to overwrite"
        ):
            self._run_cli(
                [
                    "inspect-repository",
                    "--repo",
                    str(self.root),
                    "--output",
                    str(facts_out),
                ]
            )

        prof_out = self.root / "profile.yaml"
        with patch.object(cli, "build_profile", return_value={"ok": True}):
            code, _ = self._run_cli(
                ["build-profile", "--facts", str(facts_out), "--output", str(prof_out)]
            )
            self.assertEqual(code, 0)
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "Refusing to overwrite"
        ):
            self._run_cli(
                ["build-profile", "--facts", str(facts_out), "--output", str(prof_out)]
            )

        sel_out = self.root / "sel.yaml"
        ctx_out = self.root / "ctx.yaml"
        sel_out.write_text("existing: true\n", encoding="utf-8")
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "Refusing to overwrite"
        ):
            self._run_cli(
                [
                    "select-knowledge",
                    "--facts",
                    str(facts_out),
                    "--task",
                    "audit",
                    "--skill",
                    "project-architecture-audit",
                    "--output",
                    str(sel_out),
                ]
            )
        sel_out.unlink()
        ctx_out.write_text("existing: true\n", encoding="utf-8")
        with self.assertRaisesRegex(foundation.ArchitectureError, "context output"):
            self._run_cli(
                [
                    "select-knowledge",
                    "--facts",
                    str(facts_out),
                    "--task",
                    "audit",
                    "--skill",
                    "project-architecture-audit",
                    "--output",
                    str(sel_out),
                    "--context-output",
                    str(ctx_out),
                ]
            )
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "Duplicate knowledge kind budget"
        ):
            self._run_cli(
                [
                    "select-knowledge",
                    "--facts",
                    str(facts_out),
                    "--task",
                    "audit",
                    "--skill",
                    "project-architecture-audit",
                    "--kind-budget",
                    "pattern=1",
                    "--kind-budget",
                    "pattern=2",
                    "--output",
                    str(sel_out),
                ]
            )

        # validate-project / validate-portfolio
        with patch.object(cli, "validate_project", return_value=[facts_out]):
            self.assertEqual(self._run_cli(["validate-project", str(self.root)])[0], 0)
        with patch.object(cli, "validate_portfolio", return_value=[facts_out]):
            self.assertEqual(
                self._run_cli(["validate-portfolio", str(self.root)])[0], 0
            )

        # validate-review branches
        config_root = self._init_project()
        dummy = self.root / "review.yaml"
        dummy.write_text("schema_version: '1.2'\n", encoding="utf-8")
        with patch.object(architecture_tool, "validate_review", return_value={}):
            self.assertEqual(self._run_cli(["validate-review", str(dummy)])[0], 0)
            self.assertEqual(
                self._run_cli(
                    ["validate-review", str(dummy), "--allow-stale-knowledge"]
                )[0],
                0,
            )
            self.assertEqual(
                self._run_cli(
                    ["validate-review", str(dummy), "--project", str(self.root)]
                )[0],
                0,
            )
            self.assertEqual(
                self._run_cli(
                    [
                        "validate-review",
                        str(dummy),
                        "--project",
                        str(self.root),
                        "--allow-stale-knowledge",
                    ]
                )[0],
                0,
            )

        # validate-knowledge-selection / context / governance-run / coverage
        with self.assertRaisesRegex(foundation.ArchitectureError, "mutually exclusive"):
            self._run_cli(
                [
                    "validate-knowledge-selection",
                    str(dummy),
                    "--read-only",
                    "--require-current-runtime",
                ]
            )
        with patch.object(
            architecture_tool, "validate_knowledge_selection_artifact", return_value={}
        ):
            self.assertEqual(
                self._run_cli(["validate-knowledge-selection", str(dummy)])[0], 0
            )
            self.assertEqual(
                self._run_cli(
                    [
                        "validate-knowledge-selection",
                        str(dummy),
                        "--allow-stale-knowledge",
                    ]
                )[0],
                0,
            )
        with patch.object(cli, "validate_knowledge_context_artifact", return_value={}):
            self.assertEqual(
                self._run_cli(
                    [
                        "validate-knowledge-context",
                        str(dummy),
                        "--selection",
                        str(dummy),
                        "--allow-stale-knowledge",
                    ]
                )[0],
                0,
            )
            self.assertEqual(
                self._run_cli(
                    [
                        "validate-knowledge-context",
                        str(dummy),
                        "--selection",
                        str(dummy),
                    ]
                )[0],
                0,
            )
        with patch.object(cli, "validate_governance_run", return_value={}):
            self.assertEqual(
                self._run_cli(
                    ["validate-governance-run", str(dummy), "--project", str(self.root)]
                )[0],
                0,
            )

        # validate-coverage errors (candidate + incomplete)
        with (
            patch.object(
                architecture_tool,
                "validate_review",
                return_value={
                    "review": {"verification_state": "candidates"},
                    "coverage_complete": True,
                    "coverage": [],
                },
            ),
            self.assertRaisesRegex(foundation.ArchitectureError, "candidate review"),
        ):
            self._run_cli(
                [
                    "validate-coverage",
                    "--project",
                    str(self.root),
                    "--review",
                    "review.yaml",
                ]
            )
        with (
            patch.object(
                architecture_tool,
                "validate_review",
                return_value={
                    "review": {"verification_state": "verified"},
                    "coverage_complete": False,
                    "coverage": [],
                },
            ),
            self.assertRaisesRegex(foundation.ArchitectureError, "incomplete coverage"),
        ):
            self._run_cli(
                [
                    "validate-coverage",
                    "--project",
                    str(self.root),
                    "--review",
                    "review.yaml",
                ]
            )

        # fingerprint-artifact across all 5 payload kinds + missing --subject-id
        for filename, payload, extra in (
            (
                "fp-review.yaml",
                {
                    "review": {"id": "r1", "subject": {"id": "demo"}},
                    "findings": [
                        {
                            "id": "F1",
                            "rule_id": "R1",
                            "invariant": "inv",
                            "severity": "high",
                            "evidence": [{"type": "source", "path": "app.py"}],
                        }
                    ],
                },
                [],
            ),
            ("fp-dec.yaml", {"decision": {"id": "D1"}}, []),
            ("fp-plan.yaml", {"plan": {"id": "P1"}}, []),
            (
                "fp-find.yaml",
                {
                    "id": "F1",
                    "rule_id": "R1",
                    "invariant": "inv",
                    "severity": "high",
                    "evidence": [{"type": "source", "path": "app.py"}],
                },
                ["--subject-id", "demo"],
            ),
            ("fp-gen.yaml", {"hello": "world"}, []),
        ):
            p = self.root / filename
            p.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
            code, out = self._run_cli(["fingerprint-artifact", str(p), *extra])
            self.assertEqual(code, 0)
            self.assertIn("canonical_sha256", out)
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "requires --subject-id"
        ):
            self._run_cli(["fingerprint-artifact", str(self.root / "fp-find.yaml")])

        # validate-plan / design-brief / decision / history / risk / knowledge
        with patch.object(architecture_tool, "validate_plan", return_value={}):
            self.assertEqual(self._run_cli(["validate-plan", str(dummy)])[0], 0)
        with patch.object(architecture_tool, "validate_design_brief", return_value={}):
            self.assertEqual(self._run_cli(["validate-design-brief", str(dummy)])[0], 0)
        with patch.object(architecture_tool, "validate_decision", return_value={}):
            self.assertEqual(self._run_cli(["validate-decision", str(dummy)])[0], 0)
        with patch.object(cli, "validate_history_anchors", return_value={"ok": True}):
            self.assertEqual(
                self._run_cli(["validate-history-anchors", str(self.root)])[0], 0
            )
        with patch.object(cli, "validate_risk_acceptances", return_value={}):
            self.assertEqual(
                self._run_cli(["validate-risk-acceptances", str(dummy)])[0], 0
            )
        with patch.object(
            cli,
            "validate_knowledge",
            return_value={"catalogs": 1, "entries": 2, "rule_packs": 3, "providers": 4},
        ):
            self.assertEqual(self._run_cli(["validate-knowledge"])[0], 0)

        # providers, verify-signature, verify-evidence, bindings, seal, plan-exec, diff
        with patch.object(
            architecture_tool, "evidence_provider_status", return_value=[]
        ):
            self.assertEqual(
                self._run_cli(["evidence-providers", "--project", str(self.root)])[0], 0
            )
        with patch.object(
            cli,
            "run_evidence_provider",
            return_value=(
                dummy,
                {"run": {"id": "run1"}, "result": {"status": "passed", "exit_code": 0}},
            ),
        ):
            self.assertEqual(
                self._run_cli(
                    [
                        "run-evidence-provider",
                        "--project",
                        str(self.root),
                        "--provider",
                        "test-results",
                    ]
                )[0],
                0,
            )
        with patch.object(cli, "validate_evidence_run", return_value={}):
            self.assertEqual(
                self._run_cli(
                    ["validate-evidence-run", str(dummy), "--project", str(self.root)]
                )[0],
                0,
            )
        with (
            patch.object(
                architecture_tool,
                "validate_review",
                return_value={"review": {"id": "r1"}},
            ),
            self.assertRaisesRegex(
                foundation.ArchitectureError, "no artifact_signatures"
            ),
        ):
            self._run_cli(
                [
                    "verify-review-signature",
                    "--project",
                    str(self.root),
                    "--review",
                    "review.yaml",
                ]
            )
        policy_path = config_root / "gate-policy.yaml"
        policy_doc = foundation.load_yaml(policy_path)
        policy_doc["artifact_signatures"] = {
            "namespace": "hengmu",
            "allowed_signers_file": ".architecture/allowed-signers",
        }
        policy_path.write_text(
            yaml.safe_dump(policy_doc, sort_keys=False), encoding="utf-8"
        )
        with (
            patch.object(
                architecture_tool,
                "validate_review",
                return_value={"review": {"id": "r1"}},
            ),
            patch.object(cli, "verify_review_signature"),
        ):
            self.assertEqual(
                self._run_cli(
                    [
                        "verify-review-signature",
                        "--project",
                        str(self.root),
                        "--review",
                        "review.yaml",
                    ]
                )[0],
                0,
            )
        with (
            patch.object(architecture_tool, "validate_review", return_value={}),
            patch.object(architecture_tool, "verify_review_evidence", return_value=[]),
        ):
            self.assertEqual(
                self._run_cli(
                    [
                        "verify-evidence",
                        "--repo",
                        str(self.root),
                        "--review",
                        str(dummy),
                        "--include-candidates",
                    ]
                )[0],
                0,
            )
        with patch.object(cli, "review_bindings", return_value={"ok": True}):
            self.assertEqual(
                self._run_cli(
                    [
                        "review-bindings",
                        "--project",
                        str(self.root),
                        "--candidate",
                        str(dummy),
                    ]
                )[0],
                0,
            )
        with patch.object(
            cli,
            "seal_review",
            return_value={"review": {"verification_state": "verified"}},
        ):
            self.assertEqual(
                self._run_cli(
                    [
                        "seal-review",
                        "--project",
                        str(self.root),
                        "--review",
                        str(dummy),
                        "--in-place",
                    ]
                )[0],
                0,
            )
        with patch.object(cli, "plan_review_execution", return_value={"mode": "full"}):
            self.assertEqual(
                self._run_cli(
                    [
                        "plan-review-execution",
                        "--project",
                        str(self.root),
                        "--review",
                        str(dummy),
                        "--base-commit",
                        "HEAD",
                        "--scope",
                        ".",
                    ]
                )[0],
                0,
            )
        with patch.object(cli, "review_diff", return_value={"added": []}):
            self.assertEqual(
                self._run_cli(
                    ["review-diff", "--before", str(dummy), "--after", str(dummy)]
                )[0],
                0,
            )

        # decision-bindings: greenfield errors + valid greenfield + legacy 1.1 review
        brief_file = config_root / "brief.yaml"
        brief_file.write_text("schema_version: '1.1'\n", encoding="utf-8")
        sel_file = config_root / "sel.yaml"
        sel_file.write_text("schema_version: '1.4'\n", encoding="utf-8")
        with (
            patch.object(
                architecture_tool,
                "validate_design_brief",
                return_value={"schema_version": "1.1", "brief": {"status": "draft"}},
            ),
            self.assertRaisesRegex(
                foundation.ArchitectureError, "approved Design Brief"
            ),
        ):
            self._run_cli(
                [
                    "decision-bindings",
                    "--project",
                    str(self.root),
                    "--design-brief",
                    ".architecture/brief.yaml",
                ]
            )
        with (
            patch.object(
                architecture_tool,
                "validate_design_brief",
                return_value={"schema_version": "1.1", "brief": {"status": "approved"}},
            ),
            self.assertRaisesRegex(
                foundation.ArchitectureError, "require --knowledge-selection"
            ),
        ):
            self._run_cli(
                [
                    "decision-bindings",
                    "--project",
                    str(self.root),
                    "--design-brief",
                    ".architecture/brief.yaml",
                ]
            )
        with (
            patch.object(
                architecture_tool,
                "validate_design_brief",
                return_value={"schema_version": "1.1", "brief": {"status": "approved"}},
            ),
            patch.object(
                architecture_tool,
                "validate_knowledge_selection_artifact",
                return_value={
                    "selection": [{"id": "f.1", "version": "1.0.0", "sha256": "a" * 64}]
                },
            ),
        ):
            code, out = self._run_cli(
                [
                    "decision-bindings",
                    "--project",
                    str(self.root),
                    "--design-brief",
                    ".architecture/brief.yaml",
                    "--knowledge-selection",
                    ".architecture/sel.yaml",
                ]
            )
            self.assertEqual(code, 0)
            self.assertIn("greenfield", out)
        rev_file = config_root / "rev11.yaml"
        rev_file.write_text("schema_version: '1.1'\n", encoding="utf-8")
        with (
            patch.object(
                architecture_tool,
                "validate_review",
                return_value={"schema_version": "1.1", "review": {"id": "rev-11"}},
            ),
            patch.object(cli, "decision_knowledge_snapshot", return_value=[]),
        ):
            code, out = self._run_cli(
                [
                    "decision-bindings",
                    "--project",
                    str(self.root),
                    "--review",
                    ".architecture/rev11.yaml",
                ]
            )
            self.assertEqual(code, 0)
            self.assertIn("rev-11", out)

        # benchmark-score, gate variants + sarif, render-report stdout, main()
        bench_out = self.root / "bench.json"
        with patch.object(cli, "score_benchmark", return_value={"score": 1}):
            code, _ = self._run_cli(
                [
                    "benchmark-score",
                    "--ground-truth",
                    str(dummy),
                    "--run",
                    str(dummy),
                    "--output",
                    str(bench_out),
                ]
            )
            self.assertEqual(code, 0)
            self.assertTrue(bench_out.is_file())

        with self.assertRaisesRegex(foundation.ArchitectureError, "cannot be combined"):
            self._run_cli(
                ["gate", "--portfolio", str(self.root), "--decision", str(dummy)]
            )
        fake_gate_result = {
            "status": "fail",
            "review": str(dummy),
            "review_id": "rev-1",
            "subject_kind": "greenfield-decision",
            "blocking": [
                {"id": "F1", "severity": "high", "title": "Bad", "reason": "blocked"},
                {"id": "F2", "severity": "low", "title": "Minor", "reason": "warn"},
            ],
            "policy_failures": ["missing review"],
            "baselined": ["B1"],
            "waived": ["W1"],
            "accepted_risks": ["A1"],
            "expired_baseline": ["EB1"],
            "pending_baseline": ["PB1"],
            "expired_waivers": ["EW1"],
            "expired_acceptances": ["EA1"],
            "pending_acceptances": ["PA1"],
            "warnings": ["watch out"],
        }
        sarif_path = self.root / "out" / "gate.sarif"
        with patch.object(cli, "gate_portfolio", return_value=fake_gate_result):
            code, out = self._run_cli(
                [
                    "gate",
                    "--portfolio",
                    str(self.root),
                    "--sarif-output",
                    str(sarif_path),
                ]
            )
            self.assertEqual(code, 1)
            self.assertIn("Architecture gate: FAIL", out)
            self.assertIn("EXPIRED BASELINE", out)
            self.assertIn("PENDING ACCEPTANCE", out)
            sarif = json.loads(sarif_path.read_text(encoding="utf-8"))
            self.assertEqual(sarif["version"], "2.1.0")
            self.assertEqual(len(sarif["runs"][0]["results"]), 3)
        with patch.object(
            cli, "gate_greenfield", return_value={**fake_gate_result, "status": "pass"}
        ):
            self.assertEqual(
                self._run_cli(
                    [
                        "gate",
                        "--project",
                        str(self.root),
                        "--decision",
                        str(dummy),
                        "--json",
                    ]
                )[0],
                0,
            )
        with patch.object(cli, "render_review_report", return_value="# Report\n"):
            code, out = self._run_cli(["render-report", "--review", str(dummy)])
            self.assertEqual(code, 0)
            self.assertEqual(out, "# Report\n")
        with self.assertRaisesRegex(foundation.ArchitectureError, "Unknown command"):
            cli.run(
                parser.parse_args(["doctor"])
                if False
                else type("NS", (), {"command": "bogus"})()
            )

        err_buf = io.StringIO()
        with (
            patch.object(
                sys,
                "argv",
                ["architecture_tool.py", "validate-project", str(self.root / "nope")],
            ),
            redirect_stderr(err_buf),
        ):
            self.assertEqual(cli.main(), 2)
        self.assertIn("ERROR:", err_buf.getvalue())

    def test_validate_portfolio_and_project_plans_cover_error_and_valid_paths(
        self,
    ) -> None:
        args = architecture_tool.build_parser().parse_args(
            [
                "init-portfolio",
                "--root",
                str(self.root),
                "--name",
                "Demo Portfolio",
            ]
        )
        portfolio_dir = control_plane.init_portfolio(args)
        reg_path = portfolio_dir / "portfolio.yaml"
        orig_reg = foundation.load_yaml(reg_path)
        if len(orig_reg["projects"]) < 2:
            orig_reg["projects"] = [
                {
                    "id": "svc-a",
                    "name": "Service A",
                    "repository": "../svc-a",
                    "profile": "../svc-a/.architecture/profile.yaml",
                    "lifecycle": "active",
                    "owners": ["team-a"],
                    "capabilities": ["orders"],
                    "depends_on": [],
                },
                {
                    "id": "svc-b",
                    "name": "Service B",
                    "repository": "../svc-b",
                    "profile": "../svc-b/.architecture/profile.yaml",
                    "lifecycle": "active",
                    "owners": ["team-b"],
                    "capabilities": ["edge"],
                    "depends_on": ["svc-a"],
                },
            ]
            reg_path.write_text(
                yaml.safe_dump(orig_reg, sort_keys=False), encoding="utf-8"
            )
        validated = control_plane.validate_portfolio(self.root)
        self.assertTrue(validated)

        # Misconfigured risk_acceptances_file and missing file
        policy_path = portfolio_dir / "gate-policy.yaml"
        orig_policy = foundation.load_yaml(policy_path)
        bad_policy = {
            **orig_policy,
            "risk_acceptances_file": ".architecture-portfolio/other.yaml",
        }
        policy_path.write_text(
            yaml.safe_dump(bad_policy, sort_keys=False), encoding="utf-8"
        )
        with self.assertRaisesRegex(foundation.ArchitectureError, "must resolve to"):
            control_plane.validate_portfolio(self.root)
        policy_path.write_text(
            yaml.safe_dump(orig_policy, sort_keys=False), encoding="utf-8"
        )

        risk_path = portfolio_dir / "risk-acceptances.yaml"
        risk_backup = risk_path.read_text(encoding="utf-8")
        risk_path.unlink()
        with self.assertRaisesRegex(foundation.ArchitectureError, "Missing file"):
            control_plane.validate_portfolio(self.root)
        risk_path.write_text(risk_backup, encoding="utf-8")

        # Duplicate project ID & unknown depends_on
        reg_path = portfolio_dir / "portfolio.yaml"
        orig_reg = foundation.load_yaml(reg_path)
        dup_reg = json.loads(json.dumps(orig_reg))
        dup_reg["projects"][1]["id"] = dup_reg["projects"][0]["id"]
        reg_path.write_text(yaml.safe_dump(dup_reg, sort_keys=False), encoding="utf-8")
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "duplicate project IDs"
        ):
            control_plane.validate_portfolio(self.root)
        bad_dep = json.loads(json.dumps(orig_reg))
        bad_dep["projects"][0]["depends_on"] = ["ghost"]
        reg_path.write_text(yaml.safe_dump(bad_dep, sort_keys=False), encoding="utf-8")
        with self.assertRaisesRegex(foundation.ArchitectureError, "unknown IDs: ghost"):
            control_plane.validate_portfolio(self.root)
        reg_path.write_text(yaml.safe_dump(orig_reg, sort_keys=False), encoding="utf-8")

        # Portfolio review, decision, plan, and unknown artifact handling
        rev_dir = portfolio_dir / "reviews"
        brief_path = portfolio_dir / "brief.yaml"
        brief_path.write_text("schema_version: '1.0'\n", encoding="utf-8")
        (rev_dir / "01-review.yaml").write_text(
            yaml.safe_dump(
                {
                    "schema_version": "1.2",
                    "review": {
                        "id": "port-rev-1",
                        "repository_identity": orig_reg["portfolio"]["id"],
                        "verification_state": "verified",
                    },
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        (rev_dir / "02-decision.yaml").write_text(
            yaml.safe_dump(
                {
                    "schema_version": "1.2",
                    "decision": {"id": "ADR-P1", "source_review": "port-rev-1"},
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        (rev_dir / "03-gf-decision.yaml").write_text(
            yaml.safe_dump(
                {
                    "schema_version": "1.3",
                    "decision": {
                        "id": "ADR-PGF",
                        "decision_kind": "greenfield",
                        "source_context": ".architecture-portfolio/brief.yaml",
                    },
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        (rev_dir / "04-plan.yaml").write_text(
            yaml.safe_dump(
                {
                    "schema_version": "1.2",
                    "plan": {
                        "id": "PLAN-P1",
                        "source_review": "port-rev-1",
                        "source_decision": "ADR-P1",
                    },
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        (rev_dir / "05-gf-plan.yaml").write_text(
            yaml.safe_dump(
                {
                    "schema_version": "1.3",
                    "plan": {
                        "id": "PLAN-PGF",
                        "plan_kind": "greenfield-implementation",
                        "source_decision": "ADR-PGF",
                    },
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        with (
            patch.object(
                architecture_tool,
                "validate_review",
                side_effect=lambda p, **_: foundation.load_yaml(p),
            ),
            patch.object(
                architecture_tool,
                "validate_decision",
                side_effect=lambda p, **_: foundation.load_yaml(p),
            ),
            patch.object(
                architecture_tool,
                "validate_plan",
                side_effect=lambda p, **_: foundation.load_yaml(p),
            ),
        ):
            self.assertGreaterEqual(
                len(control_plane.validate_portfolio(self.root)), 10
            )
            # Unknown YAML artifact
            unknown = rev_dir / "99-unknown.yaml"
            unknown.write_text("foo: bar\n", encoding="utf-8")
            with self.assertRaisesRegex(
                foundation.ArchitectureError, "Unknown YAML artifact"
            ):
                control_plane.validate_portfolio(self.root)
            unknown.unlink()
            # Duplicate review ID
            dup_rev = rev_dir / "01b-review.yaml"
            dup_rev.write_text(
                (rev_dir / "01-review.yaml").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                foundation.ArchitectureError, "Duplicate review ID"
            ):
                control_plane.validate_portfolio(self.root)
            dup_rev.unlink()
            # Duplicate decision ID
            dup_dec = rev_dir / "02b-decision.yaml"
            dup_dec.write_text(
                (rev_dir / "02-decision.yaml").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                foundation.ArchitectureError, "Duplicate decision ID"
            ):
                control_plane.validate_portfolio(self.root)
            dup_dec.unlink()

        # Project plan validation branches (greenfield + remediation + missing links)
        config_root = self._init_project()
        proj_rev = config_root / "reviews"
        proj_brief = config_root / "brief.yaml"
        proj_brief.write_text("schema_version: '1.0'\n", encoding="utf-8")
        (proj_rev / "01-rev.yaml").write_text(
            yaml.safe_dump(
                {
                    "schema_version": "1.2",
                    "review": {"id": "R1", "verification_state": "verified"},
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        (proj_rev / "02-gf-dec.yaml").write_text(
            yaml.safe_dump(
                {
                    "schema_version": "1.3",
                    "decision": {
                        "id": "D-GF",
                        "decision_kind": "greenfield",
                        "source_context": ".architecture/brief.yaml",
                    },
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        (proj_rev / "03-gf-plan.yaml").write_text(
            yaml.safe_dump(
                {
                    "schema_version": "1.3",
                    "plan": {
                        "id": "P-GF",
                        "plan_kind": "greenfield-implementation",
                        "source_decision": "D-GF",
                    },
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        (proj_rev / "04-rem-plan.yaml").write_text(
            yaml.safe_dump(
                {
                    "schema_version": "1.2",
                    "plan": {"id": "P-REM", "source_review": "R1"},
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        with (
            patch.object(
                architecture_tool,
                "validate_review",
                side_effect=lambda p, **_: foundation.load_yaml(p),
            ),
            patch.object(
                architecture_tool,
                "validate_decision",
                side_effect=lambda p, **_: foundation.load_yaml(p),
            ),
            patch.object(
                architecture_tool,
                "validate_plan",
                side_effect=lambda p, **_: foundation.load_yaml(p),
            ),
        ):
            control_plane.validate_project(self.root)
            (proj_rev / "04-rem-plan.yaml").write_text(
                yaml.safe_dump(
                    {
                        "schema_version": "1.2",
                        "plan": {"id": "P-REM", "source_review": "MISSING"},
                    },
                    sort_keys=False,
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                foundation.ArchitectureError, "missing source review"
            ):
                control_plane.validate_project(self.root)
            (proj_rev / "04-rem-plan.yaml").unlink()
            (proj_rev / "03-gf-plan.yaml").write_text(
                yaml.safe_dump(
                    {
                        "schema_version": "1.3",
                        "plan": {
                            "id": "P-GF",
                            "plan_kind": "greenfield-implementation",
                            "source_decision": "NOPE",
                        },
                    },
                    sort_keys=False,
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                foundation.ArchitectureError, "missing Greenfield source decision"
            ):
                control_plane.validate_project(self.root)

    def test_gate_release_and_policy_failure_branches(self) -> None:
        config_root = self._init_project()
        head = foundation.current_git_commit(self.root)
        profile = foundation.load_yaml(config_root / "profile.yaml")
        review_path = config_root / "reviews" / "2026-12-16-project-verified.yaml"
        review_doc = {
            "schema_version": "1.2",
            "review": {
                "id": "rev-rel",
                "kind": "project",
                "workflow": "project-architecture",
                "repository_identity": profile["project"]["id"],
                "verification_state": "verified",
                "performed_at": "2026-12-16T10:00:00+00:00",
                "commit": head,
                "dirty_tree": False,
                "rule_packs": [
                    {"id": pack} for pack in profile["project"]["rule_packs"]
                ],
                "scope_manifest": ["."],
            },
            "findings": [],
            "evidence_sources": [],
            "tool_evidence": [],
        }
        review_path.write_text(
            yaml.safe_dump(review_doc, sort_keys=False), encoding="utf-8"
        )
        policy_path = config_root / "gate-policy.yaml"
        policy_doc = foundation.load_yaml(policy_path)
        policy_doc["stages"] = {
            "contract": True,
            "finding": True,
            "change": True,
            "release": True,
        }
        policy_doc["release_requirements"] = {
            "required_review_kinds": ["project", "mobile"],
            "required_evidence_types": ["source", "test"],
            "required_provider_ids": ["test-results"],
            "require_accepted_decisions": True,
            "require_completed_plans": True,
            "require_no_dirty_tree": True,
        }
        policy_path.write_text(
            yaml.safe_dump(policy_doc, sort_keys=False), encoding="utf-8"
        )

        fake_decisions = [
            (
                config_root / "reviews" / "d1.yaml",
                {
                    "decision": {
                        "id": "ADR-1",
                        "status": "accepted",
                        "decision_makers": ["architecture-owner"],
                    },
                    "selected_option": "refactor",
                    "problem": {"finding_ids": ["F-1"]},
                },
            ),
            (
                config_root / "reviews" / "d2.yaml",
                {
                    "decision": {
                        "id": "ADR-2",
                        "status": "accepted",
                        "decision_kind": "greenfield",
                        "decision_makers": ["architecture-owner"],
                    },
                    "selected_option": "keep-current",
                    "problem": {"finding_ids": []},
                },
            ),
            (
                config_root / "reviews" / "d3.yaml",
                {
                    "decision": {
                        "id": "ADR-3",
                        "status": "accepted",
                        "decision_makers": ["rogue-maker"],
                    },
                    "selected_option": "keep-current",
                    "problem": {"finding_ids": []},
                },
            ),
        ]
        with (
            patch.object(architecture_tool, "validate_review", return_value=review_doc),
            patch.object(
                gate,
                "completed_required_reviews",
                return_value={"project-architecture": str(review_path)},
            ),
            patch.object(
                gate, "related_governance_artifacts", return_value=(fake_decisions, [])
            ),
            patch.object(architecture_tool, "verify_review_evidence", return_value=[]),
        ):
            result = gate.gate_project(
                self.root,
                review_path,
                today=date(2026, 12, 16),
                mode="release",
            )
        self.assertEqual(result["status"], "fail")
        joined = "\n".join(result["policy_failures"])
        self.assertIn("missing trusted review kinds: mobile", joined)
        self.assertIn("requires a clean working tree", joined)
        self.assertIn("missing evidence types: source, test", joined)
        self.assertIn("missing passed provider runs: test-results", joined)
        self.assertIn("unauthorized decision maker", joined)
        self.assertIn(
            "requires a complete remediation plan (missing findings: F-1)", joined
        )
        self.assertIn("requires a complete greenfield implementation plan", joined)

        # Role separation self-compare and overlap errors
        bad_sep = json.loads(json.dumps(policy_doc))
        bad_sep["role_separation"]["separate"] = [
            {"left": "auditors", "right": "auditors"}
        ]
        policy_path.write_text(
            yaml.safe_dump(bad_sep, sort_keys=False), encoding="utf-8"
        )
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "cannot compare auditors with itself"
        ):
            gate.gate_project(
                self.root, review_path, today=date(2026, 12, 16), mode="change"
            )

        bad_overlap = json.loads(json.dumps(policy_doc))
        bad_overlap["roles"]["verifiers"] = list(bad_overlap["roles"]["auditors"])
        policy_path.write_text(
            yaml.safe_dump(bad_overlap, sort_keys=False), encoding="utf-8"
        )
        with self.assertRaisesRegex(foundation.ArchitectureError, "requires separate"):
            gate.gate_project(
                self.root, review_path, today=date(2026, 12, 16), mode="change"
            )

    def test_foundation_selector_reviews_and_run_test_evidence_edges(self) -> None:
        # foundation edge helpers
        self.assertEqual(foundation.slugify("a"), "a-app")
        self.assertEqual(
            foundation.normalize_git_repository("git@github.com:Qingye-Lab/Hengmu.git"),
            "https://github.com/qingye-lab/hengmu",
        )
        self.assertEqual(
            foundation.normalize_git_repository(
                "ssh://git@github.com/qingye-lab/hengmu.git"
            ),
            "https://github.com/qingye-lab/hengmu",
        )
        with self.assertRaisesRegex(foundation.ArchitectureError, "Invalid timestamp"):
            foundation.parse_timestamp("not-a-timestamp", "performed_at")
        with self.assertRaisesRegex(foundation.ArchitectureError, "timezone"):
            foundation.parse_timestamp("2026-12-16T00:00:00", "performed_at")
        with self.assertRaisesRegex(foundation.ArchitectureError, "Invalid date"):
            foundation.parse_date("bad-date", "expires_on")
        with self.assertRaisesRegex(foundation.ArchitectureError, "Missing file"):
            foundation.load_yaml(self.root / "missing.yaml")
        bad_yaml = self.root / "bad.yaml"
        bad_yaml.write_text("a: [1, 2\n", encoding="utf-8")
        with self.assertRaisesRegex(foundation.ArchitectureError, "Invalid YAML"):
            foundation.load_yaml(bad_yaml)
        list_yaml = self.root / "list.yaml"
        list_yaml.write_text("- 1\n- 2\n", encoding="utf-8")
        with self.assertRaisesRegex(foundation.ArchitectureError, "YAML mapping"):
            foundation.load_yaml(list_yaml)
        intkey_yaml = self.root / "intkey.yaml"
        intkey_yaml.write_text("1: value\n", encoding="utf-8")
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "string mapping keys"
        ):
            foundation.load_yaml(intkey_yaml)
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "Missing bundled schema"
        ):
            foundation.load_schema("no-such-schema.json")

        # archived_knowledge_index error branches
        head = foundation.current_git_commit(self.root)
        with (
            patch.object(
                selector_provenance, "git_blob_bytes", return_value=b"not: [yaml"
            ),
            self.assertRaisesRegex(foundation.ArchitectureError, "manifest is invalid"),
        ):
            selector_provenance.archived_knowledge_index(self.root, head)
        with (
            patch.object(
                selector_provenance, "git_blob_bytes", return_value=b"packs: bad\n"
            ),
            self.assertRaisesRegex(foundation.ArchitectureError, "manifest is invalid"),
        ):
            selector_provenance.archived_knowledge_index(self.root, head)
        with (
            patch.object(
                selector_provenance,
                "git_blob_bytes",
                return_value=b"packs:\n  - path: ../escape\n",
            ),
            self.assertRaisesRegex(
                foundation.ArchitectureError, "escapes the Knowledge root"
            ),
        ):
            selector_provenance.archived_knowledge_index(self.root, head)
        manifest_ok = b"packs:\n  - path: foundations\n"
        for blob_content, expected_err in (
            (b"\xff\xfe", "not UTF-8"),
            (b"no frontmatter\n", "no frontmatter"),
            (b"---\nbad: [yaml\n---\n", "frontmatter is invalid"),
            (b"---\nid: only-id\n---\n", "metadata is incomplete"),
            (
                (
                    b"---\nid: k1\nversion: '1.0.0'\n"
                    b"kind: foundation\nmaturity: 123\n---\n"
                ),
                "maturity is invalid",
            ),
        ):
            with (
                patch.object(
                    selector_provenance, "git_blob_bytes", return_value=manifest_ok
                ),
                patch.object(
                    selector_provenance,
                    "git_output",
                    return_value="resources/knowledge/foundations/a.md\n",
                ),
                patch.object(
                    selector_provenance,
                    "git_blobs_bytes",
                    return_value={"resources/knowledge/foundations/a.md": blob_content},
                ),
                self.assertRaisesRegex(foundation.ArchitectureError, expected_err),
            ):
                selector_provenance.archived_knowledge_index(self.root, head)

        # verify_review_evidence branches (runtime/history/document + git errors)
        base_review = {
            "schema_version": "1.2",
            "review": {
                "id": "r-ev",
                "repository_identity": "demo",
                "commit": head,
                "verification_state": "verified",
                "subject": {"id": "demo"},
            },
            "findings": [
                {
                    "id": "F1",
                    "verification": {"status": "confirmed"},
                    "evidence": [
                        {"type": "runtime"},
                        {"type": "history"},
                        {"type": "document"},
                        {
                            "type": "source",
                            "path": "app.py",
                            "commit": head,
                            "line_start": 1,
                            "line_end": 1,
                            "symbol": "VALUE",
                            "excerpt": "VALUE = 1",
                        },
                    ],
                }
            ],
        }
        resolved = reviews.verify_review_evidence(base_review, self.root)
        self.assertEqual(len(resolved), 4)
        self.assertEqual(resolved[0]["status"], "not-resolved")
        self.assertEqual(resolved[3]["status"], "resolved")

        for bad_ev, err in (
            (
                {"type": "source", "path": "app.py", "commit": "not-a-sha"},
                "requires a repository path and Git commit",
            ),
            (
                {
                    "type": "source",
                    "path": "app.py",
                    "commit": head,
                    "repository": "other",
                },
                "does not match review subject",
            ),
            (
                {"type": "source", "path": "../app.py", "commit": head},
                "escapes repository",
            ),
            (
                {"type": "source", "path": "missing.py", "commit": head},
                "cannot resolve",
            ),
            (
                {
                    "type": "source",
                    "path": "app.py",
                    "commit": head,
                    "blob_sha": "0" * 40,
                },
                "blob SHA changed",
            ),
            (
                {
                    "type": "source",
                    "path": "app.py",
                    "commit": head,
                    "line_start": 1,
                    "line_end": 99,
                },
                "line range is invalid",
            ),
            (
                {
                    "type": "source",
                    "path": "app.py",
                    "commit": head,
                    "symbol": "MISSING",
                },
                "is absent at",
            ),
            (
                {
                    "type": "source",
                    "path": "app.py",
                    "commit": head,
                    "excerpt": "WRONG",
                },
                "excerpt is absent",
            ),
            (
                {
                    "type": "source",
                    "path": "app.py",
                    "commit": head,
                    "excerpt": "VALUE = 1",
                    "excerpt_sha256": "0" * 64,
                },
                "excerpt hash does not match",
            ),
        ):
            bad_rev = json.loads(json.dumps(base_review))
            bad_rev["findings"][0]["evidence"] = [bad_ev]
            with self.assertRaisesRegex(foundation.ArchitectureError, err):
                reviews.verify_review_evidence(bad_rev, self.root)

        # scripts/run_test_evidence.py main() happy path & existing file refusal
        junit_out = self.root / "junit.xml"

        def fake_pytest(
            cmd: list[str], **_kw: object
        ) -> subprocess.CompletedProcess[str]:
            junit_out.write_text(
                '<testsuite name="t" hostname="secret-box" tests="1">'
                '<testcase name="a"/></testsuite>',
                encoding="utf-8",
            )
            return subprocess.CompletedProcess(cmd, 0)

        with (
            patch.object(
                sys, "argv", ["run_test_evidence.py", f"--junitxml={junit_out}"]
            ),
            patch.object(run_test_evidence.subprocess, "run", side_effect=fake_pytest),
        ):
            self.assertEqual(run_test_evidence.main(), 0)
        self.assertNotIn("secret-box", junit_out.read_text(encoding="utf-8"))
        with (
            patch.object(
                sys, "argv", ["run_test_evidence.py", f"--junitxml={junit_out}"]
            ),
            redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit),
        ):
            run_test_evidence.main()

        # providers.validate_provider_content malformed JSON/SARIF/JUnit edges
        self.assertEqual(
            providers.validate_provider_content("json", b"null")[0], "invalid"
        )
        self.assertEqual(
            providers.validate_provider_content("sarif", b'{"runs": "bad"}')[0],
            "invalid",
        )
        self.assertEqual(
            providers.validate_provider_content("junit", b"<wrong/>")[0], "invalid"
        )

    def test_reviews_diff_bindings_governance_run_and_coverage_binding(self) -> None:
        config_root = self._init_project()
        head = foundation.current_git_commit(self.root)
        app_blob = foundation.git_output(self.root, "rev-parse", f"{head}:app.py")

        # validate_governance_run: valid + escape + duplicate ID/path errors
        gov_path = config_root / "gov-run.yaml"
        gov_doc = {
            "schema_version": "1.0",
            "run": {
                "id": "run-1",
                "workflow": "project-architecture-audit",
                "started_at": "2026-12-16T10:00:00+00:00",
                "completed_at": "2026-12-16T10:05:00+00:00",
                "source": {"repository": "demo", "commit": head, "scope": ["."]},
                "selected_knowledge": [
                    {
                        "id": "k1",
                        "path": "resources/knowledge/a.md",
                        "sha256": "a" * 64,
                    }
                ],
                "tools_used": [
                    {
                        "id": "t1",
                        "path": "resources/scripts/architecture_tool.py",
                        "sha256": "b" * 64,
                    }
                ],
                "artifacts_written": [
                    {
                        "path": ".architecture/reviews/r1.yaml",
                        "sha256": "c" * 64,
                    }
                ],
                "status": "completed",
            },
        }
        gov_path.write_text(yaml.safe_dump(gov_doc, sort_keys=False), encoding="utf-8")
        with patch.object(architecture_tool, "validate_data"):
            reviews.validate_governance_run(gov_path, project_root=self.root)
            for mutator, err in (
                (
                    lambda d: d["run"]["source"]["scope"].append("../escape"),
                    "escapes repository",
                ),
                (
                    lambda d: d["run"]["selected_knowledge"].append(
                        {
                            "id": "k1",
                            "path": "resources/knowledge/b.md",
                            "sha256": "a" * 64,
                        }
                    ),
                    "repeats an ID",
                ),
                (
                    lambda d: d["run"]["selected_knowledge"].append(
                        {
                            "id": "k2",
                            "path": "resources/knowledge/a.md",
                            "sha256": "a" * 64,
                        }
                    ),
                    "repeats a path",
                ),
                (
                    lambda d: d["run"]["artifacts_written"].append(
                        {"path": ".architecture/reviews/r1.yaml", "sha256": "d" * 64}
                    ),
                    "repeats a path in run.artifacts_written",
                ),
            ):
                bad = json.loads(json.dumps(gov_doc))
                mutator(bad)
                gov_path.write_text(
                    yaml.safe_dump(bad, sort_keys=False), encoding="utf-8"
                )
                with self.assertRaisesRegex(foundation.ArchitectureError, err):
                    reviews.validate_governance_run(gov_path, project_root=self.root)

        # validate_coverage_evidence_binding error paths
        good_item = {
            "path": "app.py",
            "commit": head,
            "blob_sha": app_blob,
            "line_start": 1,
            "line_end": 1,
        }
        reviews.validate_coverage_evidence_binding(good_item, self.root, head, "cov")
        for overrides, err in (
            ({"path": "../app.py"}, "escapes the repository"),
            ({"blob_sha": "0" * 40}, "blob SHA does not match"),
            ({"line_start": 1, "line_end": 99}, "line range is invalid"),
        ):
            with self.assertRaisesRegex(foundation.ArchitectureError, err):
                reviews.validate_coverage_evidence_binding(
                    {**good_item, **overrides}, self.root, head, "cov"
                )

        # review_diff with project_root, unchanged finding, subject & kind mismatch
        rev_a_path = config_root / "reviews" / "a.yaml"
        rev_b_path = config_root / "reviews" / "b.yaml"
        finding = {
            "id": "F1",
            "kind": "risk",
            "rule_id": "PROJECT.BOUNDARY.001",
            "title": "Boundary",
            "invariant": "inv",
            "severity": "medium",
            "confidence": 0.9,
            "verification": {"status": "confirmed"},
            "status": "open",
            "evidence": [{"type": "source", "path": "app.py"}],
        }
        rev_a = {
            "review": {
                "id": "r-a",
                "kind": "project",
                "subject": {"id": "demo-app"},
                "performed_at": "2026-12-16T00:00:00+00:00",
                "commit": head,
            },
            "findings": [finding],
            "coverage": [
                {
                    "rule_id": "PROJECT.BOUNDARY.001",
                    "status": "assessed",
                    "finding_ids": ["F1"],
                }
            ],
        }
        rev_a_path.write_text(yaml.safe_dump(rev_a, sort_keys=False), encoding="utf-8")
        rev_b_path.write_text(yaml.safe_dump(rev_a, sort_keys=False), encoding="utf-8")
        with patch.object(
            architecture_tool,
            "validate_review",
            side_effect=lambda p, **_: foundation.load_yaml(p),
        ):
            diff = reviews.review_diff(
                Path(".architecture/reviews/a.yaml"),
                Path(".architecture/reviews/b.yaml"),
                project_root=self.root,
            )
            self.assertEqual(diff["unchanged"], ["F1"])
            bad_subj = json.loads(json.dumps(rev_a))
            bad_subj["review"]["subject"]["id"] = "other"
            rev_b_path.write_text(
                yaml.safe_dump(bad_subj, sort_keys=False), encoding="utf-8"
            )
            with self.assertRaisesRegex(foundation.ArchitectureError, "same subject"):
                reviews.review_diff(rev_a_path, rev_b_path)
            bad_kind = json.loads(json.dumps(rev_a))
            bad_kind["review"]["kind"] = "mobile"
            rev_b_path.write_text(
                yaml.safe_dump(bad_kind, sort_keys=False), encoding="utf-8"
            )
            with self.assertRaisesRegex(
                foundation.ArchitectureError, "same review kind"
            ):
                reviews.review_diff(rev_a_path, rev_b_path)

        # review_bindings happy path + verified-rejection + unknown-pack rejection
        cand = {
            "review": {
                "id": "r-cand",
                "kind": "project",
                "subject": {"id": "demo-app"},
                "verification_state": "candidates",
                "rule_packs": [{"id": "project-core"}],
            },
            "findings": [finding],
        }
        cand_path = config_root / "reviews" / "cand.yaml"
        cand_path.write_text(yaml.safe_dump(cand, sort_keys=False), encoding="utf-8")
        with patch.object(
            architecture_tool,
            "validate_review",
            side_effect=lambda p, **_: foundation.load_yaml(p),
        ):
            bindings = reviews.review_bindings(
                self.root, Path(".architecture/reviews/cand.yaml")
            )
            self.assertEqual(bindings["source_candidate"]["review_id"], "r-cand")
            self.assertIn("F1", bindings["finding_fingerprints"])
            cand_ver = json.loads(json.dumps(cand))
            cand_ver["review"]["verification_state"] = "verified"
            cand_path.write_text(
                yaml.safe_dump(cand_ver, sort_keys=False), encoding="utf-8"
            )
            with self.assertRaisesRegex(
                foundation.ArchitectureError, "require a candidate"
            ):
                reviews.review_bindings(self.root, cand_path)
            cand_unk = json.loads(json.dumps(cand))
            cand_unk["review"]["rule_packs"] = [{"id": "unknown-pack"}]
            cand_path.write_text(
                yaml.safe_dump(cand_unk, sort_keys=False), encoding="utf-8"
            )
            with self.assertRaisesRegex(
                foundation.ArchitectureError, "absent from project profile"
            ):
                reviews.review_bindings(self.root, cand_path)

        # verify_review_evidence tool branch (valid, hash mismatch, provider mismatch)
        ev_file = config_root / "ev.yaml"
        ev_file.write_text("schema_version: '1.2'\n", encoding="utf-8")
        ev_sha = foundation.file_sha256(ev_file)
        tool_rev = {
            "schema_version": "1.2",
            "review": {
                "id": "r-tool",
                "repository_identity": "demo",
                "commit": head,
                "verification_state": "verified",
                "subject": {"id": "demo"},
            },
            "findings": [
                {
                    "id": "F-TOOL",
                    "verification": {"status": "confirmed"},
                    "evidence": [
                        {
                            "type": "tool",
                            "provider_id": "test-results",
                            "provider_run": ".architecture/ev.yaml",
                            "provider_run_sha256": ev_sha,
                        }
                    ],
                }
            ],
        }
        with patch.object(
            reviews,
            "validate_evidence_run",
            return_value={"run": {"provider_id": "test-results"}},
        ):
            res = reviews.verify_review_evidence(tool_rev, self.root)
            self.assertEqual(res[0]["provider_id"], "test-results")
        with (
            patch.object(
                reviews,
                "validate_evidence_run",
                return_value={"run": {"provider_id": "other-provider"}},
            ),
            self.assertRaisesRegex(foundation.ArchitectureError, "does not match run"),
        ):
            reviews.verify_review_evidence(tool_rev, self.root)
        tool_rev["findings"][0]["evidence"][0]["provider_run_sha256"] = "0" * 64
        with self.assertRaisesRegex(foundation.ArchitectureError, "provider run hash"):
            reviews.verify_review_evidence(tool_rev, self.root)

    def test_providers_validate_run_errors_and_benchmark_contracts(self) -> None:
        config_root = self._init_project("hengmu")
        head = foundation.current_git_commit(self.root)
        script_path = self.root / "scripts" / "run_tool.py"
        script_path.parent.mkdir(exist_ok=True)
        script_path.write_text(
            "#!/usr/bin/env python3\nprint('ok')\n", encoding="utf-8"
        )
        script_path.chmod(0o755)
        prov_cfg_path = config_root / "evidence-providers.yaml"
        prov_cfg = foundation.load_yaml(prov_cfg_path)
        for item in prov_cfg["providers"]:
            if item["id"] == "test-results":
                item["enabled"] = True
                item["command"] = [
                    "scripts/run_tool.py",
                    "--junitxml={evidence_output}",
                ]
                item["output_source"] = "file"
                item["result_path"] = "{evidence_output}"
                item["dependency_inputs"] = ["app.py"]
                item["cache_mode"] = "isolated"
        prov_cfg_path.write_text(
            yaml.safe_dump(prov_cfg, sort_keys=False), encoding="utf-8"
        )
        catalog_path, catalog_providers = providers.load_evidence_provider_catalog()
        provider_def = catalog_providers["test-results"]
        _, configured = providers.validate_evidence_provider_config(prov_cfg_path)
        cfg = configured["test-results"]
        ev_dir = config_root / "evidence"
        ev_dir.mkdir(exist_ok=True)
        run_yaml = ev_dir / "run1.yaml"
        out_stdout = ev_dir / "run1.stdout"
        out_stderr = ev_dir / "run1.stderr"
        out_result = ev_dir / "run1.result"
        out_stdout.write_bytes(b"ok\n")
        out_stderr.write_bytes(b"")
        junit_bytes = (
            b'<testsuite tests="1" failures="0" errors="0">'
            b'<testcase name="t"/></testsuite>'
        )
        out_result.write_bytes(junit_bytes)
        deps = providers.provider_dependency_inputs(self.root, ["app.py"])
        base_run = {
            "schema_version": "1.2",
            "run": {
                "id": "run1",
                "provider_id": "test-results",
                "provider_catalog_sha256": foundation.file_sha256(catalog_path),
                "provider_definition_sha256": foundation.canonical_sha256(provider_def),
                "provider_config_sha256": foundation.canonical_sha256(cfg),
                "evidence_type": provider_def["evidence_type"],
                "trust": provider_def["trust"],
                "project_id": "hengmu",
                "repository_identity": "hengmu",
                "commit": head,
                "dirty_tree": False,
                "completed_commit": head,
                "dirty_tree_after": False,
                "started_at": "2026-12-16T10:00:00+00:00",
                "completed_at": "2026-12-16T10:01:00+00:00",
                "command": [
                    "scripts/run_tool.py",
                    "--junitxml=.architecture/evidence/run1.result",
                ],
                "executable": "scripts/run_tool.py",
                "executable_sha256": foundation.file_sha256(script_path),
                "detect_matches": ["app.py"],
                "output_source": "file",
                "timeout_seconds": cfg["timeout_seconds"],
                "success_exit_codes": cfg["success_exit_codes"],
                "environment_names": ["PATH", "HOME"],
                "dependency_inputs_before": deps,
                "dependency_inputs_after": deps,
                "cache_mode": "isolated",
            },
            "result": {
                "status": "passed",
                "exit_code": 0,
                "output_format": "junit",
                "content_validation": "valid",
                "stdout": {
                    "path": ".architecture/evidence/run1.stdout",
                    "bytes": 3,
                    "sha256": foundation.sha256_bytes(b"ok\n"),
                },
                "stderr": {
                    "path": ".architecture/evidence/run1.stderr",
                    "bytes": 0,
                    "sha256": foundation.sha256_bytes(b""),
                },
                "structured_output": {
                    "path": ".architecture/evidence/run1.result",
                    "bytes": len(junit_bytes),
                    "sha256": foundation.sha256_bytes(junit_bytes),
                },
            },
        }
        run_yaml.write_text(yaml.safe_dump(base_run, sort_keys=False), encoding="utf-8")
        providers.validate_evidence_run(run_yaml, self.root, require_passed=True)

        mutations: list[tuple[object, str]] = [
            (
                lambda d: d["run"].update({"project_id": "other"}),
                "project_id does not match",
            ),
            (
                lambda d: d["run"].update({"repository_identity": "other"}),
                "repository_identity does not match",
            ),
            (
                lambda d: d["run"].update({"provider_id": "unknown-p"}),
                "unknown evidence provider",
            ),
            (
                lambda d: d["run"].update({"provider_catalog_sha256": "0" * 64}),
                "catalog hash is stale",
            ),
            (
                lambda d: d["run"].update({"provider_definition_sha256": "0" * 64}),
                "definition hash is stale",
            ),
            (
                lambda d: d["run"].update({"provider_config_sha256": "0" * 64}),
                "configuration hash is stale",
            ),
            (
                lambda d: d["run"].update({"evidence_type": "security"}),
                "evidence type does not match",
            ),
            (
                lambda d: d["run"].update({"trust": "heuristic"}),
                "trust does not match",
            ),
            (
                lambda d: d["run"].update({"cache_mode": "unbound"}),
                "cache mode does not match",
            ),
            (
                lambda d: d["run"].update({"output_source": "stdout"}),
                "output source does not match",
            ),
            (
                lambda d: d["run"].update({"timeout_seconds": 1}),
                "timeout does not match",
            ),
            (
                lambda d: d["run"].update({"success_exit_codes": [1]}),
                "exit codes do not match",
            ),
            (
                lambda d: d["run"].update({"executable_sha256": "0" * 64}),
                "executable hash is stale",
            ),
            (
                lambda d: d["run"]["environment_names"].append("SECRET_TOKEN"),
                "non-allowlisted environment",
            ),
            (
                lambda d: d["run"].update(
                    {"command": ["scripts/run_tool.py", "--bad"]}
                ),
                "command does not match",
            ),
            (
                lambda d: d["run"].update(
                    {"completed_at": "2026-12-16T09:00:00+00:00"}
                ),
                "completes before it starts",
            ),
            (
                lambda d: d["result"]["stdout"].update({"bytes": 999}),
                "byte count does not match",
            ),
            (
                lambda d: d["result"]["stdout"].update({"sha256": "0" * 64}),
                "output hash does not match",
            ),
            (
                lambda d: d["result"].pop("structured_output"),
                "no structured_output record",
            ),
            (
                lambda d: d["result"]["structured_output"].update(
                    {"path": ".architecture/evidence/other.result"}
                ),
                "not run-scoped",
            ),
            (
                lambda d: d["result"]["structured_output"].update({"bytes": 999}),
                "structured output byte count",
            ),
            (
                lambda d: d["result"]["structured_output"].update({"sha256": "0" * 64}),
                "structured output hash",
            ),
            (
                lambda d: d["result"].update({"content_validation": "invalid"}),
                "content validation result",
            ),
            (
                lambda d: d["result"].update({"content_error": "bogus"}),
                "content validation error",
            ),
            (
                lambda d: d["result"].update({"output_format": "sarif"}),
                "output format does not match",
            ),
            (
                lambda d: d["result"].update({"status": "failed"}),
                "status does not match",
            ),
            (lambda d: d["run"].update({"dirty_tree": True}), "dirty working tree"),
            (
                lambda d: d["run"].update({"dirty_tree_after": True}),
                "changed the working tree",
            ),
            (
                lambda d: d["run"].update({"completed_commit": "0" * 40}),
                "changed HEAD",
            ),
        ]
        with patch.object(architecture_tool, "validate_data"):
            for mutator, expected_err in mutations:
                mutated = json.loads(json.dumps(base_run))
                mutator(mutated)  # type: ignore[operator]
                run_yaml.write_text(
                    yaml.safe_dump(mutated, sort_keys=False), encoding="utf-8"
                )
                with self.assertRaisesRegex(foundation.ArchitectureError, expected_err):
                    providers.validate_evidence_run(
                        run_yaml, self.root, require_passed=True
                    )

        # benchmark helper & ablation contract edge cases
        self.assertFalse(benchmark.benchmark_evidence_valid(self.root, []))
        self.assertFalse(
            benchmark.benchmark_evidence_valid(
                self.root,
                [{"path": "../app.py", "line_start": 1, "line_end": 1, "excerpt": "x"}],
            )
        )
        self.assertFalse(
            benchmark.benchmark_evidence_valid(
                self.root,
                [
                    {
                        "path": "missing.py",
                        "line_start": 1,
                        "line_end": 1,
                        "excerpt": "x",
                    }
                ],
            )
        )
        self.assertFalse(
            benchmark.benchmark_evidence_valid(
                self.root,
                [
                    {
                        "path": "app.py",
                        "line_start": 1,
                        "line_end": 99,
                        "excerpt": "VALUE",
                    }
                ],
            )
        )
        self.assertFalse(
            benchmark.benchmark_evidence_valid(
                self.root,
                [{"path": "app.py", "line_start": 1, "line_end": 1, "excerpt": "NOPE"}],
            )
        )
        self.assertEqual(
            benchmark.benchmark_context_text_parts("---\nunterminated", "a.md"),
            ("", "---\nunterminated"),
        )
        with self.assertRaisesRegex(foundation.ArchitectureError, "repeats treatment"):
            benchmark.benchmark_context_treatment_map(
                {
                    "treatments": [
                        {"condition": "base", "skill": "s"},
                        {"condition": "base", "skill": "s"},
                    ]
                }
            )
        with self.assertRaisesRegex(foundation.ArchitectureError, "must not load"):
            benchmark.validate_benchmark_ablation_contract(
                {
                    "treatments": [
                        {
                            "condition": "base",
                            "skill": "s",
                            "knowledge_basis": "none",
                            "skill_metadata": ["a"],
                            "skill_body": [],
                            "references": [],
                            "knowledge": [],
                        },
                        {
                            "condition": "full",
                            "skill": "s",
                            "knowledge_basis": "workflow-required",
                            "knowledge": ["k1"],
                        },
                        {
                            "condition": "compressed",
                            "skill": "s",
                            "knowledge_basis": "workflow-required",
                            "knowledge": ["k1"],
                        },
                    ]
                },
                skills={"s"},
            )
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "declare workflow-required"
        ):
            benchmark.validate_benchmark_ablation_contract(
                {
                    "treatments": [
                        {
                            "condition": "base",
                            "skill": "s",
                            "knowledge_basis": "none",
                            "skill_metadata": [],
                            "skill_body": [],
                            "references": [],
                            "knowledge": [],
                        },
                        {
                            "condition": "full",
                            "skill": "s",
                            "knowledge_basis": "none",
                            "knowledge": [],
                        },
                        {
                            "condition": "compressed",
                            "skill": "s",
                            "knowledge_basis": "workflow-required",
                            "knowledge": [],
                        },
                    ]
                },
                skills={"s"},
            )
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "identical Knowledge"
        ):
            benchmark.validate_benchmark_ablation_contract(
                {
                    "treatments": [
                        {
                            "condition": "base",
                            "skill": "s",
                            "knowledge_basis": "none",
                            "skill_metadata": [],
                            "skill_body": [],
                            "references": [],
                            "knowledge": [],
                        },
                        {
                            "condition": "full",
                            "skill": "s",
                            "knowledge_basis": "workflow-required",
                            "knowledge": ["k1"],
                        },
                        {
                            "condition": "compressed",
                            "skill": "s",
                            "knowledge_basis": "workflow-required",
                            "knowledge": ["k2"],
                        },
                    ]
                },
                skills={"s"},
            )

    def test_decisions_and_gate_helper_guards(self) -> None:
        dec_path = self.root / "dec.yaml"
        with self.assertRaisesRegex(foundation.ArchitectureError, "normalized"):
            decisions.validate_project_file_binding(
                dec_path, {"path": "../app.py", "sha256": "0" * 64}, self.root, "f"
            )
        target_f = self.root / "app.py"
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "hash does not match"
        ):
            decisions.validate_project_file_binding(
                dec_path, {"path": "app.py", "sha256": "0" * 64}, self.root, "f"
            )
        decisions.validate_project_file_binding(
            dec_path,
            {"path": "app.py", "sha256": foundation.file_sha256(target_f)},
            self.root,
            "f",
        )
        evo_md = self.root / "evo.md"
        evo_md.write_text("# Incomplete\n\n## Current baseline\n", encoding="utf-8")
        for evo_data, err in (
            (
                {
                    "decision": {"assessment_kind": "standard"},
                    "evolution_assessment": {"disposition": "defer"},
                },
                "requires decision.assessment_kind technology-evolution",
            ),
            (
                {"decision": {"assessment_kind": "technology-evolution"}},
                "requires an evolution_assessment binding",
            ),
            (
                {
                    "decision": {"assessment_kind": "technology-evolution"},
                    "selected_option": "keep-current",
                    "evolution_assessment": {"disposition": "adopt"},
                },
                "cannot use an adopt disposition",
            ),
            (
                {
                    "decision": {"assessment_kind": "technology-evolution"},
                    "selected_option": "upgrade",
                    "evolution_assessment": {"disposition": "defer"},
                },
                "requires an adopt disposition",
            ),
            (
                {
                    "decision": {"assessment_kind": "technology-evolution"},
                    "selected_option": "keep-current",
                    "evolution_assessment": {
                        "disposition": "defer",
                        "path": "evo.md",
                        "sha256": foundation.file_sha256(evo_md),
                    },
                },
                "missing sections",
            ),
        ):
            with self.assertRaisesRegex(foundation.ArchitectureError, err):
                decisions.validate_evolution_assessment_binding(
                    dec_path, evo_data, self.root
                )
        config_root = self._init_project()
        rev_dir = config_root / "reviews"
        rev_path = rev_dir / "r1.yaml"
        rev_doc = {"review": {"id": "rev-1"}}
        dec_doc = {
            "schema_version": "1.2",
            "decision": {"id": "ADR-DUP", "source_review": "rev-1"},
        }
        (rev_dir / "d1.yaml").write_text(
            yaml.safe_dump(dec_doc, sort_keys=False), encoding="utf-8"
        )
        (rev_dir / "d2.yaml").write_text(
            yaml.safe_dump(dec_doc, sort_keys=False), encoding="utf-8"
        )
        with (
            patch.object(architecture_tool, "validate_data"),
            patch.object(
                architecture_tool,
                "validate_decision",
                side_effect=lambda p, **_: foundation.load_yaml(p),
            ),
            self.assertRaisesRegex(
                foundation.ArchitectureError, "Duplicate architecture decision ID"
            ),
        ):
            gate.related_governance_artifacts(config_root, rev_path, rev_doc)

        policy_path = config_root / "gate-policy.yaml"
        orig_policy = foundation.load_yaml(policy_path)
        with patch.object(architecture_tool, "validate_data"):
            for mutator, err in (
                (lambda p: p.update({"schema_version": "1.0"}), "uses legacy schema"),
                (lambda p: p.pop("stages"), "trusted policy is missing"),
                (
                    lambda p: p["block"].update({"statuses": ["open"]}),
                    "must include accepted-risk",
                ),
            ):
                bad_p = json.loads(json.dumps(orig_policy))
                mutator(bad_p)
                policy_path.write_text(
                    yaml.safe_dump(bad_p, sort_keys=False), encoding="utf-8"
                )
                with self.assertRaisesRegex(foundation.ArchitectureError, err):
                    gate.gate_project(
                        self.root, rev_path, today=date(2026, 12, 16), mode="change"
                    )

    def test_validate_review_and_design_brief_and_decision_mutation_guards(
        self,
    ) -> None:
        config_root = self._init_project("demo-app")
        head = foundation.current_git_commit(self.root)

        # 1) validate_review table-driven semantic guards
        finding_ev = [{"type": "source", "path": "app.py", "commit": head}]
        base_finding = {
            "id": "F-1",
            "kind": "risk",
            "rule_id": "PROJECT.BOUNDARY.001",
            "title": "Risk",
            "invariant": "inv",
            "severity": "high",
            "confidence": 0.9,
            "status": "open",
            "found_by": ["architecture-auditor"],
            "verification": {
                "status": "confirmed",
                "level": "V2",
                "verifier": "architecture-verifier",
                "verified_at": "2026-12-16T10:00:00+00:00",
                "method": "source-inspection",
                "reason": "verified",
            },
            "evidence": finding_ev,
            "evidence_level": "verified-source",
            "evidence_fingerprint": foundation.canonical_sha256(finding_ev),
            "fact_inference_boundary": {"facts": ["f"], "inferences": ["i"]},
            "applicability": "all",
            "source_candidate_ids": ["F-1"],
            "rule_pack_version": "1.0.0",
            "staleness_state": "fresh",
            "quality_attribute_impacts": ["maintainability"],
            "decision_references": [],
        }
        base_finding["fingerprint"] = foundation.finding_fingerprint(
            "demo-app", base_finding
        )
        base_rev = {
            "schema_version": "1.2",
            "review": {
                "id": "rev-1",
                "kind": "project",
                "workflow": "project-architecture",
                "subject": {"id": "demo-app", "name": "Demo", "repository": "."},
                "performed_at": "2026-12-16T10:00:00+00:00",
                "commit": head,
                "scope": ["."],
                "verification_state": "verified",
                "reviewers": ["architecture-verifier"],
                "repository_identity": "demo-app",
                "profile": ".architecture/profile.yaml",
                "profile_sha256": foundation.file_sha256(config_root / "profile.yaml"),
                "dirty_tree": False,
                "rule_packs": [
                    {"id": "project-core", "version": "1.0.0", "sha256": "a" * 64}
                ],
                "scope_manifest": ["."],
                "verification_run": {
                    "started_at": "2026-12-16T10:00:00+00:00",
                    "completed_at": "2026-12-16T10:01:00+00:00",
                },
                "source_candidate": {
                    "path": ".architecture/reviews/cand.yaml",
                    "review_id": "rev-cand",
                    "sha256": "a" * 64,
                },
            },
            "summary": {
                "architecture": "ok",
                "raw_findings": 1,
                "confirmed": 1,
                "rejected": 0,
                "needs_evidence": 0,
            },
            "coverage": [],
            "coverage_complete": True,
            "findings": [base_finding],
            "evidence_sources": ["app.py"],
            "tool_evidence": [],
        }
        rev_path = config_root / "reviews" / "rev-mut.yaml"
        review_mutations: list[tuple[object, str]] = [
            (lambda d: d["findings"].append("not-a-dict"), "must be a mapping"),
            (
                lambda d: d["findings"].append(
                    json.loads(json.dumps(d["findings"][0]))
                ),
                "duplicate finding ID",
            ),
            (
                lambda d: d["findings"][0].update({"confidence": 0.5}),
                "confidence below 0.60",
            ),
            (
                lambda d: d["findings"][0].update(
                    {"kind": "strength", "severity": "high"}
                ),
                "severity 'info'",
            ),
            (
                lambda d: d["findings"][0]["verification"].update(
                    {"status": "rejected"}
                ),
                "status 'rejected'",
            ),
            (
                lambda d: d["findings"][0].update({"fingerprint": "0" * 64}),
                "fingerprint does not match",
            ),
            (
                lambda d: d["findings"][0].pop("applicability"),
                "1.2 finding F-1 is missing",
            ),
            (
                lambda d: d["findings"][0].update({"evidence_fingerprint": "0" * 64}),
                "evidence_fingerprint",
            ),
            (
                lambda d: d["review"].update({"verification_state": "candidates"}),
                "contains verified IDs",
            ),
            (
                lambda d: d["findings"][0]["verification"].update(
                    {"status": "candidate"}
                ),
                "still has candidate IDs",
            ),
            (lambda d: d.update({"schema_version": "1.0"}), "uses legacy schema"),
            (lambda d: d["review"].pop("scope_manifest"), "trusted review is missing"),
            (lambda d: d["review"].pop("commit"), "requires review.commit"),
            (
                lambda d: d["review"].update({"scope_manifest": ["../escape"]}),
                "escapes repository",
            ),
            (
                lambda d: d.update({"coverage_complete": False}),
                "coverage is not complete",
            ),
            (lambda d: d["review"].pop("verification_run"), "no verification_run"),
            (lambda d: d["review"].pop("source_candidate"), "no source_candidate"),
            (
                lambda d: d["review"]["verification_run"].update(
                    {"completed_at": "2026-12-16T09:00:00+00:00"}
                ),
                "completes before it starts",
            ),
            (
                lambda d: d["findings"][0]["verification"].update({"level": "V4"}),
                "verification is missing",
            ),
        ]
        with patch.object(architecture_tool, "validate_data"):
            for mutator, expected_err in review_mutations:
                mutated = json.loads(json.dumps(base_rev))
                mutator(mutated)  # type: ignore[operator]
                rev_path.write_text(
                    yaml.safe_dump(mutated, sort_keys=False), encoding="utf-8"
                )
                with self.assertRaisesRegex(foundation.ArchitectureError, expected_err):
                    reviews.validate_review(
                        rev_path,
                        strict_trust=True,
                        repository_root=self.root,
                    )

        # 2) validate_design_brief mutation guards
        brief_path = config_root / "brief-mut.yaml"
        ev_file = config_root / "approval-ev.txt"
        ev_file.write_text("approved\n", encoding="utf-8")
        base_brief = {
            "schema_version": "1.1",
            "design_mode": "constrained",
            "brief": {
                "id": "BRIEF-1",
                "status": "approved",
                "approval": {
                    "approved_by": ["architecture-owner"],
                    "signatures": [{"identity": "architecture-owner", "path": "sig"}],
                    "evidence": [
                        {
                            "path": ".architecture/approval-ev.txt",
                            "sha256": foundation.file_sha256(ev_file),
                        }
                    ],
                },
            },
            "quality_scenarios": [{"id": "QS-1"}],
            "critical_flows": [{"id": "CF-1"}],
            "decision_questions": [{"id": "DQ-1"}],
            "architecture_constraints": [{"id": "C-1"}],
        }
        brief_mutations: list[tuple[object, str, Path | None]] = [
            (
                lambda d: d["quality_scenarios"].append({"id": "QS-1"}),
                "quality scenario ID",
                self.root,
            ),
            (
                lambda d: d["critical_flows"].append({"id": "CF-1"}),
                "critical flow ID",
                self.root,
            ),
            (
                lambda d: d["decision_questions"].append({"id": "DQ-1"}),
                "decision question ID",
                self.root,
            ),
            (
                lambda d: d["architecture_constraints"].append({}),
                "missing an ID",
                self.root,
            ),
            (
                lambda d: d["architecture_constraints"].append({"id": "C-1"}),
                "repeats a constraint ID",
                self.root,
            ),
            (
                lambda d: d["architecture_constraints"].clear(),
                "require at least one constraint",
                self.root,
            ),
            (
                lambda d: d.update({"design_mode": "open"}),
                "cannot declare architecture constraints",
                self.root,
            ),
            (lambda d: d["brief"].pop("approval"), "has no approval", self.root),
            (lambda d: None, "requires a repository root", None),
            (
                lambda d: d["brief"]["approval"].update({"approved_by": ["rogue"]}),
                "unauthorized identities",
                self.root,
            ),
            (
                lambda d: d["brief"]["approval"].update({"signatures": []}),
                "must exactly match approved_by",
                self.root,
            ),
            (lambda d: None, "requires artifact_signatures policy", self.root),
        ]
        with patch.object(architecture_tool, "validate_data"):
            for mutator, expected_err, repo_arg in brief_mutations:
                mutated = json.loads(json.dumps(base_brief))
                mutator(mutated)  # type: ignore[operator]
                brief_path.write_text(
                    yaml.safe_dump(mutated, sort_keys=False), encoding="utf-8"
                )
                with self.assertRaisesRegex(foundation.ArchitectureError, expected_err):
                    decisions.validate_design_brief(
                        brief_path, repository_root=repo_arg
                    )
            # Check missing & mismatched approval evidence with artifact_signatures
            policy_path = config_root / "gate-policy.yaml"
            pol = foundation.load_yaml(policy_path)
            pol["artifact_signatures"] = {
                "namespace": "hengmu",
                "allowed_signers_file": ".architecture/allowed-signers",
            }
            policy_path.write_text(
                yaml.safe_dump(pol, sort_keys=False), encoding="utf-8"
            )
            bad_ev_missing = json.loads(json.dumps(base_brief))
            bad_ev_missing["brief"]["approval"]["evidence"][0]["path"] = (
                ".architecture/missing.txt"
            )
            brief_path.write_text(
                yaml.safe_dump(bad_ev_missing, sort_keys=False), encoding="utf-8"
            )
            with self.assertRaisesRegex(
                foundation.ArchitectureError, "approval evidence is missing"
            ):
                decisions.validate_design_brief(brief_path, repository_root=self.root)
            bad_ev_hash = json.loads(json.dumps(base_brief))
            bad_ev_hash["brief"]["approval"]["evidence"][0]["sha256"] = "0" * 64
            brief_path.write_text(
                yaml.safe_dump(bad_ev_hash, sort_keys=False), encoding="utf-8"
            )
            with self.assertRaisesRegex(
                foundation.ArchitectureError, "approval evidence hash"
            ):
                decisions.validate_design_brief(brief_path, repository_root=self.root)

        # 3) validate_decision mutation guards
        dec_path = config_root / "dec-mut.yaml"
        base_dec = {
            "schema_version": "1.2",
            "decision": {
                "id": "ADR-1",
                "decision_kind": "remediation",
                "status": "proposed",
                "decision_makers": ["architecture-owner"],
            },
            "problem": {"quality_attributes": ["maintainability"], "finding_ids": []},
            "knowledge_snapshot": [],
            "options": [
                {
                    "id": "keep-current",
                    "complexity_tier": "keep-current",
                    "architecture_styles": [],
                    "patterns": [],
                    "technologies": [],
                    "quality_attribute_effects": [
                        {"attribute": "maintainability", "effect": "neutral"}
                    ],
                    "rejected_reasons": [],
                },
                {
                    "id": "alt",
                    "complexity_tier": "low",
                    "architecture_styles": [],
                    "patterns": [],
                    "technologies": [],
                    "quality_attribute_effects": [
                        {"attribute": "maintainability", "effect": "improves"}
                    ],
                    "rejected_reasons": ["not needed"],
                },
            ],
            "selected_option": "keep-current",
            "hard_eliminations": [],
        }
        dec_mutations: list[tuple[object, str, dict[str, object]]] = [
            (
                lambda d: d.update({"schema_version": "1.4"}),
                "must declare decision_kind greenfield",
                {},
            ),
            (
                lambda d: (
                    d.update({"schema_version": "1.4"}),
                    d["decision"].update({"decision_kind": "greenfield"}),
                ),
                "target-architecture intent",
                {},
            ),
            (
                lambda d: (
                    d.update({"schema_version": "1.4"}),
                    d["decision"].update(
                        {
                            "decision_kind": "greenfield",
                            "architecture_intent": "target-architecture",
                        }
                    ),
                ),
                "source_context and hash",
                {},
            ),
            (
                lambda d: (
                    d.update({"schema_version": "1.4"}),
                    d["decision"].update(
                        {
                            "decision_kind": "greenfield",
                            "architecture_intent": "target-architecture",
                            "source_context": "b.yaml",
                            "source_context_sha256": "a" * 64,
                        }
                    ),
                    d["problem"].update({"finding_ids": ["F-1"]}),
                ),
                "cannot contain Finding IDs",
                {},
            ),
            (
                lambda d: d["decision"].update({"decision_kind": "greenfield"}),
                "cannot bind a source review",
                {"review_path": rev_path},
            ),
            (
                lambda d: None,
                "cannot bind a design brief",
                {"design_brief_path": brief_path},
            ),
            (
                lambda d: d["options"].append(json.loads(json.dumps(d["options"][1]))),
                "duplicate decision option IDs",
                {},
            ),
            (
                lambda d: d.update({"selected_option": "nonexistent"}),
                "does not exist",
                {},
            ),
            (
                lambda d: (
                    d["options"][0].update({"id": "other"}),
                    d.update({"selected_option": "alt"}),
                ),
                "must include a keep-current option",
                {},
            ),
            (
                lambda d: d["knowledge_snapshot"].extend(
                    [
                        {
                            "id": "foundation.quality-attributes",
                            "version": "1.0.0",
                            "sha256": "0" * 64,
                        },
                        {
                            "id": "foundation.quality-attributes",
                            "version": "1.0.0",
                            "sha256": "0" * 64,
                        },
                    ]
                ),
                "repeats a knowledge snapshot ID",
                {},
            ),
            (
                lambda d: d["knowledge_snapshot"].append(
                    {"id": "unknown.entry", "version": "1.0.0", "sha256": "0" * 64}
                ),
                "snapshots unknown knowledge",
                {},
            ),
            (
                lambda d: d["knowledge_snapshot"].append(
                    {
                        "id": "foundation.quality-attributes",
                        "version": "9.9.9",
                        "sha256": "0" * 64,
                    }
                ),
                "version is stale",
                {},
            ),
            (
                lambda d: d["knowledge_snapshot"].append(
                    {
                        "id": "foundation.quality-attributes",
                        "version": "1.0.0",
                        "sha256": "0" * 64,
                    }
                ),
                "hash is stale",
                {},
            ),
            (
                lambda d: d["options"][0].update({"complexity_tier": "low"}),
                "must use keep-current complexity tier",
                {},
            ),
            (
                lambda d: d["options"][1].update({"complexity_tier": "keep-current"}),
                "only keep-current may use",
                {},
            ),
            (
                lambda d: d["options"][0]["quality_attribute_effects"].append(
                    {"attribute": "maintainability", "effect": "neutral"}
                ),
                "repeats a quality attribute effect",
                {},
            ),
            (
                lambda d: d["options"][0]["quality_attribute_effects"].clear(),
                "evaluate every problem quality attribute",
                {},
            ),
            (
                lambda d: d["options"][0].update({"patterns": ["unknown.pattern"]}),
                "unknown",
                {},
            ),
        ]
        with patch.object(architecture_tool, "validate_data"):
            for mutator, expected_err, kwargs in dec_mutations:
                mutated = json.loads(json.dumps(base_dec))
                mutator(mutated)  # type: ignore[operator]
                dec_path.write_text(
                    yaml.safe_dump(mutated, sort_keys=False), encoding="utf-8"
                )
                with self.assertRaisesRegex(foundation.ArchitectureError, expected_err):
                    decisions.validate_decision(dec_path, **kwargs)  # type: ignore[arg-type]

    def test_gate_waiver_baseline_acceptance_and_finding_branches(self) -> None:
        config_root = self._init_project("demo-app")
        head = foundation.current_git_commit(self.root)
        profile = foundation.load_yaml(config_root / "profile.yaml")

        def make_finding(
            fid: str, severity: str, level: str, status: str = "open"
        ) -> dict[str, object]:
            f: dict[str, object] = {
                "id": fid,
                "kind": "risk",
                "rule_id": "PROJECT.BOUNDARY.001",
                "title": f"Title {fid}",
                "invariant": f"inv-{fid}",
                "severity": severity,
                "confidence": 0.9,
                "status": status,
                "found_by": ["architecture-auditor"],
                "verification": {
                    "status": "confirmed",
                    "level": level,
                    "verifier": {"identity": "architecture-verifier"},
                    "verified_at": "2026-12-16T10:00:00+00:00",
                    "method": "source-inspection",
                    "reason": "ok",
                },
                "evidence": [{"type": "source", "path": "app.py", "commit": head}],
            }
            f["fingerprint"] = foundation.finding_fingerprint("demo-app", f)
            return f

        f_waived = make_finding("F-WAIVE", "high", "V2")
        f_base = make_finding("F-BASE", "high", "V2")
        f_exp_base = make_finding("F-EXP-BASE", "high", "V2")
        f_exp_waive = make_finding("F-EXP-WAIVE", "high", "V2")
        f_acc = make_finding("F-ACC", "high", "V4", status="accepted-risk")
        f_low_ver = make_finding("F-LOW-V", "critical", "V1")
        f_unver = make_finding("F-UNVER", "high", "V2")
        f_unver["verification"]["status"] = "needs-evidence"  # type: ignore[index]

        review_doc = {
            "schema_version": "1.2",
            "review": {
                "id": "rev-gate-branches",
                "kind": "project",
                "workflow": "project-architecture",
                "repository_identity": profile["project"]["id"],
                "verification_state": "verified",
                "performed_at": "2026-12-16T10:00:00+00:00",
                "commit": head,
                "dirty_tree": False,
                "rule_packs": [
                    {"id": pack} for pack in profile["project"]["rule_packs"]
                ],
                "scope_manifest": ["."],
            },
            "findings": [
                f_waived,
                f_base,
                f_exp_base,
                f_exp_waive,
                f_acc,
                f_low_ver,
                f_unver,
            ],
            "evidence_sources": ["app.py"],
            "tool_evidence": [],
        }
        review_path = config_root / "reviews" / "rev-gate.yaml"
        review_path.write_text(
            yaml.safe_dump(review_doc, sort_keys=False), encoding="utf-8"
        )

        baseline_path = config_root / "baseline.yaml"
        baseline_doc = foundation.load_yaml(baseline_path)
        baseline_doc["findings"] = [
            {
                "id": "F-BASE",
                "finding_fingerprint": f_base["fingerprint"],
                "owner": "architecture-owner",
                "recorded_on": "2026-12-01",
                "expires_on": "2027-01-01",
                "reason": "tracked in baseline",
            },
            {
                "id": "F-EXP-BASE",
                "finding_fingerprint": f_exp_base["fingerprint"],
                "owner": "architecture-owner",
                "recorded_on": "2026-01-01",
                "expires_on": "2026-06-01",
                "reason": "expired baseline entry",
            },
        ]
        baseline_path.write_text(
            yaml.safe_dump(baseline_doc, sort_keys=False), encoding="utf-8"
        )

        risk_path = config_root / "risk-acceptances.yaml"
        risk_doc = foundation.load_yaml(risk_path)
        risk_doc["acceptances"] = [
            {
                "finding_id": "F-ACC",
                "finding_fingerprint": f_acc["fingerprint"],
                "accepted_by": "risk-owner",
                "approved_by": "policy-owner",
                "accepted_at": "2026-12-01T00:00:00+00:00",
                "expires_on": "2027-01-01",
                "compensating_controls": ["runtime telemetry alerts"],
                "reason": "temporary accepted risk",
            }
        ]
        risk_path.write_text(
            yaml.safe_dump(risk_doc, sort_keys=False), encoding="utf-8"
        )

        policy_path = config_root / "gate-policy.yaml"
        policy_doc = foundation.load_yaml(policy_path)
        policy_doc["waivers"] = [
            {
                "finding_id": "F-WAIVE",
                "finding_fingerprint": f_waived["fingerprint"],
                "owner": "architecture-owner",
                "approved_by": "policy-owner",
                "expires_on": "2027-01-01",
                "reason": "waived",
            },
            {
                "finding_id": "F-EXP-WAIVE",
                "finding_fingerprint": f_exp_waive["fingerprint"],
                "owner": "architecture-owner",
                "approved_by": "policy-owner",
                "expires_on": "2026-06-01",
                "reason": "expired waiver",
            },
        ]
        policy_path.write_text(
            yaml.safe_dump(policy_doc, sort_keys=False), encoding="utf-8"
        )

        with (
            patch.object(architecture_tool, "validate_review", return_value=review_doc),
            patch.object(
                gate,
                "completed_required_reviews",
                return_value={"project-architecture": str(review_path)},
            ),
            patch.object(gate, "related_governance_artifacts", return_value=([], [])),
            patch.object(architecture_tool, "verify_review_evidence", return_value=[]),
        ):
            res = gate.gate_project(
                self.root, review_path, today=date(2026, 12, 16), mode="change"
            )
        self.assertIn("F-WAIVE", res["waived"])
        self.assertIn("F-BASE", res["baselined"])
        self.assertIn("F-ACC", res["accepted_risks"])
        self.assertIn("F-EXP-BASE", res["expired_baseline"])
        self.assertIn("F-EXP-WAIVE", res["expired_waivers"])
        self.assertIn("F-UNVER", res["unverified"])
        blocking_ids = {item["id"] for item in res["blocking"]}
        self.assertIn("F-LOW-V", blocking_ids)
        self.assertIn("F-EXP-BASE", blocking_ids)
        self.assertIn("F-EXP-WAIVE", blocking_ids)

    def test_validate_plan_decision_and_selector_anchor_guards(self) -> None:
        config_root = self._init_project("demo-app")
        head = foundation.current_git_commit(self.root)

        # 1) verify_selector_anchor_matches_git & knowledge_anchor_drift
        sel = select_knowledge.selector_provenance(verify_source_anchor=True)
        self.assertEqual(sel["contract_version"], "1.1")
        with self.assertRaisesRegex(
            select_knowledge.SelectionError, "Cannot read Knowledge tree"
        ):
            select_knowledge.knowledge_anchor_drift(self.root, "0" * 40)
        with self.assertRaisesRegex(select_knowledge.SelectionError, "unreachable"):
            select_knowledge.verify_selector_anchor_matches_git(
                {"commit": "0" * 40}, []
            )
        real_source = select_knowledge.selector_runtime_source()
        with self.assertRaisesRegex(
            select_knowledge.SelectionError, "does not match current runtime inputs"
        ):
            select_knowledge.verify_selector_anchor_matches_git(
                real_source,
                [
                    {"path": "nonexistent.py", "sha256": "0" * 64},
                    {"path": "requirements-runtime.lock", "sha256": "0" * 64},
                ],
            )

        # 2) validate_decision rejected_reasons / elimination / acceptance guards
        dec_path = config_root / "dec-more.yaml"
        sel_path = config_root / "dec-sel.yaml"
        sel_path.write_text("schema_version: '1.4'\n", encoding="utf-8")
        base_dec = {
            "schema_version": "1.2",
            "decision": {
                "id": "ADR-MORE",
                "decision_kind": "remediation",
                "status": "proposed",
                "decision_makers": ["architecture-owner"],
                "knowledge_selection_path": ".architecture/dec-sel.yaml",
                "knowledge_selection_sha256": foundation.file_sha256(sel_path),
            },
            "problem": {"quality_attributes": ["maintainability"], "finding_ids": []},
            "knowledge_snapshot": [],
            "options": [
                {
                    "id": "keep-current",
                    "complexity_tier": "keep-current",
                    "architecture_styles": [],
                    "patterns": [],
                    "technologies": [],
                    "quality_attribute_effects": [
                        {"attribute": "maintainability", "effect": "neutral"}
                    ],
                    "rejected_reasons": [],
                },
                {
                    "id": "alt",
                    "complexity_tier": "low",
                    "architecture_styles": [],
                    "patterns": [],
                    "technologies": [],
                    "quality_attribute_effects": [
                        {"attribute": "maintainability", "effect": "improves"}
                    ],
                    "rejected_reasons": ["not needed"],
                },
            ],
            "selected_option": "keep-current",
            "hard_eliminations": [],
        }
        with patch.object(architecture_tool, "validate_data"):
            for mutator, err, kwargs in (
                (
                    lambda d: d["options"][0].update({"rejected_reasons": ["why"]}),
                    "selected option cannot have rejected_reasons",
                    {},
                ),
                (
                    lambda d: d["options"][1].update({"rejected_reasons": []}),
                    "requires rejected_reasons",
                    {},
                ),
                (
                    lambda d: d["hard_eliminations"].append({"option_id": "ghost"}),
                    "unknown option ghost",
                    {},
                ),
                (
                    lambda d: d["hard_eliminations"].append(
                        {"option_id": "keep-current"}
                    ),
                    "cannot also be hard-eliminated",
                    {},
                ),
                (
                    lambda d: None,
                    "must be accepted before remediation planning",
                    {"require_accepted": True},
                ),
                (
                    lambda d: d["decision"].update({"status": "accepted"}),
                    "has no acceptance evidence",
                    {},
                ),
                (
                    lambda d: (
                        d["problem"].update({"quality_attributes": ["unknown-qa"]}),
                        d["options"][0]["quality_attribute_effects"][0].update(
                            {"attribute": "unknown-qa"}
                        ),
                        d["options"][1]["quality_attribute_effects"][0].update(
                            {"attribute": "unknown-qa"}
                        ),
                    ),
                    "absent from the project Profile",
                    {"repository_root": self.root},
                ),
                (
                    lambda d: d["decision"].update(
                        {"knowledge_selection_sha256": "0" * 64}
                    ),
                    "knowledge selection hash does not match",
                    {"repository_root": self.root},
                ),
                (
                    lambda d: d["decision"].update(
                        {"decision_kind": "greenfield", "source_context": "b.yaml"}
                    ),
                    "requires --design-brief or --project",
                    {},
                ),
            ):
                mutated = json.loads(json.dumps(base_dec))
                mutator(mutated)  # type: ignore[operator]
                dec_path.write_text(
                    yaml.safe_dump(mutated, sort_keys=False), encoding="utf-8"
                )
                with (
                    patch.object(
                        architecture_tool,
                        "validate_knowledge_selection_artifact",
                        return_value={
                            "selection": [],
                            "inputs": {
                                "profile_sha256": foundation.file_sha256(
                                    config_root / "profile.yaml"
                                )
                            },
                        },
                    ),
                    self.assertRaisesRegex(foundation.ArchitectureError, err),
                ):
                    decisions.validate_decision(dec_path, **kwargs)  # type: ignore[arg-type]

        # 3) validate_plan mutation guards (items, completion evidence, review binding)
        plan_path = config_root / "plan-mut.yaml"
        comp_file = config_root / "evidence" / "comp.txt"
        comp_file.parent.mkdir(exist_ok=True)
        comp_file.write_text("done\n", encoding="utf-8")
        comp_sha = foundation.file_sha256(comp_file)
        base_plan = {
            "schema_version": "1.2",
            "plan": {
                "id": "PLAN-1",
                "status": "complete",
                "source_review": "rev-1",
                "source_review_sha256": "a" * 64,
            },
            "items": [
                {
                    "id": "ITEM-1",
                    "finding_ids": ["F-1"],
                    "finding_bindings": [{"id": "F-1", "fingerprint": "a" * 64}],
                    "migration_type": "compatible",
                    "data_compatibility": "none",
                    "deployment_strategy": "rolling",
                    "observability_changes": "none",
                    "stop_conditions": ["error"],
                    "acceptance_evidence_types": ["test"],
                    "completion_evidence": [
                        {
                            "type": "test",
                            "location": ".architecture/evidence/comp.txt",
                            "sha256": comp_sha,
                        }
                    ],
                }
            ],
        }
        rev_stub = config_root / "reviews" / "rev-stub.yaml"
        rev_stub.write_text("schema_version: '1.2'\n", encoding="utf-8")
        base_plan["plan"]["source_review_sha256"] = foundation.file_sha256(rev_stub)  # type: ignore[index]

        with patch.object(architecture_tool, "validate_data"):
            for mutator, err, repo_arg in (
                (
                    lambda d: d["items"].append(json.loads(json.dumps(d["items"][0]))),
                    "duplicate plan item ID",
                    self.root,
                ),
                (
                    lambda d: d["items"].append(
                        {**json.loads(json.dumps(d["items"][0])), "id": "ITEM-2"}
                    ),
                    "plans finding IDs more than once",
                    self.root,
                ),
                (
                    lambda d: d["items"][0].pop("stop_conditions"),
                    "item ITEM-1 is missing",
                    self.root,
                ),
                (
                    lambda d: d["items"][0].update({"completion_evidence": []}),
                    "no completion evidence",
                    self.root,
                ),
                (
                    lambda d: d["items"][0].update(
                        {"acceptance_evidence_types": ["test", "source"]}
                    ),
                    "missing acceptance evidence types",
                    self.root,
                ),
                (
                    lambda d: None,
                    "requires a repository root",
                    None,
                ),
                (
                    lambda d: d["items"][0]["completion_evidence"][0].update(
                        {"location": ".architecture/nope.txt"}
                    ),
                    "completion evidence is missing",
                    self.root,
                ),
                (
                    lambda d: d["items"][0]["completion_evidence"][0].update(
                        {"sha256": "0" * 64}
                    ),
                    "completion evidence hash does not match",
                    self.root,
                ),
                (
                    lambda d: d["items"][0]["completion_evidence"][0].update(
                        {"provider_id": "test-results"}
                    ),
                    "bind provider_id and run_id together",
                    self.root,
                ),
                (
                    lambda d: d["items"][0]["finding_bindings"].append(
                        {"id": "F-1", "fingerprint": "a" * 64}
                    ),
                    "repeats a finding binding",
                    self.root,
                ),
                (
                    lambda d: d["items"][0]["finding_bindings"].clear(),
                    "finding_bindings must exactly match finding_ids",
                    self.root,
                ),
            ):
                mutated = json.loads(json.dumps(base_plan))
                mutator(mutated)  # type: ignore[operator]
                plan_path.write_text(
                    yaml.safe_dump(mutated, sort_keys=False), encoding="utf-8"
                )
                with self.assertRaisesRegex(foundation.ArchitectureError, err):
                    decisions.validate_plan(plan_path, repository_root=repo_arg)

            # Provider-bound completion evidence checks + review_path mismatch checks
            prov_plan = json.loads(json.dumps(base_plan))
            prov_plan["items"][0]["completion_evidence"][0].update(
                {"provider_id": "test-results", "run_id": "run-x"}
            )
            plan_path.write_text(
                yaml.safe_dump(prov_plan, sort_keys=False), encoding="utf-8"
            )
            with (
                patch.object(
                    decisions,
                    "validate_evidence_run",
                    return_value={"run": {"provider_id": "other"}, "result": {}},
                ),
                self.assertRaisesRegex(
                    foundation.ArchitectureError, "provider does not match run"
                ),
            ):
                decisions.validate_plan(plan_path, repository_root=self.root)
            with (
                patch.object(
                    decisions,
                    "validate_evidence_run",
                    return_value={"run": {"provider_id": "test-results"}, "result": {}},
                ),
                self.assertRaisesRegex(
                    foundation.ArchitectureError, "does not bind an output"
                ),
            ):
                decisions.validate_plan(plan_path, repository_root=self.root)

            # Review binding checks
            plan_path.write_text(
                yaml.safe_dump(base_plan, sort_keys=False), encoding="utf-8"
            )
            for fake_rev, err in (
                (
                    {
                        "schema_version": "1.2",
                        "review": {"id": "rev-1", "verification_state": "candidates"},
                        "findings": [],
                    },
                    "requires a verified source review",
                ),
                (
                    {
                        "schema_version": "1.0",
                        "review": {"id": "rev-1", "verification_state": "verified"},
                        "findings": [],
                    },
                    "requires a trusted 1.1 or 1.2",
                ),
                (
                    {
                        "schema_version": "1.2",
                        "review": {"id": "other", "verification_state": "verified"},
                        "findings": [],
                    },
                    "source_review does not match",
                ),
                (
                    {
                        "schema_version": "1.2",
                        "review": {"id": "rev-1", "verification_state": "verified"},
                        "findings": [],
                    },
                    "non-confirmed or resolved",
                ),
                (
                    {
                        "schema_version": "1.1",
                        "review": {"id": "rev-1", "verification_state": "verified"},
                        "findings": [
                            {
                                "id": "F-1",
                                "verification": {"status": "confirmed"},
                                "status": "open",
                            }
                        ],
                    },
                    "schema 1.2 requires a trusted 1.2",
                ),
            ):
                with (
                    patch.object(
                        architecture_tool, "validate_review", return_value=fake_rev
                    ),
                    self.assertRaisesRegex(foundation.ArchitectureError, err),
                ):
                    decisions.validate_plan(
                        plan_path, review_path=rev_stub, repository_root=self.root
                    )

        # 4) gate_greenfield change + release failure paths
        gf_dec_path = config_root / "reviews" / "gf-dec.yaml"
        gf_sel_path = config_root / "reviews" / "gf-sel.yaml"
        gf_brief_path = config_root / "brief.yaml"
        gf_brief_path.write_text("schema_version: '1.1'\n", encoding="utf-8")
        gf_sel_path.write_text(
            yaml.safe_dump({"inputs": {"project_commit": head}}, sort_keys=False),
            encoding="utf-8",
        )
        gf_dec = {
            "schema_version": "1.4",
            "decision": {
                "id": "ADR-GF-GATE",
                "decision_kind": "greenfield",
                "status": "proposed",
                "decision_makers": ["architecture-owner"],
                "decided_at": "2026-12-16T10:00:00+00:00",
                "source_context": ".architecture/brief.yaml",
                "knowledge_selection_path": ".architecture/reviews/gf-sel.yaml",
            },
            "selected_option": "opt-a",
        }
        gf_dec_path.write_text(
            yaml.safe_dump(gf_dec, sort_keys=False), encoding="utf-8"
        )
        pol_path = config_root / "gate-policy.yaml"
        pol = foundation.load_yaml(pol_path)
        pol["stages"] = {
            "contract": True,
            "finding": True,
            "change": True,
            "release": True,
        }
        pol["change_requirements"].update(
            {
                "critical_paths": ["app.py"],
                "public_contract_paths": ["app.py"],
                "migration_paths": ["app.py"],
                "security_paths": [],
                "require_fresh_review_on_critical_change": True,
                "require_decision_on_public_contract_change": True,
                "require_plan_on_migration_change": True,
            }
        )
        pol["release_requirements"].update(
            {"require_completed_plans": True, "require_no_dirty_tree": True}
        )
        pol_path.write_text(yaml.safe_dump(pol, sort_keys=False), encoding="utf-8")
        with (
            patch.object(architecture_tool, "validate_data"),
            patch.object(architecture_tool, "validate_decision", return_value=gf_dec),
            patch.object(
                architecture_tool,
                "validate_design_brief",
                return_value={"brief": {"status": "approved"}},
            ),
            patch.object(gate, "git_changed_paths", return_value={"app.py"}),
            patch.object(
                gate,
                "completed_required_reviews",
                return_value={"project-architecture": str(rev_stub)},
            ),
            patch.object(
                architecture_tool,
                "validate_review",
                return_value={"review": {"commit": head}},
            ),
        ):
            gf_res = gate.gate_greenfield(
                self.root,
                gf_dec_path,
                today=date(2026, 12, 16),
                mode="release",
                base_commit=head,
            )
        joined = "\n".join(gf_res["policy_failures"])
        self.assertIn("changed after required reviews", joined)
        self.assertIn("Greenfield Decision to be accepted", joined)
        self.assertIn("active Greenfield implementation plan", joined)
        self.assertIn("complete implementation plan", joined)
        self.assertIn("clean working tree", joined)

        # Also test non-ancestor source commit and invalid --base-commit="unknown"
        with (
            patch.object(architecture_tool, "validate_data"),
            patch.object(architecture_tool, "validate_decision", return_value=gf_dec),
            patch.object(
                architecture_tool,
                "validate_design_brief",
                return_value={"brief": {"status": "approved"}},
            ),
            patch.object(gate, "git_is_ancestor", return_value=False),
        ):
            gf_non_anc = gate.gate_greenfield(
                self.root,
                gf_dec_path,
                today=date(2026, 12, 16),
                mode="change",
                base_commit=head,
            )
            self.assertTrue(
                any("not an ancestor" in f for f in gf_non_anc["policy_failures"])
            )
            gf_unk = gate.gate_greenfield(
                self.root,
                gf_dec_path,
                today=date(2026, 12, 16),
                mode="change",
                base_commit="unknown",
            )
            self.assertTrue(
                any(
                    "does not identify a Git commit" in f
                    for f in gf_unk["policy_failures"]
                )
            )

    def test_signatures_anchors_gate_freshness_and_archived_selector_guards(
        self,
    ) -> None:
        config_root = self._init_project("demo-app")
        head = foundation.current_git_commit(self.root)

        # 1) baseline & risk acceptance expiry validation
        bad_base = config_root / "bad-baseline.yaml"
        bad_base.write_text(
            yaml.safe_dump(
                {
                    "schema_version": "1.1",
                    "findings": [
                        {
                            "id": "F-1",
                            "finding_fingerprint": "a" * 64,
                            "owner": "architecture-owner",
                            "recorded_on": "2026-12-10",
                            "expires_on": "2026-12-01",
                            "reason": "expires too early",
                        }
                    ],
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "expires before it is recorded"
        ):
            control_plane.validate_baseline(bad_base)

        bad_risk = config_root / "bad-risk.yaml"
        bad_risk.write_text(
            yaml.safe_dump(
                {
                    "schema_version": "1.1",
                    "acceptances": [
                        {
                            "finding_id": "F-1",
                            "finding_fingerprint": "a" * 64,
                            "accepted_by": "risk-owner",
                            "approved_by": "policy-owner",
                            "accepted_at": "2026-12-10T00:00:00+00:00",
                            "expires_on": "2026-12-01",
                            "compensating_controls": ["alerts"],
                            "reason": "expires before acceptance",
                        }
                    ],
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "expires before it is accepted"
        ):
            control_plane.validate_risk_acceptances(bad_risk)

        # 2) verify_review_signature & verify_ssh_artifact_signature guards
        rev_path = config_root / "reviews" / "sig-rev.yaml"
        rev_path.write_text("schema_version: '1.2'\n", encoding="utf-8")
        sig_policy = {
            "namespace": "hengmu",
            "allowed_signers_file": ".architecture/allowed-signers",
        }
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "no detached review signature"
        ):
            reviews.verify_review_signature(
                rev_path, {"review": {}}, self.root, sig_policy
            )
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "namespace does not match"
        ):
            reviews.verify_ssh_artifact_signature(
                rev_path,
                {
                    "namespace": "other",
                    "path": ".architecture/s.sig",
                    "identity": "architecture-verifier",
                },
                self.root,
                sig_policy,
                "review",
            )
        sig_obj = {
            "namespace": "hengmu",
            "path": ".architecture/s.sig",
            "identity": "architecture-verifier",
        }
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "Missing review signature"
        ):
            reviews.verify_ssh_artifact_signature(
                rev_path, sig_obj, self.root, sig_policy, "review"
            )
        (config_root / "s.sig").write_text("sig\n", encoding="utf-8")
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "Missing allowed signers"
        ):
            reviews.verify_ssh_artifact_signature(
                rev_path, sig_obj, self.root, sig_policy, "review"
            )
        (config_root / "allowed-signers").write_text("signers\n", encoding="utf-8")
        with (
            patch.object(reviews.shutil, "which", return_value=None),
            self.assertRaisesRegex(
                foundation.ArchitectureError, "ssh-keygen is required"
            ),
        ):
            reviews.verify_ssh_artifact_signature(
                rev_path, sig_obj, self.root, sig_policy, "review"
            )

        # 3) validate_history_anchors guards
        sel_src_path = self.root / "resources" / "selector-source.json"
        sel_src_path.parent.mkdir(parents=True, exist_ok=True)
        sel_src_path.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "repository": "https://github.com/example/demo",
                    "commit": head,
                    "plugin_version": "1.0.0",
                }
            ),
            encoding="utf-8",
        )
        with (
            patch.object(
                architecture_tool,
                "validate_review",
                return_value={"review": {"commit": "unknown"}},
            ),
            self.assertRaisesRegex(
                foundation.ArchitectureError, "does not identify a reviewed"
            ),
        ):
            reviews.validate_history_anchors(
                self.root, Path(".architecture/reviews/sig-rev.yaml")
            )
        with (
            patch.object(
                architecture_tool,
                "validate_review",
                return_value={"review": {"commit": head}},
            ),
            patch.object(reviews, "git_raw_output", return_value="{bad json"),
            self.assertRaisesRegex(
                foundation.ArchitectureError, "malformed plugin manifest"
            ),
        ):
            reviews.validate_history_anchors(self.root, rev_path)
        with (
            patch.object(
                architecture_tool,
                "validate_review",
                return_value={"review": {"commit": head}},
            ),
            patch.object(
                reviews, "git_raw_output", return_value='{"version": "1.0.0"}'
            ),
            patch.object(
                reviews, "verify_selector_source_inputs", return_value=["drifted.py"]
            ),
            self.assertRaisesRegex(foundation.ArchitectureError, "drifted from"),
        ):
            reviews.validate_history_anchors(
                self.root, rev_path, verify_selector_inputs=True
            )

        # 4) gate_from_config freshness, signature, dirty review & evidence guards
        profile = foundation.load_yaml(config_root / "profile.yaml")
        policy_path = config_root / "gate-policy.yaml"
        policy_doc = foundation.load_yaml(policy_path)
        base_rev = {
            "schema_version": "1.2",
            "review": {
                "id": "rev-fresh",
                "kind": "project",
                "workflow": "project-architecture",
                "repository_identity": profile["project"]["id"],
                "verification_state": "verified",
                "performed_at": "2026-12-20T10:00:00+00:00",
                "commit": head,
                "dirty_tree": True,
                "signature": {"identity": "rogue-verifier"},
                "rule_packs": [
                    {"id": pack} for pack in profile["project"]["rule_packs"]
                ],
                "scope_manifest": ["."],
            },
            "findings": [
                {
                    "id": "F-ROGUE",
                    "kind": "risk",
                    "rule_id": "PROJECT.BOUNDARY.001",
                    "title": "Rogue",
                    "invariant": "inv",
                    "severity": "high",
                    "confidence": 0.9,
                    "status": "open",
                    "found_by": ["architecture-auditor"],
                    "verification": {
                        "status": "confirmed",
                        "level": "V2",
                        "verifier": {"identity": "rogue-verifier"},
                    },
                    "evidence": [{"type": "source", "path": "app.py", "commit": head}],
                }
            ],
            "evidence_sources": ["app.py"],
            "tool_evidence": [],
        }
        with (
            patch.object(architecture_tool, "validate_review", return_value=base_rev),
            patch.object(
                gate,
                "completed_required_reviews",
                return_value={"project-architecture": str(rev_path)},
            ),
            patch.object(gate, "related_governance_artifacts", return_value=([], [])),
            patch.object(
                architecture_tool,
                "verify_review_evidence",
                side_effect=foundation.ArchitectureError("broken evidence"),
            ),
            patch.object(gate, "git_is_ancestor", return_value=False),
        ):
            res = gate.gate_project(
                self.root,
                rev_path,
                today=date(2026, 12, 16),
                mode="change",
                base_commit=head,
            )
            joined = "\n".join(res["policy_failures"])
            self.assertIn("no artifact_signatures configuration", joined)
            self.assertIn("is in the future", joined)
            self.assertIn("not an ancestor of HEAD", joined)
            self.assertIn("dirty working tree", joined)
            self.assertIn("broken evidence", joined)
            self.assertTrue(
                any("not authorized" in item["reason"] for item in res["blocking"])
            )

        # With artifact_signatures enabled + unauthorized identity + exact-commit
        policy_doc["artifact_signatures"] = sig_policy
        policy_doc["block"]["freshness_strategy"] = "exact-commit"
        policy_path.write_text(
            yaml.safe_dump(policy_doc, sort_keys=False), encoding="utf-8"
        )
        rev_exact = json.loads(json.dumps(base_rev))
        rev_exact["review"]["commit"] = "0" * 40
        rev_exact["review"]["performed_at"] = "2026-12-16T10:00:00+00:00"
        with (
            patch.object(architecture_tool, "validate_review", return_value=rev_exact),
            patch.object(
                gate,
                "completed_required_reviews",
                return_value={"project-architecture": str(rev_path)},
            ),
            patch.object(gate, "related_governance_artifacts", return_value=([], [])),
            patch.object(architecture_tool, "verify_review_evidence", return_value=[]),
        ):
            res2 = gate.gate_project(
                self.root, rev_path, today=date(2026, 12, 16), mode="change"
            )
            joined2 = "\n".join(res2["policy_failures"])
            self.assertIn("not an authorized verifier", joined2)
            self.assertIn("does not match HEAD", joined2)

        # Authorized signature identity hitting verify error + missing commit
        rev_sig = json.loads(json.dumps(rev_exact))
        rev_sig["review"]["signature"] = {"identity": "architecture-verifier"}
        rev_sig["review"].pop("commit")
        with (
            patch.object(architecture_tool, "validate_review", return_value=rev_sig),
            patch.object(
                gate,
                "completed_required_reviews",
                return_value={"project-architecture": str(rev_path)},
            ),
            patch.object(gate, "related_governance_artifacts", return_value=([], [])),
            patch.object(
                gate,
                "verify_review_signature",
                side_effect=foundation.ArchitectureError("bad sig"),
            ),
            patch.object(architecture_tool, "verify_review_evidence", return_value=[]),
        ):
            res3 = gate.gate_project(
                self.root, rev_path, today=date(2026, 12, 16), mode="change"
            )
            joined3 = "\n".join(res3["policy_failures"])
            self.assertIn("bad sig", joined3)
            self.assertIn("requires review.commit", joined3)

        # 5) verify_archived_selector_runtime guards
        sel_file = config_root / "arch-sel.yaml"
        with self.assertRaisesRegex(foundation.ArchitectureError, "legacy Selector"):
            selector_provenance.verify_archived_selector_runtime(
                {"selector": {"contract_version": "0.9"}}, sel_file
            )
        with (
            patch.object(
                selector_provenance, "selector_source_git_root", return_value=self.root
            ),
            self.assertRaisesRegex(foundation.ArchitectureError, "unreachable"),
        ):
            selector_provenance.verify_archived_selector_runtime(
                {
                    "selector": {
                        "contract_version": "1.1",
                        "source": {
                            "repository": "https://github.com/qingye-lab/hengmu",
                            "commit": "0" * 40,
                        },
                    }
                },
                sel_file,
            )
        with (
            patch.object(
                selector_provenance, "selector_source_git_root", return_value=self.root
            ),
            self.assertRaisesRegex(
                foundation.ArchitectureError, "incomplete or reordered"
            ),
        ):
            selector_provenance.verify_archived_selector_runtime(
                {
                    "selector": {
                        "contract_version": "1.1",
                        "source": {
                            "repository": "https://github.com/qingye-lab/hengmu",
                            "commit": head,
                        },
                        "implementation_inputs": [],
                    }
                },
                sel_file,
            )
        with (
            patch.object(
                selector_provenance, "selector_source_git_root", return_value=self.root
            ),
            self.assertRaisesRegex(
                foundation.ArchitectureError, "bundle hash does not match"
            ),
        ):
            selector_provenance.verify_archived_selector_runtime(
                {
                    "selector": {
                        "contract_version": "1.1",
                        "source": {
                            "repository": "https://github.com/qingye-lab/hengmu",
                            "commit": head,
                        },
                        "implementation_inputs": [
                            {"path": p, "sha256": "0" * 64}
                            for p in selector_provenance.SELECTOR_IMPLEMENTATION_PATHS
                        ],
                        "implementation_bundle_sha256": "0" * 64,
                    }
                },
                sel_file,
            )

    def test_decision_constraint_helpers_seal_provider_and_benchmark_budget_guards(
        self,
    ) -> None:
        # 1) decisions.py constraint parsing helpers
        self.assertEqual(
            decisions._brief_constraint_entries({"context": {"constraints": ["C1"]}}),
            ["C1"],
        )
        self.assertEqual(
            decisions._brief_constraint_entries({"constraints": ["C2"]}), ["C2"]
        )
        self.assertEqual(
            decisions._brief_constraint_entries({"constraints": "bad"}), []
        )
        self.assertEqual(decisions._constraint_id("C1"), "C1")
        self.assertIsNone(decisions._constraint_id(123))
        self.assertEqual(decisions._constraint_id({"constraint_id": "C2"}), "C2")
        self.assertIsNone(decisions._constraint_id({}))
        self.assertEqual(decisions._constraint_semantics("not-a-dict"), "unknown")
        self.assertEqual(
            decisions._constraint_semantics({"disposition": "required"}), "required"
        )
        self.assertEqual(
            decisions._constraint_semantics({"disposition": "weird"}), "unknown"
        )
        self.assertEqual(
            decisions._constraint_semantics({"semantics": "must_not"}), "prohibited"
        )
        self.assertEqual(
            decisions._constraint_semantics({"kind": "mandatory"}), "required"
        )
        self.assertEqual(
            decisions._constraint_semantics({"requirement": "optional"}), "optional"
        )
        self.assertEqual(
            decisions._constraint_semantics({"polarity": "unresolved"}), "unknown"
        )
        self.assertEqual(decisions._constraint_semantics({"semantics": 42}), "unknown")
        self.assertEqual(decisions._constraint_outcome("not-a-dict"), "unknown")
        self.assertEqual(
            decisions._constraint_outcome({"status": "violated"}), "violated"
        )
        self.assertEqual(
            decisions._constraint_outcome({"result": "compliant"}), "satisfied"
        )
        self.assertEqual(
            decisions._constraint_outcome({"compliance": "undetermined"}), "unknown"
        )
        self.assertEqual(decisions._constraint_outcome({"status": 1}), "unknown")
        self.assertEqual(
            decisions._option_constraint_entries({"constraint_coverage": ["C1"]}),
            ["C1"],
        )
        self.assertIsNone(decisions._option_constraint_entries({}))

        # 2) reviews._seal_git_evidence_item & seal_review guards
        config_root = self._init_project()
        head = foundation.current_git_commit(self.root)
        tool_item = {"type": "tool", "path": "README.md"}
        reviews._seal_git_evidence_item(self.root, tool_item, default_commit=head)
        self.assertNotIn("blob_sha", tool_item)
        empty_item: dict[str, object] = {"type": "code"}
        reviews._seal_git_evidence_item(self.root, empty_item, default_commit=head)
        self.assertNotIn("blob_sha", empty_item)
        with self.assertRaisesRegex(foundation.ArchitectureError, "escapes repository"):
            reviews._seal_git_evidence_item(
                self.root, {"type": "code", "path": "../escape.py"}, default_commit=head
            )
        with self.assertRaisesRegex(foundation.ArchitectureError, "valid Git commit"):
            reviews._seal_git_evidence_item(
                self.root,
                {"type": "code", "path": "app.py"},
                default_commit="not-a-sha",
            )
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "Cannot resolve Git evidence object"
        ):
            reviews._seal_git_evidence_item(
                self.root,
                {"type": "code", "path": "missing-file.py"},
                default_commit=head,
            )

        bad_review = config_root / "reviews" / "bad-seal.yaml"
        bad_review.write_text("schema_version: '1.1'\n", encoding="utf-8")
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "output_path or in_place"
        ):
            reviews.seal_review(
                self.root, bad_review, output_path=bad_review, in_place=True
            )
        with self.assertRaisesRegex(foundation.ArchitectureError, "missing a 'review'"):
            reviews.seal_review(self.root, bad_review)
        signed_review = config_root / "reviews" / "signed-seal.yaml"
        signed_review.write_text(
            "schema_version: '1.1'\nreview:\n  signature:\n    identity: v\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "Cannot reseal a signed review"
        ):
            reviews.seal_review(
                self.root, signed_review, output_path=config_root / "reviews" / "o.yaml"
            )

        # 3) providers.provider_dependency_inputs & run_evidence_provider guards
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "escapes the project"
        ):
            providers.provider_dependency_inputs(self.root, ["../outside"])
        with self.assertRaisesRegex(foundation.ArchitectureError, "matches nothing"):
            providers.provider_dependency_inputs(self.root, ["no-such-dir/**"])
        sym_dir = self.root / "symdir"
        sym_dir.mkdir(exist_ok=True)
        (sym_dir / "link.md").write_text("# readme\n", encoding="utf-8")
        (self.root / "README.md").write_text("# readme\n", encoding="utf-8")
        try:
            with (
                patch.object(Path, "is_symlink", return_value=True),
                self.assertRaisesRegex(foundation.ArchitectureError, "symbolic links"),
            ):
                providers.provider_dependency_inputs(self.root, ["symdir"])
        finally:
            (sym_dir / "link.md").unlink(missing_ok=True)
            sym_dir.rmdir()

        fake_catalog = (
            config_root / "catalog.yaml",
            {
                "det": {
                    "id": "det",
                    "trust": "deterministic",
                    "detect": ["marker.txt"],
                },
                "custom": {
                    "id": "custom",
                    "trust": "advisory",
                    "detect": ["marker.txt"],
                },
            },
        )
        with (
            patch.object(
                providers, "load_evidence_provider_catalog", return_value=fake_catalog
            ),
            self.assertRaisesRegex(
                foundation.ArchitectureError, "Unknown evidence provider"
            ),
        ):
            providers.run_evidence_provider(self.root, "missing-provider")

        def _run_with_cfg(
            provider_id: str,
            cfg: dict[str, object],
            *,
            output_path: Path | None = None,
        ) -> None:
            with (
                patch.object(
                    providers,
                    "load_evidence_provider_catalog",
                    return_value=fake_catalog,
                ),
                patch.object(
                    providers,
                    "validate_evidence_provider_config",
                    return_value=({}, {provider_id: cfg}),
                ),
            ):
                providers.run_evidence_provider(
                    self.root, provider_id, output_path=output_path
                )

        with self.assertRaisesRegex(foundation.ArchitectureError, "disabled"):
            _run_with_cfg("det", {"enabled": False})
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "dependency_inputs closure"
        ):
            _run_with_cfg(
                "det",
                {"enabled": True, "dependency_inputs": [], "cache_mode": "unbound"},
            )
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "no matching project markers"
        ):
            _run_with_cfg(
                "custom",
                {
                    "enabled": True,
                    "dependency_inputs": ["README.md"],
                    "cache_mode": "isolated",
                    "allow_without_detection": False,
                },
            )
        existing_out = config_root / "evidence" / "already.yaml"
        existing_out.parent.mkdir(parents=True, exist_ok=True)
        existing_out.write_text("existing: true\n", encoding="utf-8")
        base_cfg = {
            "enabled": True,
            "dependency_inputs": ["README.md"],
            "cache_mode": "isolated",
            "allow_without_detection": True,
            "command": [sys.executable, "-c", "pass"],
            "output_source": "stdout",
        }
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "Refusing to overwrite evidence artifact"
        ):
            _run_with_cfg("custom", base_cfg, output_path=existing_out)
        sidecar_out = config_root / "evidence" / "sidecar.yaml"
        sidecar_out.with_suffix(".stdout").write_text("old", encoding="utf-8")
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "Refusing to overwrite evidence output beside"
        ):
            _run_with_cfg("custom", base_cfg, output_path=sidecar_out)
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "must use \\{evidence_output\\}"
        ):
            _run_with_cfg(
                "custom",
                {**base_cfg, "output_source": "file"},
                output_path=config_root / "evidence" / "f1.yaml",
            )
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "without file output"
        ):
            _run_with_cfg(
                "custom",
                {
                    **base_cfg,
                    "output_source": "stdout",
                    "command": [sys.executable, "{evidence_output}"],
                },
                output_path=config_root / "evidence" / "f2.yaml",
            )

        # 4) benchmark.validate_benchmark_context_budget guards
        manifest_sha = "a" * 64
        prov_inputs = [
            {
                "role": "context-manifest",
                "path": "m.yaml",
                "sha256": manifest_sha,
            },
            {
                "role": "benchmark-context-schema",
                "path": "s.json",
                "sha256": "b" * 64,
            },
        ]
        base_obs = {
            "benchmark": {
                "condition": "full",
                "context_budget": {
                    "condition": "full",
                    "manifest_path": "m.yaml",
                    "manifest_sha256": manifest_sha,
                    "inputs": [],
                },
            },
            "cases": [{"skill": "project-architecture-audit", "fixture": "fx"}],
        }
        obs_bad_cond = json.loads(json.dumps(base_obs))
        obs_bad_cond["benchmark"]["context_budget"]["condition"] = "compressed"
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "condition does not match"
        ):
            benchmark.validate_benchmark_context_budget(
                root=self.root,
                commit=head,
                observed=obs_bad_cond,
                provenance_inputs=prov_inputs,
            )
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "lacks manifest provenance"
        ):
            benchmark.validate_benchmark_context_budget(
                root=self.root,
                commit=head,
                observed=base_obs,
                provenance_inputs=[],
            )
        obs_bad_bind = json.loads(json.dumps(base_obs))
        obs_bad_bind["benchmark"]["context_budget"]["manifest_sha256"] = "0" * 64
        with self.assertRaisesRegex(
            foundation.ArchitectureError, "binding does not match"
        ):
            benchmark.validate_benchmark_context_budget(
                root=self.root,
                commit=head,
                observed=obs_bad_bind,
                provenance_inputs=prov_inputs,
            )
        with (
            patch.object(
                benchmark,
                "git_blob_bytes",
                side_effect=[b"{bad json", b"x: 1\n"],
            ),
            self.assertRaisesRegex(
                foundation.ArchitectureError, "manifest or schema is invalid"
            ),
        ):
            benchmark.validate_benchmark_context_budget(
                root=self.root,
                commit=head,
                observed=base_obs,
                provenance_inputs=prov_inputs,
            )
        with (
            patch.object(
                benchmark,
                "git_blob_bytes",
                side_effect=[b"{}", b"- list-not-map\n"],
            ),
            self.assertRaisesRegex(foundation.ArchitectureError, "must be a mapping"),
        ):
            benchmark.validate_benchmark_context_budget(
                root=self.root,
                commit=head,
                observed=base_obs,
                provenance_inputs=prov_inputs,
            )
        with (
            patch.object(
                benchmark,
                "git_blob_bytes",
                side_effect=[
                    b'{"type":"object","required":["needed"]}',
                    b"other: 1\n",
                ],
            ),
            self.assertRaisesRegex(foundation.ArchitectureError, "fails its schema"),
        ):
            benchmark.validate_benchmark_context_budget(
                root=self.root,
                commit=head,
                observed=base_obs,
                provenance_inputs=prov_inputs,
            )
        with (
            patch.object(
                benchmark,
                "git_blob_bytes",
                side_effect=[b"{}", b"treatments: []\n"],
            ),
            patch.object(
                benchmark, "validate_benchmark_ablation_contract", return_value={}
            ),
            self.assertRaisesRegex(foundation.ArchitectureError, "lacks treatment"),
        ):
            benchmark.validate_benchmark_context_budget(
                root=self.root,
                commit=head,
                observed=base_obs,
                provenance_inputs=prov_inputs,
            )
        treatment = {
            ("full", "project-architecture-audit"): {
                "skill_metadata": ["README.md"],
                "skill_body": [],
                "references": [],
                "knowledge": [],
                "tool_descriptions": [],
                "artifact_inputs": ["$fixture-tree"],
            }
        }
        obs_dup = json.loads(json.dumps(base_obs))
        obs_dup["benchmark"]["context_budget"]["inputs"] = [
            {"role": "skill-metadata", "path": "README.md", "sha256": "0" * 64},
            {"role": "skill-metadata", "path": "README.md", "sha256": "0" * 64},
        ]
        with (
            patch.object(
                benchmark,
                "git_blob_bytes",
                side_effect=[
                    b"{}",
                    b"ok: 1\n",
                    b"hello",
                ],
            ),
            patch.object(
                benchmark,
                "validate_benchmark_ablation_contract",
                return_value=treatment,
            ),
            self.assertRaisesRegex(foundation.ArchitectureError, "hash mismatch"),
        ):
            benchmark.validate_benchmark_context_budget(
                root=self.root,
                commit=head,
                observed=obs_dup,
                provenance_inputs=prov_inputs,
            )
        obs_non_utf8 = json.loads(json.dumps(base_obs))
        obs_non_utf8["benchmark"]["context_budget"]["inputs"] = [
            {"role": "skill-metadata", "path": "README.md", "sha256": "0" * 64},
        ]
        with (
            patch.object(
                benchmark,
                "git_blob_bytes",
                side_effect=[b"{}", b"ok: 1\n", b"\xff\xfe"],
            ),
            patch.object(
                benchmark,
                "validate_benchmark_ablation_contract",
                return_value=treatment,
            ),
            self.assertRaisesRegex(foundation.ArchitectureError, "not UTF-8"),
        ):
            benchmark.validate_benchmark_context_budget(
                root=self.root,
                commit=head,
                observed=obs_non_utf8,
                provenance_inputs=prov_inputs,
            )
        obs_unknown_role = json.loads(json.dumps(base_obs))
        obs_unknown_role["benchmark"]["context_budget"]["inputs"] = [
            {"role": "bogus-role", "path": "README.md", "sha256": "0" * 64},
        ]
        with (
            patch.object(
                benchmark,
                "git_blob_bytes",
                side_effect=[b"{}", b"ok: 1\n"],
            ),
            patch.object(
                benchmark,
                "validate_benchmark_ablation_contract",
                return_value=treatment,
            ),
            self.assertRaisesRegex(foundation.ArchitectureError, "unknown role"),
        ):
            benchmark.validate_benchmark_context_budget(
                root=self.root,
                commit=head,
                observed=obs_unknown_role,
                provenance_inputs=prov_inputs,
            )
        obs_stale_art = json.loads(json.dumps(base_obs))
        obs_stale_art["benchmark"]["context_budget"]["inputs"] = [
            {
                "role": "artifact-input",
                "path": "fx",
                "sha256": "0" * 64,
                "file_count": 1,
                "bytes": 1,
            },
        ]
        with (
            patch.object(
                benchmark,
                "git_blob_bytes",
                side_effect=[b"{}", b"ok: 1\n"],
            ),
            patch.object(
                benchmark,
                "validate_benchmark_ablation_contract",
                return_value=treatment,
            ),
            patch.object(benchmark, "git_tree_manifest", return_value=("1" * 64, 2)),
            patch.object(benchmark, "git_tree_bytes", return_value=20),
            self.assertRaisesRegex(
                foundation.ArchitectureError, "artifact input is stale"
            ),
        ):
            benchmark.validate_benchmark_context_budget(
                root=self.root,
                commit=head,
                observed=obs_stale_art,
                provenance_inputs=prov_inputs,
            )
        obs_repeat = json.loads(json.dumps(base_obs))
        obs_repeat["benchmark"]["context_budget"]["inputs"] = [
            {
                "role": "artifact-input",
                "path": "fx",
                "sha256": "1" * 64,
                "file_count": 2,
                "bytes": 20,
            },
            {
                "role": "artifact-input",
                "path": "fx",
                "sha256": "1" * 64,
                "file_count": 2,
                "bytes": 20,
            },
        ]
        with (
            patch.object(
                benchmark,
                "git_blob_bytes",
                side_effect=[b"{}", b"ok: 1\n"],
            ),
            patch.object(
                benchmark,
                "validate_benchmark_ablation_contract",
                return_value=treatment,
            ),
            patch.object(benchmark, "git_tree_manifest", return_value=("1" * 64, 2)),
            patch.object(benchmark, "git_tree_bytes", return_value=20),
            self.assertRaisesRegex(foundation.ArchitectureError, "repeats input"),
        ):
            benchmark.validate_benchmark_context_budget(
                root=self.root,
                commit=head,
                observed=obs_repeat,
                provenance_inputs=prov_inputs,
            )


if __name__ == "__main__":
    unittest.main()
