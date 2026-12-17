from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = ROOT / "scripts" / "claude_benchmark_adapter.py"
SPEC = importlib.util.spec_from_file_location("claude_benchmark_adapter", SCRIPT_PATH)
assert SPEC and SPEC.loader
claude_benchmark_adapter = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(claude_benchmark_adapter)


class ClaudeBenchmarkAdapterTests(unittest.TestCase):
    def test_parse_claude_stream_json_extracts_structured_output_and_usage(
        self,
    ) -> None:
        observation = {
            "observed_findings": [],
            "observed_recommendations": [],
            "observed_decision": {
                "selected_option": "not-applicable",
                "compared_tradeoffs": [],
                "knowledge_ids": [],
                "rejected_options": [],
                "migration_slices": [],
            },
        }
        stdout = "\n".join(
            [
                "non-json debug line",
                "",
                json.dumps({"type": "system", "subtype": "init"}),
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {
                            "content": [
                                {
                                    "type": "tool_use",
                                    "id": "toolu_1",
                                    "name": "Glob",
                                    "input": {"pattern": "*"},
                                },
                                {
                                    "type": "tool_use",
                                    "id": "toolu_2",
                                    "name": "Read",
                                    "input": {"file_path": "catalog.py"},
                                },
                            ]
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {
                            "content": [
                                # Duplicate tool ID must not double-count.
                                {
                                    "type": "tool_use",
                                    "id": "toolu_2",
                                    "name": "Read",
                                    "input": {"file_path": "catalog.py"},
                                },
                                # StructuredOutput wrapper must be excluded.
                                {
                                    "type": "tool_use",
                                    "id": "toolu_3",
                                    "name": "StructuredOutput",
                                    "input": observation,
                                },
                            ]
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "result",
                        "subtype": "success",
                        "is_error": False,
                        "result": "",
                        "structured_output": observation,
                        "total_cost_usd": 0.049021004,
                        "usage": {
                            "input_tokens": 100,
                            "cache_creation_input_tokens": 2000,
                            "cache_read_input_tokens": 28007,
                            "output_tokens": 487,
                        },
                    }
                ),
            ]
        )
        parsed, usage = claude_benchmark_adapter.parse_claude_stream_json(stdout)
        self.assertEqual(parsed, observation)
        self.assertEqual(
            usage,
            {
                "input_tokens": 30107,
                "output_tokens": 487,
                "cost_usd": 0.049021,
                "tool_calls": 2,
            },
        )

    def test_parse_claude_stream_json_falls_back_to_json_result_string(self) -> None:
        observation = {"observed_findings": [], "observed_recommendations": []}
        stdout = json.dumps(
            {
                "type": "result",
                "is_error": False,
                "result": json.dumps(observation),
                "usage": {"input_tokens": 500, "output_tokens": 40},
            }
        )
        parsed, usage = claude_benchmark_adapter.parse_claude_stream_json(stdout)
        self.assertEqual(parsed, observation)
        self.assertEqual(
            usage,
            {"input_tokens": 500, "output_tokens": 40, "tool_calls": 0},
        )
        self.assertNotIn("cost_usd", usage)

    def test_parse_claude_stream_json_raises_on_errors_and_missing_object(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "did not contain a result event"):
            claude_benchmark_adapter.parse_claude_stream_json("not json\n")

        error_stdout = json.dumps(
            {
                "type": "result",
                "is_error": True,
                "result": "API limit exceeded",
            }
        )
        with self.assertRaisesRegex(RuntimeError, "API limit exceeded"):
            claude_benchmark_adapter.parse_claude_stream_json(error_stdout)

        non_object_stdout = json.dumps(
            {
                "type": "result",
                "is_error": False,
                "result": "plain prose answer",
            }
        )
        with self.assertRaisesRegex(RuntimeError, "structured JSON object"):
            claude_benchmark_adapter.parse_claude_stream_json(non_object_stdout)

        array_stdout = json.dumps(
            {
                "type": "result",
                "is_error": False,
                "result": "[1, 2, 3]",
            }
        )
        with self.assertRaisesRegex(RuntimeError, "structured JSON object"):
            claude_benchmark_adapter.parse_claude_stream_json(array_stdout)

    def test_build_add_dirs_enforces_base_anti_leak_isolation(self) -> None:
        fixture = ROOT / "benchmarks" / "fixtures" / "desktop-sqlite-catalog"
        skill_path = ROOT / "skills" / "project-architecture-audit" / "SKILL.md"
        manifest = claude_benchmark_adapter.load_context_manifest(
            ROOT,
            ROOT / "benchmarks" / "ablation" / "slim-arm-context-manifest.yaml",
        )

        base_dirs = claude_benchmark_adapter.build_add_dirs(
            fixture=fixture,
            condition="base",
            skill_path=skill_path,
            reference_paths=[ROOT / "resources" / "references" / "review-contract.md"],
            knowledge_paths=[
                ROOT / "resources" / "knowledge" / "foundations" / "data-ownership.md"
            ],
        )
        self.assertEqual(base_dirs, [fixture.resolve()])
        self.assertNotIn(ROOT.resolve(), base_dirs)
        self.assertNotIn((ROOT / "skills").resolve(), base_dirs)
        self.assertNotIn((ROOT / "resources").resolve(), base_dirs)

        full_treatment = claude_benchmark_adapter.treatment_for(
            manifest,
            condition="full",
            skill="project-architecture-audit",
        )
        full_dirs = claude_benchmark_adapter.build_add_dirs(
            fixture=fixture,
            condition="full",
            skill_path=skill_path,
            reference_paths=claude_benchmark_adapter.resolve_treatment_paths(
                ROOT, full_treatment, "references"
            ),
            knowledge_paths=claude_benchmark_adapter.resolve_treatment_paths(
                ROOT, full_treatment, "knowledge"
            ),
        )
        self.assertEqual(full_dirs[0], fixture.resolve())
        self.assertIn(skill_path.parent.resolve(), full_dirs)
        self.assertIn((ROOT / "resources" / "references").resolve(), full_dirs)
        self.assertIn(
            (ROOT / "resources" / "knowledge" / "foundations").resolve(),
            full_dirs,
        )
        self.assertNotIn(ROOT.resolve(), full_dirs)
        self.assertNotIn((ROOT / "skills").resolve(), full_dirs)
        self.assertNotIn((ROOT / "resources").resolve(), full_dirs)

        slim_treatment = claude_benchmark_adapter.treatment_for(
            manifest,
            condition="compressed",
            skill="project-architecture-audit",
        )
        slim_dirs = claude_benchmark_adapter.build_add_dirs(
            fixture=fixture,
            condition="compressed",
            skill_path=skill_path,
            compact_skill_paths=claude_benchmark_adapter.resolve_treatment_paths(
                ROOT, slim_treatment, "skill_body"
            ),
            reference_paths=claude_benchmark_adapter.resolve_treatment_paths(
                ROOT, slim_treatment, "references"
            ),
            knowledge_paths=claude_benchmark_adapter.resolve_treatment_paths(
                ROOT, slim_treatment, "knowledge"
            ),
        )
        self.assertIn(
            (
                ROOT
                / "benchmarks"
                / "ablation"
                / "slim-arm"
                / "skills"
                / "project-architecture-audit"
            ).resolve(),
            slim_dirs,
        )
        self.assertNotIn(skill_path.parent.resolve(), slim_dirs)
        self.assertNotIn(ROOT.resolve(), slim_dirs)

    def test_build_claude_command_strips_meta_schema_and_sets_flags(self) -> None:
        fixture = (
            ROOT / "benchmarks" / "fixtures" / "desktop-sqlite-catalog"
        ).resolve()
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://local.architecture/schemas/test.json",
            "type": "object",
            "properties": {},
        }
        command = claude_benchmark_adapter.build_claude_command(
            claude="/opt/homebrew/bin/claude",
            model="claude-sonnet-5-5",
            schema=schema,
            add_dirs=[fixture],
            prompt="Inspect fixture",
        )
        self.assertEqual(
            command[:4],
            ["/opt/homebrew/bin/claude", "-p", "--model", "claude-sonnet-5-5"],
        )
        self.assertIn("--restricted", command)
        self.assertIn("--strict-mcp-config", command)
        self.assertIn("--no-session-persistence", command)
        schema_arg = json.loads(command[command.index("--json-schema") + 1])
        self.assertNotIn("$schema", schema_arg)
        self.assertNotIn("$id", schema_arg)
        self.assertEqual(
            command[-4:], ["--add-dir", str(fixture), "--", "Inspect fixture"]
        )

    def test_main_merges_usage_across_bounded_evidence_correction(self) -> None:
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
                            "excerpt": "NOT_IN_FILE",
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
            if len(calls) == 1:
                stdout = "\n".join(
                    [
                        json.dumps(
                            {
                                "type": "assistant",
                                "message": {
                                    "content": [
                                        {
                                            "type": "tool_use",
                                            "id": "toolu_a1",
                                            "name": "Read",
                                        },
                                        {
                                            "type": "tool_use",
                                            "id": "toolu_so1",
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
                                "structured_output": bad_obs,
                                "total_cost_usd": 0.02,
                                "usage": {
                                    "input_tokens": 100,
                                    "cache_creation_input_tokens": 900,
                                    "cache_read_input_tokens": 0,
                                    "output_tokens": 150,
                                },
                            }
                        ),
                    ]
                )
            else:
                stdout = "\n".join(
                    [
                        json.dumps(
                            {
                                "type": "assistant",
                                "message": {
                                    "content": [
                                        {
                                            "type": "tool_use",
                                            "id": "toolu_a2",
                                            "name": "Read",
                                        }
                                    ]
                                },
                            }
                        ),
                        json.dumps(
                            {
                                "type": "result",
                                "is_error": False,
                                "structured_output": good_obs,
                                "total_cost_usd": 0.015,
                                "usage": {
                                    "input_tokens": 50,
                                    "cache_read_input_tokens": 450,
                                    "output_tokens": 75,
                                },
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
            "claude-sonnet-5-5",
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
                claude_benchmark_adapter.shutil,
                "which",
                return_value="/bin/claude",
            ),
            patch.object(
                claude_benchmark_adapter.subprocess,
                "run",
                side_effect=fake_run,
            ),
            redirect_stdout(buf),
        ):
            rc = claude_benchmark_adapter.main()

        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 2)
        add_dir_values = [
            calls[0][idx + 1]
            for idx, token in enumerate(calls[0])
            if token == "--add-dir"
        ]
        self.assertEqual(add_dir_values, [str(fixture.resolve())])
        emitted = json.loads(buf.getvalue())
        self.assertEqual(
            emitted["usage"],
            {
                "input_tokens": 1500,
                "output_tokens": 225,
                "cost_usd": 0.035,
                "tool_calls": 2,
            },
        )


if __name__ == "__main__":
    unittest.main()
