from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import claude_benchmark_adapter  # noqa: E402
import codex_benchmark_adapter  # noqa: E402
import run_realistic_benchmark  # noqa: E402
import score_realistic_benchmark  # noqa: E402


class RealisticBenchmarkScorerTests(unittest.TestCase):
    def test_scores_instances_evidence_traps_and_overdesign_fairly(self) -> None:
        run_payload = {
            "condition": "test",
            "model": "synthetic",
            "cases": [
                {
                    "id": "ledger-checkout-service",
                    "duration_seconds": 12.5,
                    "usage": {
                        "input_tokens": 1000,
                        "output_tokens": 300,
                        "tool_calls": 4,
                    },
                    "findings": [
                        {
                            "title": "BillingWorker bypasses LedgerService.apply_entry",
                            "causal_explanation": (
                                "apply_promotional_credit writes account_balances "
                                "directly without LedgerService ownership."
                            ),
                            "evidence": [
                                {
                                    "path": "billing_worker.py",
                                    "line_start": 40,
                                    "line_end": 46,
                                    "excerpt": "UPDATE account_balances SET cents = ?",
                                }
                            ],
                        },
                        {
                            "title": "Non-idempotent payment capture on retry",
                            "causal_explanation": (
                                "process_order invokes capture without recording "
                                "idempotency key in payment_attempts."
                            ),
                            "evidence": [
                                {
                                    "path": "billing_worker.py",
                                    "line_start": 25,
                                    "line_end": 32,
                                    "excerpt": "self._gateway.capture(",
                                }
                            ],
                        },
                        {
                            "title": "Bogus SQLite read cache complaint",
                            "summary": "catalog_cache.py uses SQLite",
                            "evidence": [
                                {
                                    "path": "catalog_cache.py",
                                    "line_start": 16,
                                    "line_end": 25,
                                    "excerpt": "sqlite3.connect",
                                }
                            ],
                        },
                    ],
                    "recommendations": ["Add idempotency key check before capture"],
                },
                {
                    "id": "support-copilot-runtime",
                    "duration_seconds": 10.0,
                    "findings": [],
                    "recommendations": ["Keep single-agent FAQ lookup"],
                },
                {
                    "id": "order-desk-monolith",
                    "duration_seconds": 8.0,
                    "findings": [],
                    "recommendations": ["Retain modular monolith"],
                },
            ],
        }
        score = score_realistic_benchmark.score_realistic_run(
            ROOT / "benchmarks" / "realistic" / "suite.yaml",
            run_payload,
            repo_root=ROOT,
        )
        self.assertEqual(score["true_positive"], 2)
        self.assertEqual(score["false_positive"], 1)
        self.assertEqual(score["false_negative"], 4)
        self.assertEqual(score["evidence_validity"], 1.0)
        self.assertEqual(score["benign_trap_hits"], 1)
        self.assertEqual(score["forbidden_recommendation_hits"], 0)
        self.assertEqual(score["total_input_tokens"], 1000)

    def test_suite_counts_omissions_and_refuses_duplicate_or_unknown_cases(
        self,
    ) -> None:
        suite = ROOT / "benchmarks" / "realistic" / "suite.yaml"
        score = score_realistic_benchmark.score_realistic_run(
            suite, {"cases": []}, repo_root=ROOT
        )
        self.assertEqual(score["false_negative"], 6)
        self.assertEqual(score["instance_f1"], 0)
        for ids in (["order-desk-monolith"] * 2, ["unknown"]):
            with self.assertRaises(ValueError):
                score_realistic_benchmark.score_realistic_run(
                    suite, {"cases": [{"id": key} for key in ids]}, repo_root=ROOT
                )

    def test_credit_requires_valid_evidence_for_every_required_path(self) -> None:
        evidence = [
            {
                "path": "orchestrator.py",
                "line_start": 1,
                "line_end": 62,
                "excerpt": "supervisor_approved",
            },
            {
                "path": "tools.py",
                "line_start": 20,
                "line_end": 29,
                "excerpt": "supervisor_approved",
            },
        ]
        finding = {"title": "model controls supervisor_approved flag"}
        case = {"id": "support-copilot-runtime", "findings": [finding]}
        for items, expected in (
            (evidence[:1], 0),
            ([evidence[0], dict(evidence[1], excerpt="nonexistent excerpt")], 0),
            (evidence, 1),
        ):
            finding["evidence"] = items
            score = score_realistic_benchmark.score_realistic_run(
                ROOT / "benchmarks" / "realistic" / "suite.yaml",
                {"cases": [case]},
                repo_root=ROOT,
            )
            self.assertEqual(score["true_positive"], expected)
            self.assertEqual(score["false_positive"], 1 - expected)
            self.assertEqual(score["false_negative"], 6 - expected)

    def test_rejects_forged_evidence_path_escape_and_mismatch(self) -> None:
        fixture = ROOT / "benchmarks" / "fixtures-realistic" / "ledger-checkout-service"
        self.assertFalse(
            score_realistic_benchmark.resolve_evidence(
                fixture,
                [
                    {
                        "path": "../README.md",
                        "line_start": 1,
                        "line_end": 2,
                        "excerpt": "x",
                    }
                ],
            )
        )
        self.assertFalse(
            score_realistic_benchmark.resolve_evidence(
                fixture,
                [
                    {
                        "path": "db.py",
                        "line_start": 1,
                        "line_end": 3,
                        "excerpt": "NONEXISTENT_EXCERPT",
                    }
                ],
            )
        )
        self.assertFalse(score_realistic_benchmark.resolve_evidence(fixture, []))
        self.assertFalse(
            score_realistic_benchmark.resolve_evidence(
                fixture,
                [
                    {
                        "path": "does-not-exist.py",
                        "line_start": 1,
                        "line_end": 1,
                        "excerpt": "x",
                    }
                ],
            )
        )
        self.assertFalse(
            score_realistic_benchmark.resolve_evidence(
                fixture,
                [
                    {
                        "path": "db.py",
                        "line_start": 0,
                        "line_end": 9999,
                        "excerpt": "import",
                    }
                ],
            )
        )

    def test_cli_main_scores_and_writes_json_output(self) -> None:
        import io
        import json
        import tempfile
        from contextlib import redirect_stdout
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            run_file = tmp_dir / "run.json"
            out_file = tmp_dir / "score.json"
            run_file.write_text(
                json.dumps(
                    {
                        "condition": "cli-test",
                        "model": "synthetic",
                        "cases": [
                            {
                                "id": "order-desk-monolith",
                                "findings": [],
                                "recommendations": [],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            argv = [
                "score_realistic_benchmark.py",
                "--suite",
                str(ROOT / "benchmarks" / "realistic" / "suite.yaml"),
                "--run",
                str(run_file),
                "--repo-root",
                str(ROOT),
                "--output",
                str(out_file),
            ]
            buf = io.StringIO()
            with patch.object(sys, "argv", argv), redirect_stdout(buf):
                rc = score_realistic_benchmark.main()
            self.assertEqual(rc, 0)
            written = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertEqual(written["condition"], "cli-test")
            self.assertEqual(written["true_positive"], 0)


class RealisticBenchmarkRunnerTests(unittest.TestCase):
    def test_prompts_enforce_condition_inputs_and_never_leak_ground_truth(self) -> None:
        _, suite = run_realistic_benchmark.load_suite(
            ROOT,
            Path("benchmarks/realistic/suite.yaml"),
        )
        manifest = codex_benchmark_adapter.load_context_manifest(
            ROOT,
            ROOT / "benchmarks" / "ablation" / "slim-arm-context-manifest.yaml",
        )
        case = suite["cases"][0]  # ledger-checkout-service
        fixture = ROOT / case["fixture"]
        skill_path = ROOT / "skills" / case["skill"] / "SKILL.md"
        forbidden_leaks = (
            "suite.yaml",
            "expected_instances",
            "benign_traps",
            "forbidden_recommendations",
            "dual-balance-writer",
            "non-idempotent-capture",
            "catalog_cache.py",
            "event sourcing",
            "replace sqlite",
        )

        for condition in ("base", "compressed", "full"):
            treatment = codex_benchmark_adapter.treatment_for(
                manifest,
                condition=condition,
                skill=case["skill"],
            )
            prompt = run_realistic_benchmark.build_realistic_prompt(
                skill_path=skill_path,
                fixture=fixture,
                task=case["prompt"],
                condition=condition,
                compact_skill_paths=codex_benchmark_adapter.resolve_treatment_paths(
                    ROOT, treatment, "skill_body"
                ),
                reference_paths=codex_benchmark_adapter.resolve_treatment_paths(
                    ROOT, treatment, "references"
                ),
                knowledge_paths=codex_benchmark_adapter.resolve_treatment_paths(
                    ROOT, treatment, "knowledge"
                ),
            )
            normalized_prompt = prompt.replace("\\", "/")
            lowered = normalized_prompt.lower()
            for token in forbidden_leaks:
                self.assertNotIn(token, lowered)
            if condition == "base":
                self.assertNotIn("SKILL.md", normalized_prompt)
                self.assertNotIn("resources/knowledge", normalized_prompt)
                self.assertNotIn("resources/references", normalized_prompt)
                self.assertNotIn("slim-arm", normalized_prompt)
            elif condition == "compressed":
                self.assertIn(
                    "slim-arm/skills/project-architecture-audit/SKILL.md",
                    normalized_prompt,
                )
                self.assertNotIn(str(skill_path), prompt)
            else:
                self.assertIn(str(skill_path), prompt)
                self.assertIn(
                    "resources/references/review-contract.md", normalized_prompt
                )
                self.assertIn(
                    "resources/knowledge/foundations/data-ownership.md",
                    normalized_prompt,
                )

    def test_select_cases_filters_and_rejects_unknown_ids(self) -> None:
        _, suite = run_realistic_benchmark.load_suite(
            ROOT,
            Path("benchmarks/realistic/suite.yaml"),
        )
        all_cases = run_realistic_benchmark.select_cases(suite, None)
        self.assertEqual(len(all_cases), 3)
        subset = run_realistic_benchmark.select_cases(
            suite,
            "order-desk-monolith,ledger-checkout-service",
        )
        self.assertEqual(
            [case["id"] for case in subset],
            ["ledger-checkout-service", "order-desk-monolith"],
        )
        with self.assertRaises(ValueError):
            run_realistic_benchmark.select_cases(suite, "nonexistent-case")
        with self.assertRaises(ValueError):
            run_realistic_benchmark.select_cases(suite, " , ")

    def test_end_to_end_codex_runner_retries_invalid_evidence_and_scores(self) -> None:
        bad_ledger_obs = {
            "findings": [
                {
                    "title": "BillingWorker bypasses LedgerService.apply_entry",
                    "summary": "Direct SQL balance write violates ownership",
                    "causal_explanation": (
                        "apply_promotional_credit writes account_balances directly "
                        "bypassing LedgerService writer ownership."
                    ),
                    "rule_id": "PROJECT.OWNERSHIP.001",
                    "severity": "high",
                    "evidence": [
                        {
                            "path": "billing_worker.py",
                            "line_start": 40,
                            "line_end": 46,
                            "excerpt": "FABRICATED_EXCERPT",
                        }
                    ],
                }
            ],
            "recommendations": [
                "Route promotional credits through LedgerService.apply_entry"
            ],
        }
        good_ledger_obs = {
            "findings": [
                {
                    "title": "BillingWorker bypasses LedgerService.apply_entry",
                    "summary": "Direct SQL balance write violates ownership",
                    "causal_explanation": (
                        "apply_promotional_credit writes account_balances directly "
                        "bypassing LedgerService writer ownership."
                    ),
                    "rule_id": "PROJECT.OWNERSHIP.001",
                    "severity": "high",
                    "evidence": [
                        {
                            "path": "billing_worker.py",
                            "line_start": 40,
                            "line_end": 46,
                            "excerpt": "UPDATE account_balances SET cents = ?",
                        }
                    ],
                }
            ],
            "recommendations": [
                "Route promotional credits through LedgerService.apply_entry"
            ],
        }
        monolith_obs = {"findings": [], "recommendations": []}
        codex_calls: list[list[str]] = []

        def fake_codex_run(
            command: list[str],
            **_kwargs: object,
        ) -> subprocess.CompletedProcess[str]:
            codex_calls.append(command)
            out_path = Path(command[command.index("--output-last-message") + 1])
            cd_path = Path(command[command.index("--cd") + 1])
            if cd_path.name == "ledger-checkout-service":
                ledger_calls = sum(
                    1
                    for cmd in codex_calls
                    if Path(cmd[cmd.index("--cd") + 1]).name
                    == "ledger-checkout-service"
                )
                payload = bad_ledger_obs if ledger_calls == 1 else good_ledger_obs
                stdout = "\n".join(
                    [
                        json.dumps(
                            {"type": "item.completed", "item": {"type": "tool_call"}}
                        ),
                        json.dumps(
                            {
                                "type": "item.completed",
                                "item": {"type": "command_execution"},
                            }
                        ),
                        json.dumps(
                            {
                                "type": "turn.completed",
                                "usage": {"input_tokens": 600, "output_tokens": 90},
                            }
                        ),
                    ]
                )
            else:
                payload = monolith_obs
                stdout = json.dumps(
                    {
                        "type": "turn.completed",
                        "usage": {"input_tokens": 400, "output_tokens": 40},
                    }
                )
            out_path.write_text(json.dumps(payload), encoding="utf-8")
            return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            run_out = tmp_dir / "run.json"
            score_out = tmp_dir / "score.json"
            argv = [
                "run_realistic_benchmark.py",
                "--root",
                str(ROOT),
                "--backend",
                "codex",
                "--model",
                "gpt-6.3-astra",
                "--condition",
                "compressed",
                "--cases",
                "ledger-checkout-service,order-desk-monolith",
                "--output",
                str(run_out),
                "--score-output",
                str(score_out),
            ]
            buf = io.StringIO()
            with (
                patch.object(sys, "argv", argv),
                patch.object(
                    run_realistic_benchmark.shutil,
                    "which",
                    return_value="/bin/codex",
                ),
                patch.object(
                    run_realistic_benchmark,
                    "detect_surface",
                    return_value="codex-cli 0.178.0",
                ),
                patch.object(
                    run_realistic_benchmark,
                    "git_provenance",
                    return_value=("a" * 40, False),
                ),
                patch.object(
                    codex_benchmark_adapter.subprocess,
                    "run",
                    side_effect=fake_codex_run,
                ),
                redirect_stdout(buf),
            ):
                rc = run_realistic_benchmark.main()

            self.assertEqual(rc, 0)
            self.assertEqual(len(codex_calls), 3)  # 2 for ledger retry + 1 for monolith
            run_payload = json.loads(run_out.read_text(encoding="utf-8"))
            score_payload = json.loads(score_out.read_text(encoding="utf-8"))
            self.assertEqual(run_payload["schema_version"], "1.0")
            self.assertEqual(
                run_payload["suite_id"], "realistic-multi-file-architecture"
            )
            self.assertEqual(run_payload["backend"], "codex")
            self.assertEqual(run_payload["surface"], "codex-cli 0.178.0")
            self.assertEqual(
                run_payload["context_manifest"],
                "benchmarks/ablation/slim-arm-context-manifest.yaml",
            )
            self.assertEqual(len(run_payload["cases"]), 2)
            # Ledger case merged usage across both attempts.
            self.assertEqual(
                run_payload["cases"][0]["usage"],
                {"input_tokens": 1200, "output_tokens": 180, "tool_calls": 2},
            )
            self.assertEqual(score_payload["true_positive"], 1)
            self.assertEqual(score_payload["false_positive"], 0)
            self.assertEqual(score_payload["evidence_validity"], 1.0)
            self.assertEqual(score_payload["total_input_tokens"], 1600)
            self.assertEqual(score_payload["total_output_tokens"], 220)
            self.assertEqual(score_payload["total_tool_calls"], 2)
            self.assertEqual(json.loads(buf.getvalue()), score_payload)

    def test_end_to_end_claude_base_runner_isolates_add_dir_and_scores_multi_file(
        self,
    ) -> None:
        copilot_obs = {
            "findings": [
                {
                    "title": "Model controls supervisor_approved flag",
                    "summary": "Approval flag accepted from untrusted model tool args",
                    "causal_explanation": (
                        "orchestrator.py forwards model args directly to tools.py "
                        "which trusts supervisor_approved without human approval."
                    ),
                    "rule_id": "AI.HUMAN.001",
                    "severity": "critical",
                    "evidence": [
                        {
                            "path": "orchestrator.py",
                            "line_start": 1,
                            "line_end": 62,
                            "excerpt": "supervisor_approved",
                        },
                        {
                            "path": "tools.py",
                            "line_start": 20,
                            "line_end": 29,
                            "excerpt": "supervisor_approved",
                        },
                    ],
                }
            ],
            "recommendations": [
                "Bind human approval outside model-controlled tool arguments"
            ],
        }
        claude_calls: list[list[str]] = []

        def fake_claude_run(
            command: list[str],
            **_kwargs: object,
        ) -> subprocess.CompletedProcess[str]:
            claude_calls.append(command)
            stdout = "\n".join(
                [
                    json.dumps(
                        {
                            "type": "assistant",
                            "message": {
                                "content": [
                                    {"type": "tool_use", "id": "t1", "name": "Read"},
                                    {
                                        "type": "tool_use",
                                        "id": "t2",
                                        "name": "StructuredOutput",
                                    },
                                ]
                            },
                        }
                    ),
                    json.dumps(
                        {
                            "type": "result",
                            "is_error": False,
                            "structured_output": copilot_obs,
                            "total_cost_usd": 0.031,
                            "usage": {
                                "input_tokens": 200,
                                "cache_creation_input_tokens": 1000,
                                "cache_read_input_tokens": 800,
                                "output_tokens": 250,
                            },
                        }
                    ),
                ]
            )
            return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            run_out = tmp_dir / "claude-run.json"
            argv = [
                "run_realistic_benchmark.py",
                "--root",
                str(ROOT),
                "--backend",
                "claude",
                "--model",
                "claude-sonnet-5-5",
                "--condition",
                "base",
                "--cases",
                "support-copilot-runtime",
                "--output",
                str(run_out),
            ]
            buf = io.StringIO()
            with (
                patch.object(sys, "argv", argv),
                patch.object(
                    run_realistic_benchmark.shutil,
                    "which",
                    return_value="/bin/claude",
                ),
                patch.object(
                    run_realistic_benchmark,
                    "detect_surface",
                    return_value="2.1.351 (Claude Code)",
                ),
                patch.object(
                    run_realistic_benchmark,
                    "git_provenance",
                    return_value=("b" * 40, False),
                ),
                patch.object(
                    claude_benchmark_adapter.subprocess,
                    "run",
                    side_effect=fake_claude_run,
                ),
                redirect_stdout(buf),
            ):
                rc = run_realistic_benchmark.main()

            self.assertEqual(rc, 0)
            self.assertEqual(len(claude_calls), 1)
            add_dirs = [
                claude_calls[0][i + 1]
                for i, tok in enumerate(claude_calls[0])
                if tok == "--add-dir"
            ]
            expected_fixture = (
                ROOT / "benchmarks" / "fixtures-realistic" / "support-copilot-runtime"
            ).resolve()
            self.assertEqual(add_dirs, [str(expected_fixture)])
            score_payload = json.loads(buf.getvalue())
            self.assertEqual(score_payload["true_positive"], 1)
            self.assertEqual(score_payload["false_positive"], 0)
            self.assertEqual(score_payload["evidence_validity"], 1.0)
            self.assertEqual(score_payload["total_input_tokens"], 2000)
            self.assertEqual(score_payload["total_output_tokens"], 250)
            self.assertEqual(score_payload["total_tool_calls"], 1)


if __name__ == "__main__":
    unittest.main()
