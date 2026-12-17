from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "resources" / "scripts"))

import architecture_tool  # noqa: E402
import inspect_repository  # noqa: E402
import knowledge_model  # noqa: E402
import select_knowledge  # noqa: E402


class P0TrustKernelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name).resolve()
        subprocess.run(["git", "-C", str(self.root), "init", "-q"], check=True)
        subprocess.run(
            ["git", "-C", str(self.root), "config", "core.autocrlf", "false"],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(self.root), "config", "user.name", "Test User"],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(self.root), "config", "user.email", "test@example.com"],
            check=True,
        )
        (self.root / "README.md").write_text(
            "# Test repo\n", encoding="utf-8", newline="\n"
        )
        subprocess.run(["git", "-C", str(self.root), "add", "README.md"], check=True)
        subprocess.run(
            ["git", "-C", str(self.root), "commit", "-qm", "Initial commit"],
            check=True,
        )

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def init_project(self, name: str = "demo") -> Path:
        args = architecture_tool.build_parser().parse_args(
            [
                "init-project",
                "--repo",
                str(self.root),
                "--name",
                name,
                "--type",
                "backend-api",
                "--quality",
                "reliability",
                "--review",
                "project-architecture",
            ]
        )
        return architecture_tool.init_project(args)

    def write_yaml(self, path: Path, payload: object) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )

    def write_facts(self) -> Path:
        facts_path = self.root / "facts.yaml"
        self.write_yaml(facts_path, inspect_repository.inspect_repository(self.root))
        return facts_path

    def test_dogfood_policy_covers_facade_and_split_runtime(self) -> None:
        policy = architecture_tool.validate_file(
            ROOT / ".architecture/gate-policy.yaml", "gate-policy.schema.json"
        )
        paths = {
            "resources/scripts/architecture_tool.py",
            "resources/scripts/hengmu_runtime/gate.py",
            "resources/scripts/hengmu_runtime/reviews.py",
            "resources/scripts/hengmu_runtime/future/submodule.py",
        }
        for field in ("critical_paths", "security_paths", "public_contract_paths"):
            with self.subTest(field=field):
                patterns = policy["change_requirements"][field]
                self.assertEqual(
                    architecture_tool.matching_paths(paths, patterns), sorted(paths)
                )

    def test_provider_content_rejects_null_json_empty_sarif_and_malformed_junit(
        self,
    ) -> None:
        for payload in (b"null", b"true", b"123", b'"ok"'):
            status, error = architecture_tool.validate_provider_content("json", payload)
            self.assertEqual(status, "invalid")
            self.assertIsNotNone(error)

        for payload in (b"{}", b"[1, 2]"):
            status, error = architecture_tool.validate_provider_content("json", payload)
            self.assertEqual(status, "valid")
            self.assertIsNone(error)

        for sarif_payload in (
            b'{"version": "2.1.0", "runs": []}',
            b'{"version": "2.1.0", "runs": [{}]}',
            b'{"version": "2.1.0", "runs": [{"tool": {"driver": {"name": ""}}}]}',
        ):
            status, error = architecture_tool.validate_provider_content(
                "sarif", sarif_payload
            )
            self.assertEqual(status, "invalid")
            self.assertIsNotNone(error)

        valid_sarif = json.dumps(
            {
                "version": "2.1.0",
                "runs": [{"tool": {"driver": {"name": "semgrep"}}, "results": []}],
            }
        ).encode("utf-8")
        self.assertEqual(
            architecture_tool.validate_provider_content("sarif", valid_sarif),
            ("valid", None),
        )
        failed_sarif = json.dumps(
            {
                "version": "2.1.0",
                "runs": [
                    {
                        "tool": {"driver": {"name": "semgrep"}},
                        "invocations": [{"executionSuccessful": False}],
                        "results": [],
                    }
                ],
            }
        ).encode("utf-8")
        self.assertEqual(
            architecture_tool.validate_provider_content("sarif", failed_sarif),
            ("valid", None),
        )
        ok, reason = architecture_tool.evaluate_provider_semantics(
            "sarif", failed_sarif
        )
        self.assertFalse(ok)
        self.assertIsNotNone(reason)

        for bad_junit in (
            b"<testsuites/>",
            '<!DOCTYPE testsuite><testsuite tests="1"/>'.encode("utf-16"),
            b'<?xml version="1.0" encoding="unknown-encoding"?><testsuite/>',
            b'<testsuite tests="1"><wrapper><testsuite failures="1"/>'
            b"</wrapper></testsuite>",
            b'<testsuite name="t" tests="-1"/>',
            b'<testsuite name="t" failures="abc"/>',
        ):
            status, error = architecture_tool.validate_provider_content(
                "junit", bad_junit
            )
            self.assertEqual(status, "invalid")
            self.assertIsNotNone(error)

    def test_structured_results_do_not_hide_failures(self) -> None:
        for report in (
            b'<testsuites failures="1"><testsuite tests="1"/></testsuites>',
            b'<testsuite tests="1"><testsuite errors="1"/></testsuite>',
            b"<testsuite/>",
            b'<testsuites tests="0"><testsuite tests="1"/></testsuites>',
            b'<testsuite tests="1" skipped="1"/>',
            b'<testsuite tests="1" skipped="2"/>',
            b'<testsuites><testsuite tests="2" skipped="2"/></testsuites>',
            b'<testsuite tests="1"><testcase><skipped/></testcase></testsuite>',
        ):
            self.assertFalse(
                architecture_tool.evaluate_provider_semantics("junit", report)[0]
            )
        self.assertEqual(
            architecture_tool.validate_provider_content(
                "junit", b'<testsuites failures="bad"><testsuite/></testsuites>'
            )[0],
            "invalid",
        )
        self.assertTrue(
            architecture_tool.evaluate_provider_semantics(
                "junit",
                b'<testsuite tests="2" skipped="1"><testcase><skipped/></testcase>'
                b"<testcase/></testsuite>",
            )[0]
        )
        for field, value in (
            ("invocations", {}),
            ("invocations", [None]),
            ("invocations", [{"executionSuccessful": "false"}]),
            ("invocations", [{}]),
            ("results", [None]),
        ):
            run = {"tool": {"driver": {"name": "scanner"}}, field: value}
            report = json.dumps({"version": "2.1.0", "runs": [run]}).encode()
            self.assertEqual(
                architecture_tool.validate_provider_content("sarif", report)[0],
                "invalid",
            )

    def test_junit_rollups_cannot_turn_all_skipped_suites_into_a_pass(self) -> None:
        for children in (
            '<testsuite name="A" tests="1" skipped="1"/>',
            '<testsuite tests="1"><testsuite tests="1" skipped="1"/></testsuite>',
            '<testsuite tests="1" skipped="1"><testcase/></testsuite>',
            '<testsuite tests="1"><testcase><skipped/></testcase></testsuite>',
            '<testsuite tests="0"/><testsuite/>',
        ):
            with self.subTest(children=children):
                xml = f'<testsuites tests="1">{children}</testsuites>'.encode()
                self.assertEqual(
                    architecture_tool.validate_provider_content("junit", xml),
                    ("valid", None),
                )
                self.assertFalse(
                    architecture_tool.evaluate_provider_semantics("junit", xml)[0]
                )
        mixed = (
            b'<testsuites xmlns="urn:junit" tests="2">'
            b'<testsuite tests="1"><testcase><skipped/></testcase></testsuite>'
            b'<testsuite tests="1"/></testsuites>'
        )
        self.assertTrue(
            architecture_tool.evaluate_provider_semantics("junit", mixed)[0]
        )

    def test_exit_zero_failing_junit_cannot_pass_provider_run(self) -> None:
        self.init_project("provider-semantics")
        config_path = self.root / ".architecture" / "evidence-providers.yaml"
        config = architecture_tool.load_yaml(config_path)
        provider = next(
            item for item in config["providers"] if item["id"] == "test-results"
        )
        provider.update(
            {
                "enabled": True,
                "command": [
                    sys.executable,
                    "-c",
                    (
                        'print(\'<testsuite name="t" tests="2" failures="1">'
                        '<testcase name="bad"><failure message="boom"/></testcase>'
                        "</testsuite>')"
                    ),
                ],
                "allow_without_detection": True,
                "output_source": "stdout",
                "dependency_inputs": [".architecture/evidence-providers.yaml"],
                "cache_mode": "isolated",
            }
        )
        provider.pop("result_path", None)
        self.write_yaml(config_path, config)
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(
            ["git", "-C", str(self.root), "commit", "-qm", "Add failing junit test"],
            check=True,
        )

        artifact_path, artifact = architecture_tool.run_evidence_provider(
            self.root, "test-results"
        )
        self.assertEqual(artifact["result"]["exit_code"], 0)
        self.assertEqual(artifact["result"]["content_validation"], "valid")
        self.assertEqual(artifact["result"]["status"], "failed")
        architecture_tool.validate_evidence_run(artifact_path, self.root)
        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError,
            "provider result is failed",
        ):
            architecture_tool.validate_evidence_run(
                artifact_path,
                self.root,
                require_passed=True,
            )

        zero_tests_ok, _ = architecture_tool.evaluate_provider_semantics(
            "junit", b'<testsuite name="empty" tests="0"/>'
        )
        self.assertFalse(zero_tests_ok)

    def test_chinese_query_recall_negation_and_generic_token_filtering(self) -> None:
        facts_path = self.write_facts()

        zh_result = select_knowledge.select_knowledge(
            facts_path,
            profile_path=None,
            task="审查移动端离线同步架构",
            skill="project-architecture-audit",
            maximum_entries=24,
        )
        zh_ids = {item["id"] for item in zh_result["selection"]}
        self.assertIn("domain.mobile", zh_ids)
        self.assertIn("decision.local-first-vs-server-first", zh_ids)

        zh_neg = select_knowledge.select_knowledge(
            facts_path,
            profile_path=None,
            task="审查后端接口设计\uff0c不要微服务和缓存",
            skill="project-architecture-audit",
            maximum_entries=24,
        )
        zh_neg_ids = {item["id"] for item in zh_neg["selection"]}
        self.assertNotIn("style.microservices", zh_neg_ids)

        deps_result = select_knowledge.select_knowledge(
            facts_path,
            profile_path=None,
            task="Update GitHub Actions pins and PyYAML dependency versions",
            skill="project-architecture-audit",
            maximum_entries=24,
        )
        deps_ids = {item["id"] for item in deps_result["selection"]}
        self.assertNotIn("anti-pattern.websocket-for-low-frequency-updates", deps_ids)
        self.assertNotIn("technology.dependency-cruiser", deps_ids)

    def test_selected_only_freshness_prevents_unrelated_global_dos(self) -> None:
        facts_path = self.write_facts()

        # 2027-01-14 is 46 days after 2026-11-29: 45-day MCP/OTel entries are stale,
        # while 365-day foundations remain fresh.
        original_validate = knowledge_model.validate_knowledge_tree

        def validate_on_2027_01_14(
            knowledge_root: Path,
            *,
            schema_root: Path,
            today: date | None = None,
            allow_stale: bool = False,
        ) -> tuple[dict[str, object], dict[str, knowledge_model.KnowledgeEntry]]:
            return original_validate(
                knowledge_root,
                schema_root=schema_root,
                today=date(2027, 1, 14),
                allow_stale=allow_stale,
            )

        knowledge_model._KNOWLEDGE_TREE_CACHE.clear()
        with patch.object(
            select_knowledge,
            "validate_knowledge_tree",
            side_effect=validate_on_2027_01_14,
        ):
            unrelated = select_knowledge.select_knowledge(
                facts_path,
                profile_path=None,
                task="Review packaging contracts",
                skill="project-architecture-audit",
                maximum_entries=24,
            )
            self.assertGreater(len(unrelated["selection"]), 0)

            with self.assertRaisesRegex(
                select_knowledge.SelectionError,
                "technology.model-context-protocol",
            ):
                select_knowledge.select_knowledge(
                    facts_path,
                    profile_path=None,
                    task="Review the mcp protocol boundary",
                    skill="project-architecture-audit",
                    maximum_entries=24,
                )

            explicit = select_knowledge.select_knowledge(
                facts_path,
                profile_path=None,
                task="Review the mcp protocol boundary",
                skill="project-architecture-audit",
                maximum_entries=24,
                allow_stale=True,
            )
            self.assertIn(
                "technology.model-context-protocol",
                {item["id"] for item in explicit["selection"]},
            )

    def test_anchor_detects_knowledge_edits_additions_and_deletions(self) -> None:
        tree = self.root / "resources" / "knowledge"
        tree.mkdir(parents=True)
        entry = tree / "entry.md"
        entry.write_text("original\n", encoding="utf-8", newline="\n")
        removed = tree / "old.md"
        removed.write_text("original\n", encoding="utf-8", newline="\n")
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(
            ["git", "-C", str(self.root), "commit", "-qm", "Anchor"], check=True
        )
        commit = architecture_tool.current_git_commit(self.root)
        self.assertEqual(select_knowledge.knowledge_anchor_drift(self.root, commit), [])
        entry.write_text("changed\n", encoding="utf-8", newline="\n")
        removed.unlink()
        (tree / "new.md").write_text("new\n", encoding="utf-8", newline="\n")
        self.assertEqual(
            architecture_tool.verify_selector_source_inputs(
                self.root, {"commit": commit}
            ),
            [
                "resources/knowledge/entry.md",
                "resources/knowledge/new.md",
                "resources/knowledge/old.md",
            ],
        )

    def test_history_anchors_detects_selector_input_drift(self) -> None:
        self.init_project("anchor-drift")
        manifest_path = self.root / ".codex-plugin" / "plugin.json"
        manifest_path.parent.mkdir(parents=True)
        manifest_path.write_text(
            json.dumps({"name": "anchor-drift", "version": "1.0.0"}),
            encoding="utf-8",
            newline="\n",
        )
        lock_path = self.root / "requirements-runtime.lock"
        lock_path.write_text("PyYAML==6.0.3\n", encoding="utf-8", newline="\n")
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(
            ["git", "-C", str(self.root), "commit", "-qm", "Anchor commit"],
            check=True,
        )
        anchor = architecture_tool.current_git_commit(self.root)
        selector_source = {
            "schema_version": "1.0",
            "repository": "https://github.com/example/anchor-drift",
            "commit": anchor,
            "plugin_version": "1.0.0",
        }
        drifted_before = architecture_tool.verify_selector_source_inputs(
            self.root, selector_source
        )
        self.assertEqual(drifted_before, [])

        lock_path.write_text("PyYAML==6.0.4\n", encoding="utf-8", newline="\n")
        drifted_after = architecture_tool.verify_selector_source_inputs(
            self.root, selector_source
        )
        self.assertEqual(drifted_after, ["requirements-runtime.lock"])

        # Deleting an anchored file that existed at the anchor commit must drift.
        lock_path.unlink()
        drifted_deleted = architecture_tool.verify_selector_source_inputs(
            self.root, selector_source
        )
        self.assertEqual(drifted_deleted, ["requirements-runtime.lock"])

    def test_yaml_cache_is_mutation_safe_and_supports_loader_fallback(self) -> None:
        from hengmu_runtime import foundation

        sample = self.root / "sample.yaml"
        sample.write_text("key: [1, 2]\n", encoding="utf-8")
        for loader in (foundation.SAFE_YAML_LOADER, yaml.SafeLoader):
            with patch.object(foundation, "SAFE_YAML_LOADER", loader):
                first = foundation.load_yaml(sample)
                first["key"].append(3)
                second = foundation.load_yaml(sample)
                self.assertEqual(second, {"key": [1, 2]})

        # Mutating the file invalidates by content SHA-256 even within the same mtime.
        sample.write_text("key: [9]\n", encoding="utf-8")
        self.assertEqual(foundation.load_yaml(sample), {"key": [9]})

        # Validation cache honors bounded size and facade patches.
        config_root = self.init_project("cache-bounds")
        baseline = config_root / "baseline.yaml"
        with patch.object(foundation, "_YAML_CACHE_MAX", 1):
            foundation.validate_file(baseline, "baseline.schema.json")
            foundation.validate_file(
                config_root / "gate-policy.yaml",
                "gate-policy.schema.json",
            )
        with (
            patch.object(
                architecture_tool,
                "load_yaml",
                return_value={"patched": True},
            ),
            patch.object(architecture_tool, "validate_data") as validate_data_mock,
        ):
            self.assertEqual(
                foundation.validate_file(baseline, "baseline.schema.json"),
                {"patched": True},
            )
            validate_data_mock.assert_called_once()

    def test_git_blobs_bytes_matches_single_reads_and_rejects_missing(self) -> None:
        from hengmu_runtime import foundation

        sub = self.root / "pkg"
        sub.mkdir()
        (sub / "a.txt").write_text("alpha\n", encoding="utf-8")
        (sub / "b.txt").write_text("beta\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(
            ["git", "-C", str(self.root), "commit", "-qm", "Add blobs"],
            check=True,
        )
        commit = architecture_tool.current_git_commit(self.root)
        self.assertEqual(foundation.git_blobs_bytes(self.root, commit, []), {})
        batch = foundation.git_blobs_bytes(
            self.root,
            commit,
            ["pkg/a.txt", "pkg/b.txt", "pkg/a.txt"],
        )
        self.assertEqual(
            batch,
            {
                "pkg/a.txt": foundation.git_blob_bytes(self.root, commit, "pkg/a.txt"),
                "pkg/b.txt": foundation.git_blob_bytes(self.root, commit, "pkg/b.txt"),
            },
        )
        for bad_path in (
            "missing.txt",
            "pkg",
            "x blob 5",
            "x blob notint",
            f"pkg/a.txt\n{commit}:pkg/b.txt",
        ):
            with self.assertRaises(architecture_tool.ArchitectureError):
                foundation.git_blobs_bytes(self.root, commit, [bad_path, "pkg/a.txt"])
        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError,
            "invalid characters",
        ):
            foundation.git_blobs_bytes(self.root, f"{commit}\n", ["pkg/a.txt"])
        fake_oid = "a" * 40
        for fake_result, expected in (
            (
                subprocess.CompletedProcess([], 1, b"", b"fatal: bad"),
                "batch read failed",
            ),
            (
                subprocess.CompletedProcess([], 0, b"", b""),
                "truncated output",
            ),
            (
                subprocess.CompletedProcess(
                    [],
                    0,
                    f"{fake_oid} blob 10\nshort".encode(),
                    b"",
                ),
                "truncated blob",
            ),
        ):
            with (
                patch.object(foundation.subprocess, "run", return_value=fake_result),
                self.assertRaisesRegex(architecture_tool.ArchitectureError, expected),
            ):
                foundation.git_blobs_bytes(self.root, commit, ["pkg/a.txt"])

    def test_require_current_runtime_short_circuits_archived_verification(self) -> None:
        from hengmu_runtime import selector_provenance

        config_root = self.init_project("short-circuit")
        facts_path = config_root / "repository-facts.yaml"
        profile_path = config_root / "profile.yaml"
        selection_path = config_root / "selection.yaml"
        facts = inspect_repository.inspect_repository(self.root)
        facts_path.write_text(
            yaml.safe_dump(facts, sort_keys=False),
            encoding="utf-8",
        )
        selection = select_knowledge.select_knowledge(
            facts_path=facts_path,
            profile_path=profile_path,
            task="Verify short-circuiting of archived runtime verification.",
            skill="project-architecture-audit",
            maximum_entries=10,
        )
        selection["selector"]["source"]["commit"] = "0" * 40
        selection["result_sha256"] = select_knowledge.selection_result_sha256(selection)
        selection_path.write_text(
            yaml.safe_dump(selection, sort_keys=False),
            encoding="utf-8",
        )
        with (
            patch.object(
                selector_provenance,
                "verify_archived_selector_runtime",
                side_effect=AssertionError("must not verify archived runtime"),
            ),
            self.assertRaisesRegex(
                architecture_tool.ArchitectureError,
                "uses an archived Selector Runtime lock",
            ),
        ):
            selector_provenance.validate_knowledge_selection_artifact(
                selection_path,
                facts_path=facts_path,
                profile_path=profile_path,
                require_current_runtime=True,
            )

    def test_completed_required_reviews_checks_newest_valid_first(self) -> None:
        from hengmu_runtime import gate

        config_root = self.init_project("newest-first")
        profile = architecture_tool.load_yaml(config_root / "profile.yaml")
        head = architecture_tool.current_git_commit(self.root)
        reviews_dir = config_root / "reviews"
        older = reviews_dir / "2026-12-01-project-verified.yaml"
        newer = reviews_dir / "2026-12-16-project-verified.yaml"
        for review_path, review_id, performed_at in (
            (older, "rev-old", "2026-12-01T00:00:00+00:00"),
            (newer, "rev-new", "2026-12-16T00:00:00+00:00"),
        ):
            payload = {
                "schema_version": "1.2",
                "review": {
                    "id": review_id,
                    "kind": "project",
                    "workflow": "project-architecture",
                    "verification_state": "verified",
                    "commit": head,
                    "performed_at": performed_at,
                    "rule_packs": [
                        {"id": pack_id} for pack_id in profile["project"]["rule_packs"]
                    ],
                    "scope_manifest": ["."],
                },
                "findings": [],
            }
            review_path.write_text(
                yaml.safe_dump(payload, sort_keys=False),
                encoding="utf-8",
            )
        # Non-matching metadata variants should be filtered out before validation.
        for name, overrides in (
            ("2026-12-17-bad-kind.yaml", {"kind": "mobile"}),
            ("2026-12-17-bad-packs.yaml", {"rule_packs": "invalid"}),
            ("2026-12-17-wrong-packs.yaml", {"rule_packs": [{"id": "other"}]}),
            ("2026-12-17-bad-commit.yaml", {"commit": 123}),
            ("2026-12-17-bad-date.yaml", {"performed_at": "not-a-date"}),
            ("2026-12-17-naive-date.yaml", {"performed_at": "2026-12-17T00:00:00"}),
            ("2026-12-17-date-only.yaml", {"performed_at": "2026-12-17"}),
        ):
            bad_payload = {
                "schema_version": "1.2",
                "review": {
                    "id": f"rev-{name}",
                    "kind": "project",
                    "workflow": "project-architecture",
                    "verification_state": "verified",
                    "commit": head,
                    "performed_at": "2026-12-17T00:00:00+00:00",
                    "rule_packs": [
                        {"id": pack_id} for pack_id in profile["project"]["rule_packs"]
                    ],
                    **overrides,
                },
                "findings": [],
            }
            (reviews_dir / name).write_text(
                yaml.safe_dump(bad_payload, sort_keys=False),
                encoding="utf-8",
            )

        validated_paths: list[Path] = []

        def fake_validate_review(path: Path, **_kwargs: object) -> dict[str, object]:
            validated_paths.append(path)
            return architecture_tool.load_yaml(path)

        with patch.object(
            architecture_tool,
            "validate_review",
            side_effect=fake_validate_review,
        ):
            completed = gate.completed_required_reviews(
                self.root,
                config_root,
                profile,
                head=head,
                freshness_strategy="diff-aware",
                evaluation_date=date(2026, 12, 16),
                max_review_age_days=90,
            )
        self.assertEqual(completed["project-architecture"], str(newer))
        self.assertEqual(validated_paths, [newer])

    def test_validate_project_single_pass_decision_validation(self) -> None:
        config_root = self.init_project("decision-pass")
        reviews_dir = config_root / "reviews"
        brief_path = config_root / "brief.yaml"
        brief_path.write_text("schema_version: '1.0'\n", encoding="utf-8")
        greenfield = reviews_dir / "2026-12-16-greenfield-decision.yaml"
        greenfield.write_text(
            yaml.safe_dump(
                {
                    "schema_version": "1.2",
                    "decision": {
                        "id": "ADR-GF-1",
                        "decision_kind": "greenfield",
                        "source_context": ".architecture/brief.yaml",
                    },
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        calls: list[tuple[Path, Path | None]] = []

        def fake_validate_decision(
            path: Path,
            *,
            design_brief_path: Path | None = None,
            **_kwargs: object,
        ) -> dict[str, object]:
            calls.append((path, design_brief_path))
            return architecture_tool.load_yaml(path)

        with patch.object(
            architecture_tool,
            "validate_decision",
            side_effect=fake_validate_decision,
        ):
            architecture_tool.validate_project(self.root)
        self.assertEqual(calls, [(greenfield.resolve(), brief_path.resolve())])

        # Duplicate decision ID fails closed.
        dup = reviews_dir / "2026-12-16-greenfield-decision-dup.yaml"
        dup.write_text(greenfield.read_text(encoding="utf-8"), encoding="utf-8")
        with (
            patch.object(
                architecture_tool,
                "validate_decision",
                side_effect=fake_validate_decision,
            ),
            self.assertRaisesRegex(
                architecture_tool.ArchitectureError,
                "Duplicate decision ID ADR-GF-1",
            ),
        ):
            architecture_tool.validate_project(self.root)
        dup.unlink()

        # Remediation decision referencing a missing source review fails closed.
        greenfield.unlink()
        orphan = reviews_dir / "2026-12-16-orphan-decision.yaml"
        orphan.write_text(
            yaml.safe_dump(
                {
                    "schema_version": "1.2",
                    "decision": {
                        "id": "ADR-ORPHAN-1",
                        "source_review": "missing-review",
                    },
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        with (
            patch.object(
                architecture_tool,
                "validate_decision",
                side_effect=fake_validate_decision,
            ),
            self.assertRaisesRegex(
                architecture_tool.ArchitectureError,
                "references a missing source review missing-review",
            ),
        ):
            architecture_tool.validate_project(self.root)


if __name__ == "__main__":
    unittest.main()
