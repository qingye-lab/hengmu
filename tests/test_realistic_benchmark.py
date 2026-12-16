from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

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


if __name__ == "__main__":
    unittest.main()
