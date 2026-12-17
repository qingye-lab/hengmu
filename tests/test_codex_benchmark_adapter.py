from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = ROOT / "scripts" / "codex_benchmark_adapter.py"
SPEC = importlib.util.spec_from_file_location("codex_benchmark_adapter", SCRIPT_PATH)
assert SPEC and SPEC.loader
codex_benchmark_adapter = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(codex_benchmark_adapter)


class CodexBenchmarkAdapterTests(unittest.TestCase):
    def test_allowed_rules_come_from_machine_rule_packs(self) -> None:
        rule_ids = codex_benchmark_adapter.allowed_rule_ids(ROOT)
        self.assertIn("PROJECT.IDEMPOTENCY.001", rule_ids)
        self.assertIn("AI.TOOL.002", rule_ids)
        self.assertNotIn("pattern.idempotency-key", rule_ids)

    def test_prompt_tradeoff_vocabulary_matches_observation_schema(self) -> None:
        schema = json.loads(
            (
                ROOT / "resources" / "schemas" / "benchmark-observation.schema.json"
            ).read_text(encoding="utf-8")
        )
        schema_tradeoffs = schema["properties"]["observed_decision"]["properties"][
            "compared_tradeoffs"
        ]["items"]["enum"]
        self.assertEqual(
            list(codex_benchmark_adapter.CANONICAL_TRADEOFFS),
            schema_tradeoffs,
        )

    def test_evidence_validation_requires_a_verbatim_contiguous_excerpt(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = Path(temporary)
            (fixture / "sample.py").write_text(
                "def run():\n    return True\n",
                encoding="utf-8",
            )
            valid = {
                "observed_findings": [
                    {
                        "rule_id": "PROJECT.TEST.001",
                        "evidence": [
                            {
                                "path": "sample.py",
                                "line_start": 2,
                                "line_end": 2,
                                "excerpt": "    return True",
                            }
                        ],
                    }
                ]
            }
            self.assertEqual(
                codex_benchmark_adapter.evidence_errors(valid, fixture),
                [],
            )
            valid["observed_findings"][0]["evidence"][0]["excerpt"] = "..."
            self.assertTrue(
                codex_benchmark_adapter.evidence_errors(valid, fixture),
            )

    def test_solution_prompt_uses_canonical_option_and_tradeoff_ids(self) -> None:
        prompt = codex_benchmark_adapter.build_prompt(
            skill_path=ROOT / "skills" / "architecture-solution-advisor" / "SKILL.md",
            knowledge_root=ROOT / "resources" / "knowledge",
            fixture=ROOT / "benchmarks" / "fixtures" / "render-job-processing",
            task="Choose a proportional architecture.",
        )
        self.assertIn("style.web-queue-worker becomes web-queue-worker", prompt)
        self.assertIn("delivery-semantics", prompt)
        self.assertIn("never combine dimensions", prompt)

    def test_base_prompt_does_not_disclose_skill_or_knowledge_locations(self) -> None:
        skill_path = ROOT / "skills" / "project-architecture-audit" / "SKILL.md"
        knowledge_root = ROOT / "resources" / "knowledge"
        prompt = codex_benchmark_adapter.build_prompt(
            skill_path=skill_path,
            knowledge_root=knowledge_root,
            fixture=ROOT / "benchmarks" / "fixtures" / "desktop-sqlite-catalog",
            task="Audit only directly proved risks.",
            condition="base",
        )
        self.assertNotIn(str(skill_path), prompt)
        self.assertNotIn(str(knowledge_root), prompt)
        self.assertNotIn("Read and follow the Skill", prompt)

    def test_compressed_treatment_uses_only_manifest_declared_inputs(self) -> None:
        manifest = codex_benchmark_adapter.load_context_manifest(
            ROOT,
            ROOT / "benchmarks" / "ablation" / "context-manifest.yaml",
        )
        treatment = codex_benchmark_adapter.treatment_for(
            manifest,
            condition="compressed",
            skill="architecture-solution-advisor",
        )
        compact = codex_benchmark_adapter.resolve_treatment_paths(
            ROOT,
            treatment,
            "skill_body",
        )
        knowledge = codex_benchmark_adapter.resolve_treatment_paths(
            ROOT,
            treatment,
            "knowledge",
        )
        prompt = codex_benchmark_adapter.build_prompt(
            skill_path=ROOT / "skills" / "architecture-solution-advisor" / "SKILL.md",
            knowledge_root=ROOT / "resources" / "knowledge",
            fixture=ROOT / "benchmarks" / "fixtures" / "render-job-processing",
            task="Select a proportional architecture.",
            condition="compressed",
            compact_skill_paths=compact,
            knowledge_paths=knowledge,
        )
        self.assertIn(str(compact[0]), prompt)
        self.assertIn(str(knowledge[0]), prompt)
        self.assertNotIn(
            str(ROOT / "skills" / "architecture-solution-advisor" / "SKILL.md"),
            prompt,
        )

    def test_full_treatment_uses_declared_references_and_shared_knowledge(self) -> None:
        manifest = codex_benchmark_adapter.load_context_manifest(
            ROOT,
            ROOT / "benchmarks" / "ablation" / "context-manifest.yaml",
        )
        full = codex_benchmark_adapter.treatment_for(
            manifest,
            condition="full",
            skill="architecture-solution-advisor",
        )
        compressed = codex_benchmark_adapter.treatment_for(
            manifest,
            condition="compressed",
            skill="architecture-solution-advisor",
        )
        references = codex_benchmark_adapter.resolve_treatment_paths(
            ROOT,
            full,
            "references",
        )
        knowledge = codex_benchmark_adapter.resolve_treatment_paths(
            ROOT,
            full,
            "knowledge",
        )
        prompt = codex_benchmark_adapter.build_prompt(
            skill_path=ROOT / "skills" / "architecture-solution-advisor" / "SKILL.md",
            knowledge_root=ROOT / "resources" / "knowledge",
            fixture=ROOT / "benchmarks" / "fixtures" / "render-job-processing",
            task="Select a proportional architecture.",
            condition="full",
            reference_paths=references,
            knowledge_paths=knowledge,
        )
        self.assertEqual(full["knowledge"], compressed["knowledge"])
        self.assertIn(str(references[0]), prompt)
        self.assertIn(str(knowledge[0]), prompt)
        self.assertNotIn("The architecture knowledge catalog is read-only at", prompt)

    def test_slim_arm_compressed_treatment_binds_slim_skill_and_references(
        self,
    ) -> None:
        manifest = codex_benchmark_adapter.load_context_manifest(
            ROOT,
            ROOT / "benchmarks" / "ablation" / "slim-arm-context-manifest.yaml",
        )
        treatment = codex_benchmark_adapter.treatment_for(
            manifest,
            condition="compressed",
            skill="project-architecture-audit",
        )
        compact = codex_benchmark_adapter.resolve_treatment_paths(
            ROOT,
            treatment,
            "skill_body",
        )
        references = codex_benchmark_adapter.resolve_treatment_paths(
            ROOT,
            treatment,
            "references",
        )
        knowledge = codex_benchmark_adapter.resolve_treatment_paths(
            ROOT,
            treatment,
            "knowledge",
        )
        prompt = codex_benchmark_adapter.build_prompt(
            skill_path=ROOT / "skills" / "project-architecture-audit" / "SKILL.md",
            knowledge_root=ROOT / "resources" / "knowledge",
            fixture=ROOT / "benchmarks" / "fixtures" / "account-balance-updates",
            task="Audit data ownership.",
            condition="compressed",
            compact_skill_paths=compact,
            reference_paths=references,
            knowledge_paths=knowledge,
        )
        self.assertIn(
            str(
                ROOT
                / "benchmarks"
                / "ablation"
                / "slim-arm"
                / "skills"
                / "project-architecture-audit"
                / "SKILL.md"
            ),
            prompt,
        )
        self.assertIn(
            str(
                ROOT
                / "benchmarks"
                / "ablation"
                / "slim-arm"
                / "resources"
                / "references"
                / "audit-run.md"
            ),
            prompt,
        )
        self.assertNotIn(
            str(ROOT / "skills" / "project-architecture-audit" / "SKILL.md"),
            prompt,
        )

    def test_parse_codex_jsonl_usage_sums_turns_and_deduplicates_tool_calls(
        self,
    ) -> None:
        stdout = "\n".join(
            [
                "non-json warning line",
                "",
                json.dumps("not-an-object"),
                json.dumps(
                    {
                        "type": "item.completed",
                        "item": {"id": "item_1", "type": "tool_call", "name": "shell"},
                    }
                ),
                json.dumps(
                    {
                        "type": "item.completed",
                        "item": {
                            "id": "item_2",
                            "type": "command_execution",
                            "command": "ls",
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "item.completed",
                        "item": {"id": "item_3", "type": "tool_call", "name": "shell"},
                    }
                ),
                json.dumps(
                    {
                        "type": "item.completed",
                        "item": {
                            "id": "item_4",
                            "type": "command_execution",
                            "command": "cat catalog.py",
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "turn.completed",
                        "usage": {"input_tokens": 1200, "output_tokens": 140},
                    }
                ),
                json.dumps(
                    {
                        "type": "turn.completed",
                        "usage": {"input_tokens": 800, "output_tokens": 60},
                    }
                ),
            ]
        )
        usage = codex_benchmark_adapter.parse_codex_jsonl_usage(stdout)
        self.assertEqual(
            usage,
            {"input_tokens": 2000, "output_tokens": 200, "tool_calls": 2},
        )
        self.assertNotIn("cost_usd", usage)

    def test_parse_codex_jsonl_usage_fallback_zero_and_missing_safety(self) -> None:
        fallback_stdout = "\n".join(
            [
                json.dumps(
                    {
                        "type": "item.completed",
                        "item": {"type": "command_execution"},
                    }
                ),
                json.dumps(
                    {
                        "type": "item.completed",
                        "item": {"type": "mcp_tool_call"},
                    }
                ),
                json.dumps(
                    {
                        "type": "item.completed",
                        "item": {"type": "agent_message"},
                    }
                ),
                json.dumps(
                    {
                        "type": "turn.completed",
                        "usage": {"input_tokens": 500, "output_tokens": 50},
                    }
                ),
            ]
        )
        self.assertEqual(
            codex_benchmark_adapter.parse_codex_jsonl_usage(fallback_stdout),
            {"input_tokens": 500, "output_tokens": 50, "tool_calls": 2},
        )

        zero_tools_stdout = json.dumps(
            {
                "type": "turn.completed",
                "usage": {"input_tokens": 300, "output_tokens": 25},
            }
        )
        self.assertEqual(
            codex_benchmark_adapter.parse_codex_jsonl_usage(zero_tools_stdout),
            {"input_tokens": 300, "output_tokens": 25, "tool_calls": 0},
        )

        invalid_usage_stdout = json.dumps(
            {
                "type": "turn.completed",
                "usage": {"input_tokens": -5, "output_tokens": True},
            }
        )
        self.assertEqual(
            codex_benchmark_adapter.parse_codex_jsonl_usage(invalid_usage_stdout),
            {"tool_calls": 0},
        )
        self.assertEqual(
            codex_benchmark_adapter.parse_codex_jsonl_usage("plain text only\n"),
            {},
        )

    def test_merge_usage_combines_attempts_without_fabricating_cost(self) -> None:
        merged = codex_benchmark_adapter.merge_usage(
            {"input_tokens": 1000, "output_tokens": 100, "tool_calls": 2},
            {"input_tokens": 400, "output_tokens": 50, "tool_calls": 1},
        )
        self.assertEqual(
            merged,
            {"input_tokens": 1400, "output_tokens": 150, "tool_calls": 3},
        )
        self.assertNotIn("cost_usd", merged)

        with_cost = codex_benchmark_adapter.merge_usage(
            {"input_tokens": 100, "cost_usd": 0.01234567},
            {"input_tokens": 50, "cost_usd": 0.00111111},
        )
        self.assertEqual(
            with_cost,
            {"input_tokens": 150, "cost_usd": 0.01345678},
        )

    def test_main_uses_json_flag_and_merges_usage_across_retry(self) -> None:
        fixture = ROOT / "benchmarks" / "fixtures" / "desktop-sqlite-catalog"
        first_line = (
            (fixture / "catalog.py").read_text(encoding="utf-8").splitlines()[0]
        )
        bad_obs = {
            "observed_findings": [
                {
                    "rule_id": "PROJECT.DATA.001",
                    "severity": "low",
                    "evidence": [
                        {
                            "path": "catalog.py",
                            "line_start": 1,
                            "line_end": 1,
                            "excerpt": "NONEXISTENT_LINE",
                        }
                    ],
                }
            ],
            "observed_recommendations": [],
            "observed_decision": {
                "selected_option": "not-applicable",
                "compared_tradeoffs": [],
                "knowledge_ids": [],
                "rejected_options": [],
                "migration_slices": [],
            },
        }
        good_obs = {
            "observed_findings": [
                {
                    "rule_id": "PROJECT.DATA.001",
                    "severity": "low",
                    "evidence": [
                        {
                            "path": "catalog.py",
                            "line_start": 1,
                            "line_end": 1,
                            "excerpt": first_line,
                        }
                    ],
                }
            ],
            "observed_recommendations": [],
            "observed_decision": {
                "selected_option": "not-applicable",
                "compared_tradeoffs": [],
                "knowledge_ids": [],
                "rejected_options": [],
                "migration_slices": [],
            },
        }
        calls: list[list[str]] = []

        def fake_run(
            command: list[str],
            **_kwargs: object,
        ) -> subprocess.CompletedProcess[str]:
            calls.append(command)
            out_idx = command.index("--output-last-message") + 1
            out_path = Path(command[out_idx])
            if len(calls) == 1:
                out_path.write_text(json.dumps(bad_obs), encoding="utf-8")
                stdout = "\n".join(
                    [
                        json.dumps(
                            {
                                "type": "item.completed",
                                "item": {"type": "tool_call"},
                            }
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
                                "usage": {"input_tokens": 1000, "output_tokens": 120},
                            }
                        ),
                    ]
                )
            else:
                out_path.write_text(json.dumps(good_obs), encoding="utf-8")
                stdout = "\n".join(
                    [
                        json.dumps(
                            {
                                "type": "item.completed",
                                "item": {"type": "tool_call"},
                            }
                        ),
                        json.dumps(
                            {
                                "type": "turn.completed",
                                "usage": {"input_tokens": 500, "output_tokens": 80},
                            }
                        ),
                    ]
                )
            return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

        argv = [
            str(SCRIPT_PATH),
            "--root",
            str(ROOT),
            "--model",
            "gpt-6.3-astra",
            "--skill",
            "project-architecture-audit",
            "--fixture",
            str(fixture),
            "--prompt",
            "Audit only proved risks.",
            "--condition",
            "base",
            "--context-manifest",
            "benchmarks/ablation/context-manifest.yaml",
        ]
        buf = io.StringIO()
        with (
            patch.object(sys, "argv", argv),
            patch.object(
                codex_benchmark_adapter.shutil, "which", return_value="/bin/codex"
            ),
            patch.object(
                codex_benchmark_adapter.subprocess, "run", side_effect=fake_run
            ),
            redirect_stdout(buf),
        ):
            rc = codex_benchmark_adapter.main()

        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 2)
        self.assertIn("--json", calls[0])
        self.assertIn("--output-schema", calls[0])
        self.assertIn("--output-last-message", calls[0])
        emitted = json.loads(buf.getvalue())
        self.assertEqual(
            emitted["usage"],
            {"input_tokens": 1500, "output_tokens": 200, "tool_calls": 2},
        )
        self.assertNotIn("cost_usd", emitted["usage"])


if __name__ == "__main__":
    unittest.main()
