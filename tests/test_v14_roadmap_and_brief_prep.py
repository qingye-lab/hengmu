from __future__ import annotations

import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

from jsonschema import FormatChecker

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "resources" / "scripts"))

import architecture_tool  # noqa: E402
import fingerprint_artifact  # noqa: E402
from hengmu_runtime import foundation as runtime_foundation  # noqa: E402
from hengmu_runtime import workflows as runtime_workflows  # noqa: E402


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _init_git_repo(root: Path) -> str:
    _git(root, "init", "-q")
    _git(root, "config", "core.autocrlf", "false")
    _git(root, "config", "user.name", "Test User")
    _git(root, "config", "user.email", "test@example.com")
    (root / "app.py").write_text(
        "def handle():\n    return 'ok'\n", encoding="utf-8", newline="\n"
    )
    _git(root, "add", "app.py")
    _git(root, "commit", "-qm", "Initial commit")
    return _git(root, "rev-parse", "HEAD")


def _symlink_or_skip(
    test_case: unittest.TestCase,
    link: Path,
    target: Path | str,
    *,
    target_is_directory: bool = False,
) -> None:
    try:
        link.symlink_to(target, target_is_directory=target_is_directory)
    except OSError as exc:
        if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
            test_case.skipTest("Windows environment lacks symlink creation privilege")
        raise


def _sample_finding(
    *,
    finding_id: str = "DEMO-SEC-001",
    severity: str = "high",
    calibrated_severity: str | None = None,
    commit: str = "a" * 40,
    blob_sha: str = "b" * 40,
    path: str = "src/service.py",
    line_start: int = 10,
    status: str = "open",
    verification_status: str = "confirmed",
    level: str = "V2",
    verifier_type: str = "agent",
    verifier_identity: str = "architecture-verifier",
    source_candidate_sha: str = "c" * 64,
) -> dict[str, object]:
    finding: dict[str, object] = {
        "id": finding_id,
        "kind": "risk",
        "rule_id": "PROJECT.SECURITY.001",
        "title": "Unvalidated input reaches shell boundary",
        "invariant": "All external inputs must be validated before command execution.",
        "severity": severity,
        "confidence": 0.9,
        "verification": {
            "status": verification_status,
            "rationale": "Verified directly against current source.",
            "verified_by": verifier_identity,
            "verified_at": "2026-12-16T10:05:00+00:00",
            "level": level,
            "verifier": {
                "type": verifier_type,
                "identity": verifier_identity,
                "run_id": "run-verify-1",
            },
            "source_candidate": {
                "review_id": "demo-20261216-candidates",
                "sha256": source_candidate_sha,
            },
        },
        "status": status,
        "evidence": [
            {
                "type": "source",
                "location": f"{path}:{line_start}",
                "repository": "demo",
                "commit": commit,
                "path": path,
                "line_start": line_start,
                "line_end": line_start + 1,
                "blob_sha": blob_sha,
                "observation": "Command constructed from untrusted caller parameter.",
            }
        ],
        "impact": {
            "affected_components": ["API Gateway", "Worker Runner"],
            "failure_mode": "Arbitrary command execution on host.",
            "blast_radius": "Full host execution boundary.",
        },
        "first_seen": "2026-12-16",
        "last_seen": "2026-12-16",
        "found_by": ["architecture-auditor"],
    }
    if calibrated_severity is not None:
        finding["calibrated_severity"] = calibrated_severity
    return finding


class V14TrackingAndBriefPrepTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name).resolve()

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _init_governed_repo(self) -> str:
        head = _init_git_repo(self.root)
        init_args = architecture_tool.build_parser().parse_args(
            [
                "init-project",
                "--repo",
                str(self.root),
                "--name",
                "demo",
                "--id",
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
        return head

    def _build_verified_review_pair(
        self,
        *,
        head: str,
        findings: list[dict[str, object]],
        performed_at: str = "2026-12-16T10:05:00+00:00",
    ) -> tuple[Path, Path]:
        arch = self.root / ".architecture"
        profile_path = arch / "profile.yaml"
        packs = architecture_tool.load_rule_packs(["project-core"])
        pack_record = packs["project-core"]
        rule_ids = [rule["id"] for rule in pack_record["payload"]["rules"]]
        findings_by_rule: dict[str, list[str]] = {}
        for item in findings:
            findings_by_rule.setdefault(str(item["rule_id"]), []).append(
                str(item["id"])
            )
        coverage = [
            {
                "rule_id": rule_id,
                "status": "assessed",
                "finding_ids": findings_by_rule.get(rule_id, []),
            }
            for rule_id in rule_ids
        ]

        candidate_findings = []
        for item in findings:
            cand = copy.deepcopy(item)
            cand["verification"] = {
                "status": "candidate",
                "rationale": "Candidate finding from initial audit.",
            }
            cand["fingerprint"] = architecture_tool.finding_fingerprint("demo", cand)
            candidate_findings.append(cand)

        candidate_review = {
            "schema_version": "1.1",
            "review": {
                "id": "demo-20261216-candidates",
                "kind": "project",
                "workflow": "project-architecture",
                "subject": {"id": "demo", "name": "demo", "repository": "."},
                "performed_at": "2026-12-16T10:00:00+00:00",
                "commit": head,
                "scope": ["."],
                "scope_manifest": ["."],
                "verification_state": "candidates",
                "reviewers": ["architecture-auditor"],
                "profile": ".architecture/profile.yaml",
                "repository_identity": "demo",
                "profile_sha256": architecture_tool.file_sha256(profile_path),
                "dirty_tree": False,
                "rule_packs": [
                    {
                        "id": "project-core",
                        "version": pack_record["payload"]["version"],
                        "sha256": architecture_tool.file_sha256(pack_record["path"]),
                    }
                ],
            },
            "summary": {
                "architecture": "Demo service.",
                "raw_findings": len(candidate_findings),
                "confirmed": 0,
                "rejected": 0,
                "needs_evidence": 0,
            },
            "coverage_complete": True,
            "coverage": coverage,
            "findings": candidate_findings,
            "evidence_sources": ["app.py"],
            "limitations": [],
        }
        cand_path = arch / "reviews" / "2026-12-16-project-candidates.yaml"
        architecture_tool.write_yaml(cand_path, candidate_review)
        cand_sha = architecture_tool.file_sha256(cand_path)

        verified_findings = []
        for item in findings:
            ver = copy.deepcopy(item)
            verification = ver["verification"]
            assert isinstance(verification, dict)
            verification["source_candidate"] = {
                "review_id": "demo-20261216-candidates",
                "sha256": cand_sha,
            }
            ver["fingerprint"] = architecture_tool.finding_fingerprint("demo", ver)
            verified_findings.append(ver)

        statuses = [
            str(item["verification"]["status"])  # type: ignore[index]
            for item in verified_findings
        ]
        verified_review = {
            "schema_version": "1.1",
            "review": {
                "id": "demo-20261216-verified",
                "kind": "project",
                "workflow": "project-architecture",
                "subject": {"id": "demo", "name": "demo", "repository": "."},
                "performed_at": performed_at,
                "commit": head,
                "scope": ["."],
                "scope_manifest": ["."],
                "verification_state": "verified",
                "reviewers": ["architecture-verifier"],
                "profile": ".architecture/profile.yaml",
                "repository_identity": "demo",
                "profile_sha256": architecture_tool.file_sha256(profile_path),
                "dirty_tree": False,
                "rule_packs": [
                    {
                        "id": "project-core",
                        "version": pack_record["payload"]["version"],
                        "sha256": architecture_tool.file_sha256(pack_record["path"]),
                    }
                ],
                "verification_run": {
                    "id": "run-verify-1",
                    "surface": "unit-test",
                    "started_at": "2026-12-16T10:01:00+00:00",
                    "completed_at": "2026-12-16T10:10:00+00:00",
                },
                "source_candidate": {
                    "path": ".architecture/reviews/2026-12-16-project-candidates.yaml",
                    "review_id": "demo-20261216-candidates",
                    "sha256": cand_sha,
                    "commit": head,
                },
            },
            "summary": {
                "architecture": "Verified demo service.",
                "raw_findings": len(verified_findings),
                "confirmed": statuses.count("confirmed"),
                "rejected": statuses.count("rejected"),
                "needs_evidence": statuses.count("needs-evidence"),
            },
            "coverage_complete": True,
            "coverage": coverage,
            "findings": verified_findings,
            "evidence_sources": ["app.py"],
            "limitations": [],
        }
        ver_path = arch / "reviews" / "2026-12-16-project-verified.yaml"
        architecture_tool.write_yaml(ver_path, verified_review)
        return cand_path, ver_path

    def test_legacy_finding_fingerprint_unchanged_and_historical_reviews_valid(
        self,
    ) -> None:
        reviews_dir = ROOT / ".architecture" / "reviews"
        verified_files = sorted(reviews_dir.glob("*-verified.yaml"))
        self.assertGreater(len(verified_files), 0)
        checked_findings = 0
        for review_file in verified_files:
            payload = architecture_tool.validate_review(review_file)
            subject_id = payload["review"]["subject"]["id"]
            for finding in payload["findings"]:
                if "fingerprint" not in finding:
                    continue
                checked_findings += 1
                expected = architecture_tool.finding_fingerprint(subject_id, finding)
                self.assertEqual(finding["fingerprint"], expected)
                calibrated = copy.deepcopy(finding)
                calibrated["calibrated_severity"] = (
                    "info" if finding["kind"] == "strength" else "low"
                )
                self.assertEqual(
                    architecture_tool.finding_fingerprint(subject_id, calibrated),
                    expected,
                )
        self.assertGreater(checked_findings, 0)

    def test_stable_finding_key_invariance_and_discrimination(self) -> None:
        first = _sample_finding(
            finding_id="DEMO-SEC-001",
            severity="high",
            commit="1" * 40,
            blob_sha="2" * 40,
            path="src/service.py",
            line_start=10,
        )
        second = _sample_finding(
            finding_id="DEMO-SEC-999",
            severity="medium",
            calibrated_severity="critical",
            commit="3" * 40,
            blob_sha="4" * 40,
            path="./src\\service.py",
            line_start=88,
            status="in-progress",
        )
        # Reorder affected components and alter whitespace/case
        second["title"] = "  unvalidated   INPUT reaches shell boundary "
        second["rule_id"] = " project.security.001 "
        second["impact"] = {
            "affected_components": ["  worker runner ", "api  gateway"],
            "failure_mode": "Different wording",
            "blast_radius": "Different wording",
        }
        # Also verify location-only evidence (without explicit path) strips :line
        location_only = copy.deepcopy(second)
        location_only["evidence"] = [
            {
                "type": "source",
                "location": "./src\\service.py:120-130",
                "observation": "Location-only reference.",
            },
            {
                "type": "document",
                "location": "https://example.com/advisory:123",
                "observation": "URL ignored as repository path.",
            },
        ]

        key_first = architecture_tool.stable_finding_key(first)
        key_second = architecture_tool.stable_finding_key(second)
        key_location_only = architecture_tool.stable_finding_key(location_only)

        self.assertRegex(key_first, r"^[0-9a-f]{64}$")
        self.assertEqual(key_first, key_second)
        self.assertEqual(key_first, key_location_only)

        # Direct affected_paths / component / category dictionary form
        compact = {
            "rule_id": "PROJECT.SECURITY.001",
            "category": "RISK",
            "title": "Unvalidated input reaches shell boundary",
            "affected_paths": ["src/service.py", "./"],
            "component": "API Gateway",
            "components": ["Worker Runner"],
        }
        self.assertEqual(architecture_tool.stable_finding_key(compact), key_first)

        # Changing any semantic tracking axis must change the stable key
        different_rule = copy.deepcopy(first)
        different_rule["rule_id"] = "PROJECT.CONTRACT.001"
        self.assertNotEqual(
            architecture_tool.stable_finding_key(different_rule), key_first
        )

        different_path = copy.deepcopy(first)
        different_path["evidence"] = [
            {"type": "source", "path": "src/other.py", "location": "src/other.py:1"}
        ]
        self.assertNotEqual(
            architecture_tool.stable_finding_key(different_path), key_first
        )

        different_component = copy.deepcopy(first)
        different_component["impact"] = {
            "affected_components": ["Billing"],
            "failure_mode": "x",
            "blast_radius": "y",
        }
        self.assertNotEqual(
            architecture_tool.stable_finding_key(different_component), key_first
        )

        different_title = copy.deepcopy(first)
        different_title["title"] = "Completely different title"
        self.assertNotEqual(
            architecture_tool.stable_finding_key(different_title), key_first
        )

    def test_effective_severity_schema_and_strength_guard(self) -> None:
        base = _sample_finding(severity="high")
        self.assertEqual(architecture_tool.effective_finding_severity(base), "high")
        architecture_tool.validate_data(base, "finding.schema.json", Path("f.yaml"))

        calibrated = _sample_finding(severity="high", calibrated_severity="low")
        self.assertEqual(
            architecture_tool.effective_finding_severity(calibrated), "low"
        )
        architecture_tool.validate_data(
            calibrated, "finding.schema.json", Path("f.yaml")
        )

        # Invalid calibrated_severity fails schema and helper
        bad_cal = _sample_finding(severity="high", calibrated_severity="urgent")
        with self.assertRaises(architecture_tool.ArchitectureError):
            architecture_tool.validate_data(
                bad_cal, "finding.schema.json", Path("f.yaml")
            )
        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError, "Invalid calibrated_severity"
        ):
            architecture_tool.effective_finding_severity(bad_cal)
        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError, "Invalid severity"
        ):
            architecture_tool.effective_finding_severity({"severity": "bogus"})
        # Valid calibrated_severity must never mask an invalid or missing raw severity
        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError, "Invalid severity"
        ):
            architecture_tool.effective_finding_severity(
                {"severity": "bogus", "calibrated_severity": "high"}
            )
        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError, "Invalid severity"
        ):
            architecture_tool.effective_finding_severity({"calibrated_severity": "low"})

        # additionalProperties: false remains strictly enforced
        extra = _sample_finding(severity="high")
        extra["unexpected_field"] = "forbidden"
        with self.assertRaises(architecture_tool.ArchitectureError):
            architecture_tool.validate_data(
                extra, "finding.schema.json", Path("f.yaml")
            )

        # Strength finding cannot escalate via calibrated_severity
        head = self._init_governed_repo()
        blob = _git(self.root, "rev-parse", f"{head}:app.py")
        strength = _sample_finding(
            finding_id="DEMO-STR-001",
            severity="info",
            calibrated_severity="high",
            commit=head,
            blob_sha=blob,
            path="app.py",
            line_start=1,
        )
        strength["kind"] = "strength"
        _, ver_path = self._build_verified_review_pair(head=head, findings=[strength])
        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError, "must use severity 'info'"
        ):
            architecture_tool.validate_review(ver_path)

    def test_gate_and_report_use_calibrated_severity_preserving_waiver_fingerprint(
        self,
    ) -> None:
        head = self._init_governed_repo()
        blob = _git(self.root, "rev-parse", f"{head}:app.py")

        # 1. Downgrade: raw severity=high, calibrated_severity=low -> gate passes
        downgraded = _sample_finding(
            finding_id="DEMO-SEC-001",
            severity="high",
            calibrated_severity="low",
            commit=head,
            blob_sha=blob,
            path="app.py",
            line_start=1,
        )
        _, ver_path = self._build_verified_review_pair(head=head, findings=[downgraded])
        gate_pass = architecture_tool.gate_project(
            self.root,
            ver_path,
            today=date(2026, 12, 16),
            mode="finding",
        )
        self.assertEqual(gate_pass["status"], "pass", gate_pass)
        self.assertEqual(gate_pass["blocking"], [])

        # Report reflects calibrated severity
        report = architecture_tool.render_review_report(ver_path)
        self.assertIn("**[LOW] `DEMO-SEC-001`", report)

        # 2. Upgrade: raw severity=medium, calibrated_severity=critical
        upgraded = _sample_finding(
            finding_id="DEMO-SEC-002",
            severity="medium",
            calibrated_severity="critical",
            commit=head,
            blob_sha=blob,
            path="app.py",
            line_start=1,
            level="V2",
        )
        _, ver_path_up = self._build_verified_review_pair(
            head=head, findings=[upgraded]
        )
        gate_fail = architecture_tool.gate_project(
            self.root,
            ver_path_up,
            today=date(2026, 12, 16),
            mode="finding",
        )
        self.assertEqual(gate_fail["status"], "fail")
        self.assertEqual(gate_fail["blocking"][0]["severity"], "critical")
        self.assertIn("below required V3", gate_fail["blocking"][0]["reason"])
        sarif = architecture_tool.gate_result_to_sarif(gate_fail)
        self.assertEqual(sarif["runs"][0]["results"][0]["level"], "error")

        # 3. Upward escalation (medium -> critical) must NOT silently inherit
        # a waiver bound only to lower raw severity (HENGMU-SEC-001)
        upgraded_v3 = _sample_finding(
            finding_id="DEMO-SEC-002",
            severity="medium",
            calibrated_severity="critical",
            commit=head,
            blob_sha=blob,
            path="app.py",
            line_start=1,
            level="V3",
            verifier_type="human",
        )
        _, ver_path_v3 = self._build_verified_review_pair(
            head=head, findings=[upgraded_v3]
        )
        loaded_ver = architecture_tool.load_yaml(ver_path_v3)
        raw_fp = loaded_ver["findings"][0]["fingerprint"]
        policy_path = self.root / ".architecture" / "gate-policy.yaml"
        policy = architecture_tool.load_yaml(policy_path)
        policy["waivers"] = [
            {
                "finding_id": "DEMO-SEC-002",
                "reason": "Temporarily waived during migration window.",
                "finding_fingerprint": raw_fp,
                "owner": "security-lead",
                "approved_by": "policy-owner",
                "expires_on": "2027-01-31",
            }
        ]
        architecture_tool.write_yaml(policy_path, policy)
        gate_escalated_waiver = architecture_tool.gate_project(
            self.root,
            ver_path_v3,
            today=date(2026, 12, 16),
            mode="finding",
        )
        self.assertEqual(gate_escalated_waiver["status"], "fail")
        self.assertEqual(gate_escalated_waiver["waived"], [])
        self.assertIn(
            "cannot inherit exception bound to lower raw severity medium",
            gate_escalated_waiver["blocking"][0]["reason"],
        )

        # 4. Same-level (high -> high) and downward (critical -> high) calibrations
        # still honor historical waivers bound to raw severity fingerprint
        for raw_sev, cal_sev, finding_id in (
            ("high", "high", "DEMO-SEC-SAME"),
            ("critical", "high", "DEMO-SEC-DOWN"),
        ):
            with self.subTest(raw_sev=raw_sev, cal_sev=cal_sev):
                item = _sample_finding(
                    finding_id=finding_id,
                    severity=raw_sev,
                    calibrated_severity=cal_sev,
                    commit=head,
                    blob_sha=blob,
                    path="app.py",
                    line_start=1,
                    level="V2",
                )
                _, ver_item = self._build_verified_review_pair(
                    head=head, findings=[item]
                )
                fp = architecture_tool.load_yaml(ver_item)["findings"][0]["fingerprint"]
                policy["waivers"] = [
                    {
                        "finding_id": finding_id,
                        "reason": "Historical waiver compatible with same/lower tier.",
                        "finding_fingerprint": fp,
                        "owner": "security-lead",
                        "approved_by": "policy-owner",
                        "expires_on": "2027-01-31",
                    }
                ]
                architecture_tool.write_yaml(policy_path, policy)
                gate_ok = architecture_tool.gate_project(
                    self.root,
                    ver_item,
                    today=date(2026, 12, 16),
                    mode="finding",
                )
                self.assertEqual(gate_ok["status"], "pass", gate_ok)
                self.assertEqual(gate_ok["waived"], [finding_id])

    def test_gate_blocks_upward_calibrated_severity_for_baseline_and_risk_acceptance(
        self,
    ) -> None:
        head = self._init_governed_repo()
        blob = _git(self.root, "rev-parse", f"{head}:app.py")
        arch = self.root / ".architecture"

        # High -> critical with matching active baseline must fail closed
        escalated_base = _sample_finding(
            finding_id="DEMO-BASE-UP",
            severity="high",
            calibrated_severity="critical",
            commit=head,
            blob_sha=blob,
            path="app.py",
            line_start=1,
            level="V3",
            verifier_type="human",
        )
        _, ver_base = self._build_verified_review_pair(
            head=head, findings=[escalated_base]
        )
        base_fp = architecture_tool.load_yaml(ver_base)["findings"][0]["fingerprint"]
        architecture_tool.write_yaml(
            arch / "baseline.yaml",
            {
                "schema_version": "1.1",
                "findings": [
                    {
                        "id": "DEMO-BASE-UP",
                        "finding_fingerprint": base_fp,
                        "reason": "Legacy baseline bound to high severity.",
                        "owner": "platform-lead",
                        "recorded_on": "2026-12-01",
                        "expires_on": "2027-03-01",
                    }
                ],
            },
        )
        res_base = architecture_tool.gate_project(
            self.root, ver_base, today=date(2026, 12, 16), mode="finding"
        )
        self.assertEqual(res_base["status"], "fail")
        self.assertEqual(res_base["baselined"], [])
        self.assertIn(
            "cannot inherit exception bound to lower raw severity high",
            res_base["blocking"][0]["reason"],
        )

        # High -> critical accepted-risk with matching authorized risk acceptance
        # must fail closed
        policy_path = arch / "gate-policy.yaml"
        policy = architecture_tool.load_yaml(policy_path)
        policy["block"]["verification_levels"]["accepted_risk"] = "V3"
        architecture_tool.write_yaml(policy_path, policy)
        escalated_acc = _sample_finding(
            finding_id="DEMO-RISK-UP",
            severity="high",
            calibrated_severity="critical",
            commit=head,
            blob_sha=blob,
            path="app.py",
            line_start=1,
            status="accepted-risk",
            level="V3",
            verifier_type="human",
        )
        _, ver_acc = self._build_verified_review_pair(
            head=head, findings=[escalated_acc]
        )
        acc_fp = architecture_tool.load_yaml(ver_acc)["findings"][0]["fingerprint"]
        architecture_tool.write_yaml(
            arch / "risk-acceptances.yaml",
            {
                "schema_version": "1.1",
                "acceptances": [
                    {
                        "finding_id": "DEMO-RISK-UP",
                        "finding_fingerprint": acc_fp,
                        "accepted_by": "risk-owner",
                        "approved_by": "policy-owner",
                        "reason": "Accepted at high severity only.",
                        "compensating_controls": ["Scoped allowlist"],
                        "accepted_at": "2026-12-01T00:00:00+00:00",
                        "expires_on": "2027-03-01",
                    }
                ],
            },
        )
        res_acc = architecture_tool.gate_project(
            self.root, ver_acc, today=date(2026, 12, 16), mode="finding"
        )
        self.assertEqual(res_acc["status"], "fail")
        self.assertEqual(res_acc["accepted_risks"], [])
        self.assertIn(
            "cannot inherit risk acceptance bound to lower raw severity high",
            res_acc["blocking"][0]["reason"],
        )

        # Downward critical -> high still honors baseline and risk acceptance
        down_acc = _sample_finding(
            finding_id="DEMO-RISK-DOWN",
            severity="critical",
            calibrated_severity="high",
            commit=head,
            blob_sha=blob,
            path="app.py",
            line_start=1,
            status="accepted-risk",
            level="V3",
            verifier_type="human",
        )
        _, ver_down_acc = self._build_verified_review_pair(
            head=head, findings=[down_acc]
        )
        down_fp = architecture_tool.load_yaml(ver_down_acc)["findings"][0][
            "fingerprint"
        ]
        architecture_tool.write_yaml(
            arch / "risk-acceptances.yaml",
            {
                "schema_version": "1.1",
                "acceptances": [
                    {
                        "finding_id": "DEMO-RISK-DOWN",
                        "finding_fingerprint": down_fp,
                        "accepted_by": "risk-owner",
                        "approved_by": "policy-owner",
                        "reason": "Accepted at critical severity.",
                        "compensating_controls": ["Scoped allowlist"],
                        "accepted_at": "2026-12-01T00:00:00+00:00",
                        "expires_on": "2027-03-01",
                    }
                ],
            },
        )
        res_down_acc = architecture_tool.gate_project(
            self.root, ver_down_acc, today=date(2026, 12, 16), mode="finding"
        )
        self.assertEqual(res_down_acc["status"], "pass", res_down_acc)
        self.assertEqual(res_down_acc["accepted_risks"], ["DEMO-RISK-DOWN"])

    def test_review_diff_correlates_across_commits_and_fingerprint_emits_stable_key(
        self,
    ) -> None:
        head = self._init_governed_repo()
        blob = _git(self.root, "rev-parse", f"{head}:app.py")

        f_before = _sample_finding(
            finding_id="DEMO-OLD-001",
            severity="high",
            commit=head,
            blob_sha=blob,
            path="app.py",
            line_start=1,
        )
        f_same_before = _sample_finding(
            finding_id="DEMO-KEEP-001",
            severity="high",
            commit=head,
            blob_sha=blob,
            path="app.py",
            line_start=1,
        )
        f_same_before["rule_id"] = "PROJECT.CONTRACT.001"
        f_same_before["title"] = "Schema contract drifts"
        cand_path, before_path = self._build_verified_review_pair(
            head=head, findings=[f_before, f_same_before]
        )

        # Second review after edit: renamed ID + new commit/blob + calibrated_severity
        (self.root / "app.py").write_text(
            "def handle():\n    return 'v2'\n", encoding="utf-8"
        )
        _git(self.root, "add", "app.py")
        _git(self.root, "commit", "-qm", "Update app")
        head2 = _git(self.root, "rev-parse", "HEAD")
        blob2 = _git(self.root, "rev-parse", f"{head2}:app.py")

        f_after = _sample_finding(
            finding_id="DEMO-NEW-001",
            severity="high",
            calibrated_severity="medium",
            commit=head2,
            blob_sha=blob2,
            path="app.py",
            line_start=2,
        )
        f_same_after = copy.deepcopy(f_same_before)
        f_same_after["calibrated_severity"] = "low"
        after_review = copy.deepcopy(architecture_tool.load_yaml(before_path))
        after_review["review"]["id"] = "demo-20261217-verified"
        after_review["review"]["commit"] = head2
        for item in (f_after, f_same_after):
            item["fingerprint"] = architecture_tool.finding_fingerprint("demo", item)
        after_review["findings"] = [f_after, f_same_after]
        for row in after_review["coverage"]:
            if row["rule_id"] == "PROJECT.SECURITY.001":
                row["finding_ids"] = ["DEMO-NEW-001"]
        after_path = (
            self.root / ".architecture" / "reviews" / "2026-12-17-verified.yaml"
        )
        architecture_tool.write_yaml(after_path, after_review)

        diff = architecture_tool.review_diff(before_path, after_path)
        self.assertEqual(diff["summary"]["added"], 1)
        self.assertEqual(diff["summary"]["removed"], 1)
        self.assertEqual(diff["summary"]["correlated"], 1)
        self.assertEqual(diff["correlated"][0]["before_ids"], ["DEMO-OLD-001"])
        self.assertEqual(diff["correlated"][0]["after_ids"], ["DEMO-NEW-001"])
        self.assertEqual(
            diff["correlated"][0]["stable_key"],
            architecture_tool.stable_finding_key(f_before),
        )
        self.assertEqual(diff["added"][0]["severity"], "medium")
        self.assertEqual(diff["changed"][0]["id"], "DEMO-KEEP-001")
        self.assertIn("calibrated_severity", diff["changed"][0]["changed_fields"])
        self.assertEqual(diff["changed"][0]["after"]["severity"], "low")

        # review_bindings emits finding_stable_keys
        bindings = architecture_tool.review_bindings(self.root, cand_path)
        self.assertEqual(
            bindings["finding_stable_keys"]["DEMO-OLD-001"],
            architecture_tool.stable_finding_key(f_before),
        )

        # fingerprint-artifact CLI & wrapper emit stable_key
        cli_args = architecture_tool.build_parser().parse_args(
            ["fingerprint-artifact", str(after_path)]
        )
        out = io.StringIO()
        with redirect_stdout(out):
            code = architecture_tool.run(cli_args)
        self.assertEqual(code, 0)
        cli_fp = json.loads(out.getvalue())
        self.assertEqual(
            cli_fp["findings"][0]["stable_key"],
            architecture_tool.stable_finding_key(f_after),
        )

        standalone_path = self.root / "standalone-finding.yaml"
        architecture_tool.write_yaml(standalone_path, f_after)
        wrapper_fp = fingerprint_artifact.fingerprint(standalone_path, "demo")
        self.assertEqual(
            wrapper_fp["stable_key"],
            architecture_tool.stable_finding_key(f_after),
        )

    def test_brief_uninitialized_non_git_and_missing_project(self) -> None:
        # 1. Missing project directory -> ArchitectureError (CLI exit 2)
        with self.assertRaises(architecture_tool.ArchitectureError):
            architecture_tool.build_architecture_brief(self.root / "does-not-exist")

        # 2. Non-git, uninitialized repo -> exit 0, zero side effects, explicit gaps
        args_json = architecture_tool.build_parser().parse_args(
            ["brief", "--project", str(self.root), "--format", "json"]
        )
        out = io.StringIO()
        with redirect_stdout(out):
            code = architecture_tool.run(args_json)
        self.assertEqual(code, 0)
        self.assertFalse((self.root / ".architecture").exists())
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["repository_head"], "unknown")
        self.assertEqual(payload["latest_review_commit"], "missing")
        self.assertEqual(payload["freshness"]["status"], "missing")
        self.assertEqual(payload["hard_constraints"], [])
        self.assertEqual(payload["critical_flows"], [])
        self.assertEqual(payload["active_decisions"], [])
        self.assertEqual(
            payload["active_exceptions"],
            {"waivers": [], "risk_acceptances": [], "baselines": []},
        )
        gap_kinds = {item["kind"] for item in payload["unresolved_gaps"]}
        self.assertIn("unknown-evidence", gap_kinds)
        self.assertIn("missing-artifact", gap_kinds)

        # Markdown renders explicit missing/unknown cues
        md = architecture_tool.render_architecture_brief_markdown(payload)
        self.assertIn("`missing`", md)
        self.assertIn("`unknown`", md)
        self.assertIn("## Unresolved Gaps", md)

    def test_brief_governed_repo_extracts_all_sections_supersession_and_exceptions(
        self,
    ) -> None:
        head = self._init_governed_repo()
        blob = _git(self.root, "rev-parse", f"{head}:app.py")
        arch = self.root / ".architecture"

        # Populate rich profile business_context constraints
        profile_path = arch / "profile.yaml"
        profile = architecture_tool.load_yaml(profile_path)
        profile["project"]["business_context"].update(
            {
                "required_stack": ["Python 3.11+"],
                "prohibited_services": ["External telemetry SaaS"],
                "regulatory_constraints": ["SOC2 audit trail"],
                "migration_limits": ["Zero downtime schema changes"],
                "offline_requirement": "full",
            }
        )
        architecture_tool.write_yaml(profile_path, profile)

        # Populate multi-line constraints.md + paragraph under section
        (arch / "constraints.md").write_text(
            "# Architecture constraints\n\n"
            "Intro paragraph ignored unless under section.\n\n"
            "## Runtime boundaries\n\n"
            "- Never execute shell pipelines\n"
            "  from untrusted user input.\n"
            "- Keep all state local to the repository.\n\n"
            "## Compliance\n\n"
            "Audit records must remain append-only.\n",
            encoding="utf-8",
        )

        # Populate critical-flows.md with 2 real flows + ignored Flow template
        (arch / "critical-flows.md").write_text(
            "# Critical flows\n\n"
            "## Flow template\n\n"
            "- Trigger: placeholder\n\n"
            "## Order checkout\n\n"
            "- Trigger: customer submits order\n"
            "- Authoritative owner: checkout-service\n"
            "  and ledger team\n"
            "- Security/privacy boundary: PCI isolated\n\n"
            "## Nightly settlement\n\n"
            "- Trigger: scheduled batch\n",
            encoding="utf-8",
        )

        # Findings: 1 open confirmed risk (calibrated), 1 needs-evidence, 1 resolved
        open_risk = _sample_finding(
            finding_id="DEMO-SEC-001",
            severity="medium",
            calibrated_severity="critical",
            commit=head,
            blob_sha=blob,
            path="app.py",
            line_start=1,
            status="open",
            verification_status="confirmed",
        )
        needs_ev = _sample_finding(
            finding_id="DEMO-REL-002",
            severity="high",
            commit=head,
            blob_sha=blob,
            path="app.py",
            line_start=1,
            status="open",
            verification_status="needs-evidence",
        )
        needs_ev["rule_id"] = "PROJECT.RELIABILITY.001"
        needs_ev["title"] = "Retry budget unverified"
        resolved_risk = _sample_finding(
            finding_id="DEMO-CON-003",
            severity="low",
            commit=head,
            blob_sha=blob,
            path="app.py",
            line_start=1,
            status="resolved",
            verification_status="confirmed",
        )
        resolved_risk["rule_id"] = "PROJECT.CONTRACT.001"
        resolved_risk["title"] = "Old resolved issue"

        _, ver_path = self._build_verified_review_pair(
            head=head,
            findings=[open_risk, needs_ev, resolved_risk],
            performed_at="2026-12-16T10:05:00+00:00",
        )
        ver_payload = architecture_tool.load_yaml(ver_path)
        ver_payload["critical_flow_coverage"] = [
            {"id": "order-checkout", "status": "assessed"},
            {
                "id": "nightly-settlement",
                "status": "not_assessed",
                "reason": "Batch worker offline during review",
            },
        ]
        ver_payload["unknowns"] = ["Load behavior above 10k RPS is unmeasured."]
        architecture_tool.write_yaml(ver_path, ver_payload)
        ver_sha = architecture_tool.file_sha256(ver_path)
        fp_hex = "a" * 64

        # Waivers: 1 active, 1 expired
        policy_path = arch / "gate-policy.yaml"
        policy = architecture_tool.load_yaml(policy_path)
        policy["waivers"] = [
            {
                "finding_id": "DEMO-WAIV-ACTIVE",
                "reason": "Active temporary waiver.",
                "finding_fingerprint": fp_hex,
                "owner": "platform-lead",
                "approved_by": "policy-owner",
                "expires_on": "2027-02-01",
            },
            {
                "finding_id": "DEMO-WAIV-EXPIRED",
                "reason": "Expired temporary waiver.",
                "finding_fingerprint": fp_hex,
                "owner": "platform-lead",
                "approved_by": "policy-owner",
                "expires_on": "2026-01-01",
            },
        ]
        architecture_tool.write_yaml(policy_path, policy)

        # Risk acceptances: 1 active, 1 expired, 1 future-dated
        architecture_tool.write_yaml(
            arch / "risk-acceptances.yaml",
            {
                "schema_version": "1.1",
                "acceptances": [
                    {
                        "finding_id": "DEMO-RISK-ACTIVE",
                        "finding_fingerprint": fp_hex,
                        "accepted_by": "risk-owner",
                        "approved_by": "policy-owner",
                        "reason": "Compensating firewall control verified.",
                        "compensating_controls": ["Strict egress allowlist"],
                        "accepted_at": "2026-12-01T00:00:00+00:00",
                        "expires_on": "2027-03-01",
                    },
                    {
                        "finding_id": "DEMO-RISK-EXPIRED",
                        "finding_fingerprint": fp_hex,
                        "accepted_by": "risk-owner",
                        "approved_by": "policy-owner",
                        "reason": "Older risk acceptance window ended.",
                        "compensating_controls": ["Legacy isolation"],
                        "accepted_at": "2025-01-01T00:00:00+00:00",
                        "expires_on": "2026-06-01",
                    },
                    {
                        "finding_id": "DEMO-RISK-FUTURE",
                        "finding_fingerprint": fp_hex,
                        "accepted_by": "risk-owner",
                        "approved_by": "policy-owner",
                        "reason": "Future scheduled acceptance.",
                        "compensating_controls": ["Pending control"],
                        "accepted_at": "2027-01-10T00:00:00+00:00",
                        "expires_on": "2027-06-01",
                    },
                ],
            },
        )

        # Baselines: 1 active, 1 expired, 1 future-dated
        architecture_tool.write_yaml(
            arch / "baseline.yaml",
            {
                "schema_version": "1.1",
                "findings": [
                    {
                        "id": "DEMO-BASE-ACTIVE",
                        "finding_fingerprint": fp_hex,
                        "reason": "Tracked legacy debt.",
                        "owner": "platform-lead",
                        "recorded_on": "2026-11-01",
                        "expires_on": "2027-04-01",
                    },
                    {
                        "id": "DEMO-BASE-EXPIRED",
                        "finding_fingerprint": fp_hex,
                        "reason": "Expired legacy baseline.",
                        "owner": "platform-lead",
                        "recorded_on": "2025-01-01",
                        "expires_on": "2026-02-01",
                    },
                    {
                        "id": "DEMO-BASE-FUTURE",
                        "finding_fingerprint": fp_hex,
                        "reason": "Future baseline.",
                        "owner": "platform-lead",
                        "recorded_on": "2027-01-05",
                    },
                ],
            },
        )

        # Decisions: ADR-001 (superseded by ADR-002), ADR-002 (active accepted),
        # ADR-003 (proposed -> ignored), plus 1 malformed decision YAML (-> gap)
        template_decision = architecture_tool.load_yaml(
            ROOT / "resources" / "templates" / "architecture-decision.yaml"
        )
        adr1 = copy.deepcopy(template_decision)
        adr1["schema_version"] = "1.1"
        adr1["decision"]["id"] = "ADR-DEMO-001"
        adr1["decision"]["decision_makers"] = ["architecture-owner"]
        adr1["decision"]["status"] = "accepted"
        adr1["decision"]["decided_at"] = "2026-12-10T00:00:00+00:00"
        adr1["decision"]["source_review"] = "demo-20261216-verified"
        adr1["decision"]["source_review_sha256"] = ver_sha
        adr1["decision"].pop("supersedes", None)
        adr1["decision"].pop("knowledge_selection_path", None)
        adr1["decision"].pop("knowledge_selection_sha256", None)
        architecture_tool.write_yaml(arch / "reviews" / "2026-12-10-adr1.yaml", adr1)

        adr2 = copy.deepcopy(adr1)
        adr2["decision"]["id"] = "ADR-DEMO-002"
        adr2["decision"]["decided_at"] = "2026-12-16T12:00:00+00:00"
        adr2["decision"]["supersedes"] = "ADR-DEMO-001"
        architecture_tool.write_yaml(arch / "reviews" / "2026-12-16-adr2.yaml", adr2)

        adr3 = copy.deepcopy(adr1)
        adr3["decision"]["id"] = "ADR-DEMO-003"
        adr3["decision"]["status"] = "proposed"
        architecture_tool.write_yaml(arch / "reviews" / "2026-12-16-adr3.yaml", adr3)

        (arch / "reviews" / "2026-12-16-bad-decision.yaml").write_text(
            "schema_version: '1.1'\ndecision:\n  id: bad\n",
            encoding="utf-8",
        )

        brief = architecture_tool.build_architecture_brief(
            self.root, today=date(2026, 12, 16)
        )
        self.assertEqual(brief["schema_version"], "1.0")
        self.assertEqual(brief["repository_head"], head)
        self.assertEqual(brief["latest_review_commit"], head)
        self.assertEqual(brief["freshness"]["status"], "dirty-worktree")
        self.assertTrue(brief["freshness"]["dirty_tree"])
        self.assertEqual(brief["freshness"]["changed_paths_since_review"], 0)

        # Active decisions: only ADR-DEMO-002 (ADR-001 superseded, ADR-003 proposed)
        self.assertEqual([d["id"] for d in brief["active_decisions"]], ["ADR-DEMO-002"])

        # Hard constraints: 3 from constraints.md + 5 from profile.yaml = 8 lossless
        constraint_texts = [item["text"] for item in brief["hard_constraints"]]
        self.assertEqual(len(constraint_texts), 8)
        self.assertIn(
            "Never execute shell pipelines from untrusted user input.",
            constraint_texts,
        )
        self.assertIn("Audit records must remain append-only.", constraint_texts)
        self.assertIn("Python 3.11+", constraint_texts)
        self.assertIn("External telemetry SaaS", constraint_texts)
        self.assertIn("offline_requirement: full", constraint_texts)

        # Critical flows: 2 real flows (Flow template ignored), owners + coverage
        self.assertEqual(
            [
                (f["id"], f["owner"], f["coverage_status"])
                for f in brief["critical_flows"]
            ],
            [
                ("order-checkout", "checkout-service and ledger team", "assessed"),
                ("nightly-settlement", "unknown", "not_assessed"),
            ],
        )

        # Active exceptions vs expired/future gaps
        self.assertEqual(
            [w["finding_id"] for w in brief["active_exceptions"]["waivers"]],
            ["DEMO-WAIV-ACTIVE"],
        )
        self.assertEqual(
            [a["finding_id"] for a in brief["active_exceptions"]["risk_acceptances"]],
            ["DEMO-RISK-ACTIVE"],
        )
        self.assertEqual(
            [b["finding_id"] for b in brief["active_exceptions"]["baselines"]],
            ["DEMO-BASE-ACTIVE"],
        )

        gaps = brief["unresolved_gaps"]
        open_risk_gaps = [g for g in gaps if g["kind"] == "open-risk"]
        self.assertEqual(len(open_risk_gaps), 1)
        self.assertEqual(open_risk_gaps[0]["finding_id"], "DEMO-SEC-001")
        self.assertEqual(open_risk_gaps[0]["severity"], "critical")
        self.assertEqual(
            open_risk_gaps[0]["stable_key"],
            architecture_tool.stable_finding_key(open_risk),
        )
        self.assertTrue(
            any(
                g["kind"] == "needs-evidence" and g["finding_id"] == "DEMO-REL-002"
                for g in gaps
            )
        )
        self.assertTrue(
            any(
                g["kind"] == "unassessed-flow" and g["subject"] == "nightly-settlement"
                for g in gaps
            )
        )
        self.assertTrue(any(g["kind"] == "review-unknown" for g in gaps))
        self.assertTrue(
            any(
                g["kind"] == "invalid-artifact" and "bad-decision.yaml" in g["subject"]
                for g in gaps
            )
        )
        expired_subjects = {
            g["subject"] for g in gaps if g["kind"] == "expired-exception"
        }
        self.assertEqual(
            expired_subjects,
            {
                "DEMO-WAIV-EXPIRED",
                "DEMO-RISK-EXPIRED",
                "DEMO-RISK-FUTURE",
                "DEMO-BASE-EXPIRED",
                "DEMO-BASE-FUTURE",
            },
        )

        # Markdown renders every section clearly
        markdown = architecture_tool.render_architecture_brief_markdown(brief)
        for expected in (
            "# Architecture Constraint Brief: demo",
            "## Hard Constraints",
            "Never execute shell pipelines from untrusted user input.",
            "## Critical Flows",
            "`order-checkout`",
            "## Active Decisions",
            "`ADR-DEMO-002`",
            "## Active Exceptions",
            "### Waivers",
            "### Risk Acceptances",
            "### Baselines",
            "## Unresolved Gaps",
            "`DEMO-SEC-001`",
            "stable_key:",
        ):
            self.assertIn(expected, markdown)

        # Stale age and stale commit+age freshness states
        stale_age = architecture_tool.build_architecture_brief(
            self.root, today=date(2027, 6, 1)
        )
        self.assertEqual(stale_age["freshness"]["status"], "stale-age")

        (self.root / "app.py").write_text(
            "def handle():\n    return 'v3'\n", encoding="utf-8"
        )
        _git(self.root, "add", "app.py")
        _git(self.root, "commit", "-qm", "Post-review commit")
        stale_both = architecture_tool.build_architecture_brief(
            self.root, today=date(2027, 6, 1)
        )
        self.assertEqual(stale_both["freshness"]["status"], "stale-commit-and-age")
        self.assertEqual(stale_both["freshness"]["changed_paths_since_review"], 1)

    def test_brief_cli_stdout_readonly_and_safe_output_writing(self) -> None:
        self._init_governed_repo()
        before_files = sorted(
            p.relative_to(self.root).as_posix()
            for p in self.root.rglob("*")
            if ".git" not in p.parts
        )

        # Default stdout must produce zero filesystem side effects
        args_stdout = architecture_tool.build_parser().parse_args(
            ["brief", "--project", str(self.root)]
        )
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            code = architecture_tool.run(args_stdout)
        self.assertEqual(code, 0)
        self.assertIn("# Architecture Constraint Brief: demo", stdout.getvalue())
        after_files = sorted(
            p.relative_to(self.root).as_posix()
            for p in self.root.rglob("*")
            if ".git" not in p.parts
        )
        self.assertEqual(before_files, after_files)

        # Explicit --output .architecture/brief.md writes markdown atomically
        args_md = architecture_tool.build_parser().parse_args(
            [
                "brief",
                "--project",
                str(self.root),
                "--output",
                ".architecture/brief.md",
            ]
        )
        out_md = io.StringIO()
        with redirect_stdout(out_md):
            code_md = architecture_tool.run(args_md)
        self.assertEqual(code_md, 0)
        brief_md_path = self.root / ".architecture" / "brief.md"
        self.assertTrue(brief_md_path.is_file())
        self.assertIn(
            "# Architecture Constraint Brief: demo",
            brief_md_path.read_text(encoding="utf-8"),
        )

        # Explicit --output .architecture/brief.json --format json writes JSON
        args_json = architecture_tool.build_parser().parse_args(
            [
                "brief",
                "--project",
                str(self.root),
                "--format",
                "json",
                "--output",
                ".architecture/brief.json",
            ]
        )
        out_json = io.StringIO()
        with redirect_stdout(out_json):
            code_json = architecture_tool.run(args_json)
        self.assertEqual(code_json, 0)
        brief_json_path = self.root / ".architecture" / "brief.json"
        parsed = json.loads(brief_json_path.read_text(encoding="utf-8"))
        self.assertEqual(parsed["schema_version"], "1.0")

        # Safety boundaries: refuse escapes, YAML, canonical files, wrong suffix
        for unsafe_target, fmt in (
            ("../escape.md", "markdown"),
            (".architecture/profile.yaml", "markdown"),
            (".architecture/constraints.md", "markdown"),
            (".architecture/critical-flows.md", "markdown"),
            (".architecture/reviews/brief.md", "markdown"),
            (".architecture/brief.md", "json"),
            (".architecture/brief.json", "markdown"),
        ):
            with (
                self.subTest(target=unsafe_target, fmt=fmt),
                self.assertRaises(architecture_tool.ArchitectureError),
            ):
                architecture_tool.write_architecture_brief(
                    self.root,
                    Path(unsafe_target),
                    "content\n",
                    output_format=fmt,
                    force=True,
                )

        # In-place overwrite of default .architecture/brief.{md,json} allowed
        # without --force
        architecture_tool.write_architecture_brief(
            self.root,
            Path(".architecture/brief.md"),
            "# Updated brief\n",
            output_format="markdown",
        )
        architecture_tool.write_architecture_brief(
            self.root,
            Path(".architecture/brief.json"),
            '{"schema_version": "1.0"}\n',
            output_format="json",
        )

        # Existing non-default repository files (README.md, plugin.json) refuse
        # overwrite without --force, succeed with --force (HENGMU-OWN-001)
        (self.root / "README.md").write_text("# Original README\n", encoding="utf-8")
        (self.root / "plugin.json").write_text('{"name": "demo"}\n', encoding="utf-8")
        for existing_target, fmt in (
            ("README.md", "markdown"),
            ("plugin.json", "json"),
        ):
            with (
                self.subTest(existing_target=existing_target),
                self.assertRaisesRegex(
                    architecture_tool.ArchitectureError,
                    "without --force",
                ),
            ):
                architecture_tool.write_architecture_brief(
                    self.root,
                    Path(existing_target),
                    "overwritten\n",
                    output_format=fmt,
                )
        args_force = architecture_tool.build_parser().parse_args(
            [
                "brief",
                "--project",
                str(self.root),
                "--output",
                "README.md",
                "--force",
            ]
        )
        out_force = io.StringIO()
        with redirect_stdout(out_force):
            self.assertEqual(architecture_tool.run(args_force), 0)
        self.assertIn(
            "# Architecture Constraint Brief: demo",
            (self.root / "README.md").read_text(encoding="utf-8"),
        )

        # Brand-new non-protected output succeeds without --force
        architecture_tool.write_architecture_brief(
            self.root,
            Path("docs/new-brief.md"),
            "# New brief\n",
            output_format="markdown",
        )
        self.assertTrue((self.root / "docs" / "new-brief.md").is_file())

        # Custom profile governance paths are permanently protected even with --force
        profile_path = self.root / ".architecture" / "profile.yaml"
        profile = architecture_tool.load_yaml(profile_path)
        profile["project"]["constraints_file"] = "docs/custom-constraints.md"
        profile["project"]["critical_flows_file"] = "docs/custom-flows.md"
        profile["project"]["review_output"] = "governance/reviews"
        architecture_tool.write_yaml(profile_path, profile)
        for custom_target in (
            "docs/custom-constraints.md",
            "docs/custom-flows.md",
            "governance/reviews/brief.md",
        ):
            with (
                self.subTest(custom_target=custom_target),
                self.assertRaisesRegex(
                    architecture_tool.ArchitectureError,
                    "canonical governance artifact",
                ),
            ):
                architecture_tool.write_architecture_brief(
                    self.root,
                    Path(custom_target),
                    "# Clobber\n",
                    output_format="markdown",
                    force=True,
                )

        # Malformed or missing profile.yaml still enforces non-default guard
        profile_path.write_text("not: [valid\n", encoding="utf-8")
        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError, "without --force"
        ):
            architecture_tool.write_architecture_brief(
                self.root, Path("README.md"), "# X\n", output_format="markdown"
            )
        profile_path.unlink()
        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError, "without --force"
        ):
            architecture_tool.write_architecture_brief(
                self.root, Path("README.md"), "# X\n", output_format="markdown"
            )

    def test_brief_and_find_latest_review_block_symlinks_and_untrusted_decisions(
        self,
    ) -> None:
        head = self._init_governed_repo()
        arch = self.root / ".architecture"
        _, ver_path = self._build_verified_review_pair(head=head, findings=[])
        ver_sha = architecture_tool.file_sha256(ver_path)

        template_decision = architecture_tool.load_yaml(
            ROOT / "resources" / "templates" / "architecture-decision.yaml"
        )
        valid_adr = copy.deepcopy(template_decision)
        valid_adr["schema_version"] = "1.1"
        valid_adr["decision"]["id"] = "ADR-LEGIT-001"
        valid_adr["decision"]["decision_makers"] = ["architecture-owner"]
        valid_adr["decision"]["status"] = "accepted"
        valid_adr["decision"]["decided_at"] = "2026-12-10T00:00:00+00:00"
        valid_adr["decision"]["source_review"] = "demo-20261216-verified"
        valid_adr["decision"]["source_review_sha256"] = ver_sha
        valid_adr["decision"].pop("supersedes", None)
        valid_adr["decision"].pop("knowledge_selection_path", None)
        valid_adr["decision"].pop("knowledge_selection_sha256", None)
        architecture_tool.write_yaml(
            arch / "reviews" / "2026-12-10-legit.yaml", valid_adr
        )

        # 1. Forged unauthorized decision_maker trying to supersede ADR-LEGIT-001
        unauth_adr = copy.deepcopy(valid_adr)
        unauth_adr["decision"]["id"] = "ADR-ROGUE-MAKER"
        unauth_adr["decision"]["decision_makers"] = ["rogue-actor"]
        unauth_adr["decision"]["decided_at"] = "2026-12-16T12:00:00+00:00"
        unauth_adr["decision"]["supersedes"] = "ADR-LEGIT-001"
        architecture_tool.write_yaml(
            arch / "reviews" / "2026-12-16-unauth.yaml", unauth_adr
        )

        # 2. Authorized maker but missing acceptance_evidence trying to supersede
        no_ev_adr = copy.deepcopy(valid_adr)
        no_ev_adr["decision"]["id"] = "ADR-NO-EVIDENCE"
        no_ev_adr["decision"]["decided_at"] = "2026-12-16T13:00:00+00:00"
        no_ev_adr["decision"]["supersedes"] = "ADR-LEGIT-001"
        no_ev_adr["acceptance_evidence"] = []
        architecture_tool.write_yaml(
            arch / "reviews" / "2026-12-16-no-evidence.yaml", no_ev_adr
        )

        # 3. Structurally invalid accepted decision (duplicate option, bad
        # selected_option, missing keep-current, tier/effects/rejected/elimination)
        bad_struct = copy.deepcopy(valid_adr)
        bad_struct["decision"]["id"] = "ADR-BAD-STRUCT"
        bad_struct["decision"]["decided_at"] = "2026-12-16T14:00:00+00:00"
        bad_struct["decision"]["supersedes"] = "ADR-LEGIT-001"
        bad_struct["selected_option"] = "nonexistent-option"
        bad_struct["options"][0]["id"] = "modular-monolith"
        bad_struct["options"][0]["complexity_tier"] = "keep-current"
        bad_struct["options"][0]["quality_attribute_effects"] = [
            {
                "attribute": "reliability",
                "effect": "neutral",
                "rationale": "Missing auditability attribute effect.",
            }
        ]
        bad_struct["options"][1]["rejected_reasons"] = []
        bad_struct["options"][0]["rejected_reasons"] = ["still rejected"]
        bad_struct["hard_eliminations"] = [
            {
                "option_id": "nonexistent-option",
                "rule": "required-constraint-violation",
                "evidence": ["Invalid target."],
            }
        ]
        architecture_tool.write_yaml(
            arch / "reviews" / "2026-12-16-bad-struct.yaml", bad_struct
        )

        # 4. Selected option with rejected_reasons
        bad_sel_rej = copy.deepcopy(valid_adr)
        bad_sel_rej["decision"]["id"] = "ADR-SEL-REJECTED"
        bad_sel_rej["decision"]["decided_at"] = "2026-12-16T15:00:00+00:00"
        bad_sel_rej["decision"]["supersedes"] = "ADR-LEGIT-001"
        for opt in bad_sel_rej["options"]:
            if opt["id"] == bad_sel_rej["selected_option"]:
                opt["rejected_reasons"] = ["Cannot be rejected when selected."]
        architecture_tool.write_yaml(
            arch / "reviews" / "2026-12-16-sel-rejected.yaml", bad_sel_rej
        )

        # 5. External symlink inside .architecture/reviews/ for a decision YAML
        with tempfile.TemporaryDirectory() as outside_tmp:
            outside_dir = Path(outside_tmp)
            outside_adr = copy.deepcopy(valid_adr)
            outside_adr["decision"]["id"] = "ADR-OUTSIDE-LINK"
            outside_adr["decision"]["supersedes"] = "ADR-LEGIT-001"
            outside_file = outside_dir / "outside-decision.yaml"
            architecture_tool.write_yaml(outside_file, outside_adr)
            _symlink_or_skip(
                self, arch / "reviews" / "2026-12-16-outside-link.yaml", outside_file
            )

            brief = architecture_tool.build_architecture_brief(
                self.root, today=date(2026, 12, 16)
            )
            self.assertEqual(
                [d["id"] for d in brief["active_decisions"]],
                ["ADR-LEGIT-001"],
            )
            untrusted_subjects = {
                gap["subject"]
                for gap in brief["unresolved_gaps"]
                if gap["kind"] == "untrusted-decision"
            }
            self.assertEqual(
                untrusted_subjects,
                {
                    "ADR-ROGUE-MAKER",
                    "ADR-NO-EVIDENCE",
                    "ADR-BAD-STRUCT",
                    "ADR-SEL-REJECTED",
                },
            )
            self.assertTrue(
                any(
                    gap["kind"] == "invalid-artifact"
                    and gap["subject"]
                    == ".architecture/reviews/2026-12-16-outside-link.yaml"
                    and "escapes configured root" in gap["detail"]
                    for gap in brief["unresolved_gaps"]
                )
            )

            # 6. External symlink for *-verified.yaml blocked by find_latest_review
            outside_review = outside_dir / "outside-verified.yaml"
            outside_review.write_text(
                ver_path.read_text(encoding="utf-8"), encoding="utf-8"
            )
            _symlink_or_skip(
                self,
                arch / "reviews" / "2026-12-17-escape-verified.yaml",
                outside_review,
            )
            with self.assertRaisesRegex(
                architecture_tool.ArchitectureError, "escapes configured root"
            ):
                architecture_tool.find_latest_review(arch / "reviews")

            brief_with_bad_rev = architecture_tool.build_architecture_brief(
                self.root, today=date(2026, 12, 16)
            )
            self.assertEqual(brief_with_bad_rev["freshness"]["status"], "unknown")
            self.assertTrue(
                any(
                    gap["kind"] == "invalid-artifact"
                    and "escapes configured root" in gap["detail"]
                    for gap in brief_with_bad_rev["unresolved_gaps"]
                )
            )

            # 7. External symlink for .architecture/reviews directory itself
            ext_root = Path(outside_tmp) / "repo-symlink-reviews"
            ext_root.mkdir()
            _init_git_repo(ext_root)
            (ext_root / ".architecture").mkdir()
            _symlink_or_skip(
                self,
                ext_root / ".architecture" / "reviews",
                outside_dir,
                target_is_directory=True,
            )
            brief_symlink_dir = architecture_tool.build_architecture_brief(
                ext_root, today=date(2026, 12, 16)
            )
            self.assertEqual(brief_symlink_dir["freshness"]["status"], "unknown")
            self.assertTrue(
                any(
                    gap["kind"] == "invalid-artifact"
                    and gap["subject"] == ".architecture/reviews"
                    and "escapes configured root" in gap["detail"]
                    for gap in brief_symlink_dir["unresolved_gaps"]
                )
            )

    def test_naive_and_malformed_timestamps_do_not_crash_reviews_or_brief(
        self,
    ) -> None:
        head = self._init_governed_repo()
        arch = self.root / ".architecture"
        _, ver_aware_path = self._build_verified_review_pair(
            head=head, findings=[], performed_at="2026-12-16T10:00:00+00:00"
        )
        ver_sha = architecture_tool.file_sha256(ver_aware_path)

        # Create a second verified review with an offset-naive timestamp
        naive_review = copy.deepcopy(architecture_tool.load_yaml(ver_aware_path))
        naive_review["review"]["id"] = "demo-20261216-naive-verified"
        naive_review["review"]["performed_at"] = "2026-12-16T11:00:00"
        ver_naive_path = arch / "reviews" / "2026-12-16-naive-verified.yaml"
        architecture_tool.write_yaml(ver_naive_path, naive_review)

        # Simulate clean requirements-runtime.lock (no rfc3339-validator)
        empty_checker = FormatChecker(formats=())
        with (
            mock.patch.object(
                runtime_foundation, "FormatChecker", return_value=empty_checker
            ),
            mock.patch.dict(runtime_foundation._SCHEMA_VALIDATOR_CACHE, {}, clear=True),
            mock.patch.object(runtime_foundation, "_VALIDATED_FILE_CACHE", set()),
        ):
            with self.assertRaisesRegex(
                architecture_tool.ArchitectureError, "must include a timezone"
            ):
                architecture_tool.find_latest_review(arch / "reviews")

            # Remove naive review; test naive & malformed decision.decided_at in brief
            ver_naive_path.unlink()
            template_decision = architecture_tool.load_yaml(
                ROOT / "resources" / "templates" / "architecture-decision.yaml"
            )
            good_adr = copy.deepcopy(template_decision)
            good_adr["schema_version"] = "1.1"
            good_adr["decision"]["id"] = "ADR-GOOD-TS"
            good_adr["decision"]["decision_makers"] = ["architecture-owner"]
            good_adr["decision"]["status"] = "accepted"
            good_adr["decision"]["decided_at"] = "2026-12-10T00:00:00+00:00"
            good_adr["decision"]["source_review"] = "demo-20261216-verified"
            good_adr["decision"]["source_review_sha256"] = ver_sha
            good_adr["decision"].pop("supersedes", None)
            good_adr["decision"].pop("knowledge_selection_path", None)
            good_adr["decision"].pop("knowledge_selection_sha256", None)
            architecture_tool.write_yaml(
                arch / "reviews" / "2026-12-10-good.yaml", good_adr
            )

            naive_adr = copy.deepcopy(good_adr)
            naive_adr["decision"]["id"] = "ADR-NAIVE-TS"
            naive_adr["decision"]["decided_at"] = "2026-12-16T12:00:00"
            naive_adr["decision"]["supersedes"] = "ADR-GOOD-TS"
            architecture_tool.write_yaml(
                arch / "reviews" / "2026-12-16-naive-adr.yaml", naive_adr
            )

            bad_adr = copy.deepcopy(good_adr)
            bad_adr["decision"]["id"] = "ADR-MALFORMED-TS"
            bad_adr["decision"]["decided_at"] = "not-a-timestamp"
            bad_adr["decision"]["supersedes"] = "ADR-GOOD-TS"
            architecture_tool.write_yaml(
                arch / "reviews" / "2026-12-16-malformed-adr.yaml", bad_adr
            )

            brief = architecture_tool.build_architecture_brief(
                self.root, today=date(2026, 12, 16)
            )
            self.assertEqual(
                [d["id"] for d in brief["active_decisions"]], ["ADR-GOOD-TS"]
            )
            invalid_subjects = {
                gap["subject"]
                for gap in brief["unresolved_gaps"]
                if gap["kind"] == "invalid-artifact"
            }
            self.assertIn(
                ".architecture/reviews/2026-12-16-naive-adr.yaml", invalid_subjects
            )
            self.assertIn(
                ".architecture/reviews/2026-12-16-malformed-adr.yaml", invalid_subjects
            )

        # Also test graceful degradation if latest review has a bad performed_at
        ver_payload = architecture_tool.load_yaml(ver_aware_path)
        ver_payload["review"]["performed_at"] = "not-a-timestamp"
        architecture_tool.write_yaml(ver_aware_path, ver_payload)
        with mock.patch.object(
            runtime_workflows, "find_latest_review", return_value=ver_aware_path
        ):
            brief_bad_rev_ts = architecture_tool.build_architecture_brief(
                self.root, today=date(2026, 12, 16)
            )
        self.assertEqual(brief_bad_rev_ts["freshness"]["status"], "unknown")
        self.assertTrue(
            any(
                gap["kind"] == "invalid-artifact"
                and gap["subject"]
                == ".architecture/reviews/2026-12-16-project-verified.yaml"
                for gap in brief_bad_rev_ts["unresolved_gaps"]
            )
        )

    def test_brief_detects_dirty_worktree_for_current_and_stale_commits(self) -> None:
        self._init_governed_repo()
        # Ignore reviews directory so writing a review for HEAD keeps worktree clean
        (self.root / ".gitignore").write_text(
            ".architecture/reviews/\n", encoding="utf-8"
        )
        _git(self.root, "add", ".architecture", ".gitignore")
        _git(self.root, "commit", "-qm", "Commit control plane and ignore reviews")
        clean_head = _git(self.root, "rev-parse", "HEAD")
        self._build_verified_review_pair(head=clean_head, findings=[])
        self.assertTrue(architecture_tool.git_is_clean(self.root))

        # 1. Clean tree at reviewed commit -> current, dirty_tree=False
        clean_brief = architecture_tool.build_architecture_brief(
            self.root, today=date(2026, 12, 16)
        )
        self.assertEqual(clean_brief["freshness"]["status"], "current")
        self.assertFalse(clean_brief["freshness"]["dirty_tree"])
        self.assertFalse(
            any(
                gap["kind"] == "dirty-worktree"
                for gap in clean_brief["unresolved_gaps"]
            )
        )
        clean_md = architecture_tool.render_architecture_brief_markdown(clean_brief)
        self.assertIn("worktree: `clean`", clean_md)

        # 2. Uncommitted edit at reviewed commit -> dirty-worktree, dirty_tree=True
        (self.root / "app.py").write_text(
            "def handle():\n    return 'dirty'\n", encoding="utf-8"
        )
        dirty_brief = architecture_tool.build_architecture_brief(
            self.root, today=date(2026, 12, 16)
        )
        self.assertEqual(dirty_brief["freshness"]["status"], "dirty-worktree")
        self.assertTrue(dirty_brief["freshness"]["dirty_tree"])
        dirty_kinds = [gap["kind"] for gap in dirty_brief["unresolved_gaps"]]
        self.assertIn("dirty-worktree", dirty_kinds)
        self.assertNotIn("unknown-evidence", dirty_kinds)
        dirty_md = architecture_tool.render_architecture_brief_markdown(dirty_brief)
        self.assertIn("`dirty-worktree`", dirty_md)
        self.assertIn("worktree: `dirty`", dirty_md)

        # 3. Commit change, then dirty again -> preserves stale-commit + dirty_tree=True
        _git(self.root, "add", "app.py")
        _git(self.root, "commit", "-qm", "Advance HEAD past review")
        (self.root / "app.py").write_text(
            "def handle():\n    return 'stale-and-dirty'\n", encoding="utf-8"
        )
        stale_dirty = architecture_tool.build_architecture_brief(
            self.root, today=date(2026, 12, 16)
        )
        self.assertEqual(stale_dirty["freshness"]["status"], "stale-commit")
        self.assertTrue(stale_dirty["freshness"]["dirty_tree"])
        stale_dirty_kinds = {gap["kind"] for gap in stale_dirty["unresolved_gaps"]}
        self.assertIn("stale-review", stale_dirty_kinds)
        self.assertIn("dirty-worktree", stale_dirty_kinds)

    def test_brief_handles_corrupt_artifacts_without_crashing(self) -> None:
        _init_git_repo(self.root)
        arch = self.root / ".architecture"
        arch.mkdir()
        (arch / "profile.yaml").write_text("invalid: true\n", encoding="utf-8")
        (arch / "gate-policy.yaml").write_text("invalid: true\n", encoding="utf-8")
        (arch / "risk-acceptances.yaml").write_text("invalid: true\n", encoding="utf-8")
        (arch / "baseline.yaml").write_text("invalid: true\n", encoding="utf-8")
        (arch / "constraints.md").write_text("# Constraints\n", encoding="utf-8")
        (arch / "critical-flows.md").write_text("# Critical flows\n", encoding="utf-8")
        (arch / "reviews").mkdir()
        (arch / "reviews" / "2026-corrupt-verified.yaml").write_text(
            "schema_version: '1.1'\nreview: {}\n",
            encoding="utf-8",
        )
        (arch / "reviews" / "broken.yaml").write_text("not: [valid\n", encoding="utf-8")

        brief = architecture_tool.build_architecture_brief(self.root)
        self.assertEqual(brief["latest_review_commit"], "unknown")
        self.assertEqual(brief["freshness"]["status"], "unknown")
        invalid_subjects = {
            gap["subject"]
            for gap in brief["unresolved_gaps"]
            if gap["kind"] == "invalid-artifact"
        }
        self.assertIn(".architecture/profile.yaml", invalid_subjects)
        self.assertIn(".architecture/gate-policy.yaml", invalid_subjects)
        self.assertIn(".architecture/risk-acceptances.yaml", invalid_subjects)
        self.assertIn(".architecture/baseline.yaml", invalid_subjects)
        self.assertIn(".architecture/reviews", invalid_subjects)

    def test_brief_blocks_external_control_plane_symlinks_and_partial_profile_pollution(
        self,
    ) -> None:
        # Probes 1/1B/1C/3/4/7: .architecture dir and all 6 control-plane files
        # pointing outside the repository must never leak external content.
        with tempfile.TemporaryDirectory() as outside_tmp:
            outside = Path(outside_tmp).resolve()
            outside_arch = outside / "outside-arch"
            outside_arch.mkdir()
            (outside_arch / "reviews").mkdir()

            # Build realistic outside control-plane artifacts with unique sentinels
            seed_repo = outside / "seed-repo"
            seed_repo.mkdir()
            _init_git_repo(seed_repo)
            seed_args = architecture_tool.build_parser().parse_args(
                [
                    "init-project",
                    "--repo",
                    str(seed_repo),
                    "--name",
                    "SECRET-OUTSIDE-PROFILE",
                    "--id",
                    "secret-outside-id",
                    "--type",
                    "backend-api",
                    "--quality",
                    "reliability",
                    "--review",
                    "project-architecture",
                ]
            )
            architecture_tool.init_project(seed_args)
            outside_profile = architecture_tool.load_yaml(
                seed_repo / ".architecture" / "profile.yaml"
            )
            outside_profile["project"]["business_context"]["required_stack"] = [
                "SECRET-PROFILE-STACK-LEAK"
            ]
            architecture_tool.write_yaml(outside_arch / "profile.yaml", outside_profile)
            (outside_arch / "constraints.md").write_text(
                "# Constraints\n\n## Secret\n\n- SECRET-CONSTRAINTS-LEAK\n",
                encoding="utf-8",
            )
            (outside_arch / "critical-flows.md").write_text(
                "# Critical flows\n\n## SECRET-FLOW-LEAK\n\n"
                "- Trigger: secret\n- Authoritative owner: secret-owner\n",
                encoding="utf-8",
            )
            outside_policy = architecture_tool.load_yaml(
                seed_repo / ".architecture" / "gate-policy.yaml"
            )
            fp_hex = "a" * 64
            outside_policy["waivers"] = [
                {
                    "finding_id": "SECRET-WAIVER-LEAK",
                    "reason": "SECRET-POLICY-LEAK",
                    "finding_fingerprint": fp_hex,
                    "owner": "secret-owner",
                    "approved_by": "policy-owner",
                    "expires_on": "2027-06-01",
                }
            ]
            architecture_tool.write_yaml(
                outside_arch / "gate-policy.yaml", outside_policy
            )
            architecture_tool.write_yaml(
                outside_arch / "risk-acceptances.yaml",
                {
                    "schema_version": "1.1",
                    "acceptances": [
                        {
                            "finding_id": "SECRET-RISK-LEAK",
                            "finding_fingerprint": fp_hex,
                            "accepted_by": "risk-owner",
                            "approved_by": "policy-owner",
                            "reason": "SECRET-RISK-REASON-LEAK",
                            "compensating_controls": ["SECRET-CONTROL"],
                            "accepted_at": "2026-12-01T00:00:00+00:00",
                            "expires_on": "2027-06-01",
                        }
                    ],
                },
            )
            architecture_tool.write_yaml(
                outside_arch / "baseline.yaml",
                {
                    "schema_version": "1.1",
                    "findings": [
                        {
                            "id": "SECRET-BASE-LEAK",
                            "finding_fingerprint": fp_hex,
                            "reason": "SECRET-BASELINE-REASON-LEAK",
                            "owner": "secret-owner",
                            "recorded_on": "2026-11-01",
                            "expires_on": "2027-06-01",
                        }
                    ],
                },
            )

            sentinels = (
                "SECRET-OUTSIDE-PROFILE",
                "secret-outside-id",
                "SECRET-PROFILE-STACK-LEAK",
                "SECRET-CONSTRAINTS-LEAK",
                "SECRET-FLOW-LEAK",
                "SECRET-WAIVER-LEAK",
                "SECRET-POLICY-LEAK",
                "SECRET-RISK-LEAK",
                "SECRET-RISK-REASON-LEAK",
                "SECRET-BASE-LEAK",
                "SECRET-BASELINE-REASON-LEAK",
            )

            # 1. .architecture directory itself is an outside symlink
            repo_dir_link = outside / "repo-arch-symlink"
            repo_dir_link.mkdir()
            _init_git_repo(repo_dir_link)
            _symlink_or_skip(
                self,
                repo_dir_link / ".architecture",
                outside_arch,
                target_is_directory=True,
            )
            brief_dir_link = architecture_tool.build_architecture_brief(
                repo_dir_link, today=date(2026, 12, 16)
            )
            self.assertFalse(brief_dir_link["project"]["architecture_dir_exists"])
            self.assertEqual(brief_dir_link["freshness"]["status"], "unknown")
            self.assertEqual(brief_dir_link["latest_review_commit"], "unknown")
            self.assertTrue(
                any(
                    g["kind"] == "invalid-artifact"
                    and g["subject"] == ".architecture"
                    and "escapes configured root" in g["detail"]
                    for g in brief_dir_link["unresolved_gaps"]
                )
            )
            serialized_dir = json.dumps(brief_dir_link)
            for token in sentinels:
                self.assertNotIn(token, serialized_dir)

            # 2. Each of the 6 control-plane files as an outside symlink,
            # including catch-and-fallback bypass (profile/policy present & referencing
            # default .architecture/* symlinked outside).
            for filename in (
                "profile.yaml",
                "constraints.md",
                "critical-flows.md",
                "gate-policy.yaml",
                "risk-acceptances.yaml",
                "baseline.yaml",
            ):
                with self.subTest(symlinked_control_file=filename):
                    repo_sub = outside / f"repo-link-{filename.replace('.', '-')}"
                    repo_sub.mkdir()
                    _init_git_repo(repo_sub)
                    sub_args = architecture_tool.build_parser().parse_args(
                        [
                            "init-project",
                            "--repo",
                            str(repo_sub),
                            "--name",
                            "clean-demo",
                            "--id",
                            "clean-demo",
                            "--type",
                            "backend-api",
                            "--quality",
                            "reliability",
                            "--review",
                            "project-architecture",
                        ]
                    )
                    architecture_tool.init_project(sub_args)
                    target_file = repo_sub / ".architecture" / filename
                    target_file.unlink()
                    _symlink_or_skip(self, target_file, outside_arch / filename)

                    brief_file_link = architecture_tool.build_architecture_brief(
                        repo_sub, today=date(2026, 12, 16)
                    )
                    serialized_file = json.dumps(brief_file_link)
                    for token in sentinels:
                        self.assertNotIn(token, serialized_file)
                    self.assertTrue(
                        any(
                            g["kind"] == "invalid-artifact"
                            and g["subject"] == f".architecture/{filename}"
                            and "escapes configured root" in g["detail"]
                            for g in brief_file_link["unresolved_gaps"]
                        )
                    )

            # 3. Non-regular control-plane file (broken in-repo symlink) & non-dir
            # reviews path both degrade to invalid-artifact cleanly.
            repo_nonreg = outside / "repo-non-regular"
            repo_nonreg.mkdir()
            _init_git_repo(repo_nonreg)
            nonreg_arch = repo_nonreg / ".architecture"
            nonreg_arch.mkdir()
            _symlink_or_skip(
                self,
                nonreg_arch / "constraints.md",
                nonreg_arch / "does-not-exist.md",
            )
            (nonreg_arch / "reviews").write_text("not a dir\n", encoding="utf-8")
            brief_nonreg = architecture_tool.build_architecture_brief(
                repo_nonreg, today=date(2026, 12, 16)
            )
            nonreg_invalid = {
                g["subject"]
                for g in brief_nonreg["unresolved_gaps"]
                if g["kind"] == "invalid-artifact"
            }
            self.assertIn(".architecture/constraints.md", nonreg_invalid)
            self.assertIn(".architecture/reviews", nonreg_invalid)

            # 4. Probe 17: partially invalid profile.yaml must not pollute
            # project_meta, constraints_path, or business_context constraints.
            repo_partial = outside / "repo-partial-profile"
            repo_partial.mkdir()
            _init_git_repo(repo_partial)
            partial_args = architecture_tool.build_parser().parse_args(
                [
                    "init-project",
                    "--repo",
                    str(repo_partial),
                    "--name",
                    "poisoned-name",
                    "--id",
                    "poisoned-id",
                    "--type",
                    "backend-api",
                    "--quality",
                    "reliability",
                    "--review",
                    "project-architecture",
                ]
            )
            architecture_tool.init_project(partial_args)
            custom_dir = repo_partial / "custom"
            custom_dir.mkdir()
            (custom_dir / "constraints.md").write_text(
                "# Custom\n\n## Polluted\n\n- CUSTOM-CONSTRAINT-POLLUTION\n",
                encoding="utf-8",
            )
            (repo_partial / ".architecture" / "constraints.md").write_text(
                "# Default\n\n## Default\n\n- DEFAULT-CONSTRAINT-OK\n",
                encoding="utf-8",
            )
            partial_profile_path = repo_partial / ".architecture" / "profile.yaml"
            partial_profile = architecture_tool.load_yaml(partial_profile_path)
            partial_profile["project"]["constraints_file"] = "custom/constraints.md"
            partial_profile["project"]["critical_flows_file"] = "../../outside.md"
            partial_profile["project"]["business_context"]["required_stack"] = [
                "POISONED-STACK"
            ]
            architecture_tool.write_yaml(partial_profile_path, partial_profile)

            brief_partial = architecture_tool.build_architecture_brief(
                repo_partial, today=date(2026, 12, 16)
            )
            self.assertEqual(brief_partial["project"]["id"], "missing")
            self.assertEqual(brief_partial["project"]["name"], "missing")
            self.assertEqual(brief_partial["project"]["lifecycle"], "unknown")
            self.assertEqual(brief_partial["project"]["criticality"], "unknown")
            partial_serialized = json.dumps(brief_partial)
            self.assertNotIn("CUSTOM-CONSTRAINT-POLLUTION", partial_serialized)
            self.assertNotIn("POISONED-STACK", partial_serialized)
            self.assertIn("DEFAULT-CONSTRAINT-OK", partial_serialized)
            self.assertTrue(
                any(
                    g["kind"] == "invalid-artifact"
                    and g["subject"] == ".architecture/profile.yaml"
                    for g in brief_partial["unresolved_gaps"]
                )
            )

    def test_write_brief_blocks_symlinks_in_repo_arch_and_profile_escape(
        self,
    ) -> None:
        # Probes 5A/5B, 6, and 18
        self._init_governed_repo()
        arch = self.root / ".architecture"
        readme = self.root / "README.md"
        readme.write_text("# Original README\n", encoding="utf-8")
        plugin_json = self.root / "plugin.json"
        plugin_json.write_text('{"name": "demo"}\n', encoding="utf-8")

        # Probe 5A: .architecture/brief.md -> ../README.md must refuse write even
        # with --force, and Probe 5B: README.md without --force must still refuse!
        _symlink_or_skip(self, arch / "brief.md", Path("..") / "README.md")
        _symlink_or_skip(self, arch / "brief.json", Path("..") / "plugin.json")

        for force_flag in (False, True):
            with (
                self.subTest(probe="5A-brief-md", force=force_flag),
                self.assertRaisesRegex(
                    architecture_tool.ArchitectureError, "through symlink"
                ),
            ):
                architecture_tool.write_architecture_brief(
                    self.root,
                    Path(".architecture/brief.md"),
                    "# Overwritten\n",
                    output_format="markdown",
                    force=force_flag,
                )
        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError, "through symlink"
        ):
            architecture_tool.write_architecture_brief(
                self.root,
                Path("missing-dir/../.architecture/brief.md"),
                "# Overwritten\n",
                output_format="markdown",
                force=True,
            )
        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError, "without --force"
        ):
            architecture_tool.write_architecture_brief(
                self.root,
                Path("README.md"),
                "# Overwritten\n",
                output_format="markdown",
                force=False,
            )
        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError, "without --force"
        ):
            architecture_tool.write_architecture_brief(
                self.root,
                Path("plugin.json"),
                '{"overwritten": true}\n',
                output_format="json",
                force=False,
            )
        self.assertEqual(readme.read_text(encoding="utf-8"), "# Original README\n")
        self.assertEqual(plugin_json.read_text(encoding="utf-8"), '{"name": "demo"}\n')
        (arch / "brief.md").unlink()
        (arch / "brief.json").unlink()

        # Probe 6: .architecture -> real-arch in-repo symlink must still protect
        # canonical governance files even when profile.yaml is absent and --force=True.
        real_arch = self.root / "real-arch"
        arch.rename(real_arch)
        (real_arch / "profile.yaml").unlink()
        _symlink_or_skip(self, arch, "real-arch", target_is_directory=True)
        original_constraints = (real_arch / "constraints.md").read_text(
            encoding="utf-8"
        )
        for protected_target in (
            ".architecture/constraints.md",
            "real-arch/constraints.md",
            ".architecture/reviews/out.md",
        ):
            with (
                self.subTest(probe="6-in-repo-arch-symlink", target=protected_target),
                self.assertRaisesRegex(
                    architecture_tool.ArchitectureError,
                    "canonical governance artifact",
                ),
            ):
                architecture_tool.write_architecture_brief(
                    self.root,
                    Path(protected_target),
                    "# Clobber\n",
                    output_format="markdown",
                    force=True,
                )
        self.assertEqual(
            (real_arch / "constraints.md").read_text(encoding="utf-8"),
            original_constraints,
        )
        # Legitimate default brief.md inside in-repo symlinked .architecture works
        written = architecture_tool.write_architecture_brief(
            self.root,
            Path(".architecture/brief.md"),
            "# Valid brief\n",
            output_format="markdown",
        )
        self.assertEqual(written, real_arch / "brief.md")

        # Probe 18: _profile_protected_paths must never read an outside profile.yaml
        # symlink or outside .architecture symlink.
        with tempfile.TemporaryDirectory() as outside_tmp:
            outside_dir = Path(outside_tmp).resolve()
            outside_profile = outside_dir / "outside-profile.yaml"
            outside_profile.write_text(
                "project:\n  constraints_file: docs/leaked.md\n",
                encoding="utf-8",
            )
            _symlink_or_skip(self, real_arch / "profile.yaml", outside_profile)
            with (
                mock.patch.object(
                    runtime_workflows,
                    "_load_yaml",
                    side_effect=AssertionError("must not read outside profile"),
                ),
                self.assertRaisesRegex(
                    architecture_tool.ArchitectureError, "escapes configured root"
                ),
            ):
                runtime_workflows._profile_protected_paths(self.root, arch)
            with self.assertRaisesRegex(
                architecture_tool.ArchitectureError, "escapes configured root"
            ):
                architecture_tool.write_architecture_brief(
                    self.root,
                    Path("docs/new-out.md"),
                    "# Blocked\n",
                    output_format="markdown",
                )

            # Non-file profile.yaml (directory) returns empty protected sets safely
            (real_arch / "profile.yaml").unlink()
            (real_arch / "profile.yaml").mkdir()
            self.assertEqual(
                runtime_workflows._profile_protected_paths(self.root, arch),
                (set(), set()),
            )
            (real_arch / "profile.yaml").rmdir()

            # Outside .architecture symlink fails closed in both helpers
            arch.unlink()
            _symlink_or_skip(self, arch, outside_dir, target_is_directory=True)
            with self.assertRaisesRegex(
                architecture_tool.ArchitectureError, "escapes configured root"
            ):
                runtime_workflows._profile_protected_paths(self.root, arch)
            with self.assertRaisesRegex(
                architecture_tool.ArchitectureError, "escapes configured root"
            ):
                architecture_tool.write_architecture_brief(
                    self.root,
                    Path("docs/new-out.md"),
                    "# Blocked\n",
                    output_format="markdown",
                )

            # Missing .architecture directory returns empty protected sets safely
            # and write_architecture_brief still enforces non-default --force guard.
            arch.unlink()
            self.assertEqual(
                runtime_workflows._profile_protected_paths(self.root, arch),
                (set(), set()),
            )
            with self.assertRaisesRegex(
                architecture_tool.ArchitectureError, "without --force"
            ):
                architecture_tool.write_architecture_brief(
                    self.root,
                    Path("README.md"),
                    "# Blocked\n",
                    output_format="markdown",
                )
            advisory_out = architecture_tool.write_architecture_brief(
                self.root,
                Path("docs/advisory-brief.md"),
                "# Advisory brief\n",
                output_format="markdown",
            )
            self.assertTrue(advisory_out.is_file())

    def test_brief_corrupt_or_escaping_policy_fails_closed_on_adr_trust(self) -> None:
        # Probe 10: corrupt, partially invalid, or outside-symlink gate-policy.yaml
        # must set authorized_decision_makers=set() (fail-closed) so no accepted ADR
        # enters active_decisions or supersedes prior ADRs.
        head = self._init_governed_repo()
        arch = self.root / ".architecture"
        _, ver_path = self._build_verified_review_pair(head=head, findings=[])
        ver_sha = architecture_tool.file_sha256(ver_path)

        template_decision = architecture_tool.load_yaml(
            ROOT / "resources" / "templates" / "architecture-decision.yaml"
        )
        adr1 = copy.deepcopy(template_decision)
        adr1["schema_version"] = "1.1"
        adr1["decision"]["id"] = "ADR-FAILCLOSED-001"
        adr1["decision"]["decision_makers"] = ["architecture-owner"]
        adr1["decision"]["status"] = "accepted"
        adr1["decision"]["decided_at"] = "2026-12-10T00:00:00+00:00"
        adr1["decision"]["source_review"] = "demo-20261216-verified"
        adr1["decision"]["source_review_sha256"] = ver_sha
        adr1["decision"].pop("supersedes", None)
        adr1["decision"].pop("knowledge_selection_path", None)
        adr1["decision"].pop("knowledge_selection_sha256", None)
        architecture_tool.write_yaml(arch / "reviews" / "2026-12-10-adr1.yaml", adr1)

        rogue_adr = copy.deepcopy(adr1)
        rogue_adr["decision"]["id"] = "ADR-ROGUE-002"
        rogue_adr["decision"]["decision_makers"] = ["rogue-actor"]
        rogue_adr["decision"]["decided_at"] = "2026-12-16T12:00:00+00:00"
        rogue_adr["decision"]["supersedes"] = "ADR-FAILCLOSED-001"
        architecture_tool.write_yaml(
            arch / "reviews" / "2026-12-16-rogue.yaml", rogue_adr
        )

        policy_path = arch / "gate-policy.yaml"
        valid_policy = architecture_tool.load_yaml(policy_path)

        # Case A: corrupt YAML gate-policy.yaml
        policy_path.write_text("not: [valid\n", encoding="utf-8")
        brief_corrupt = architecture_tool.build_architecture_brief(
            self.root, today=date(2026, 12, 16)
        )
        self.assertEqual(brief_corrupt["active_decisions"], [])
        untrusted_corrupt = {
            g["subject"]
            for g in brief_corrupt["unresolved_gaps"]
            if g["kind"] == "untrusted-decision"
        }
        self.assertEqual(untrusted_corrupt, {"ADR-FAILCLOSED-001", "ADR-ROGUE-002"})

        # Case B: schema-valid policy whose risk_acceptances_file escapes root
        bad_ref_policy = copy.deepcopy(valid_policy)
        bad_ref_policy["risk_acceptances_file"] = "../../outside-risk.yaml"
        bad_ref_policy["waivers"] = [
            {
                "finding_id": "DEMO-WAIV-POISON",
                "reason": "Must not leak when policy fails.",
                "finding_fingerprint": "a" * 64,
                "owner": "platform-lead",
                "approved_by": "policy-owner",
                "expires_on": "2027-02-01",
            }
        ]
        architecture_tool.write_yaml(policy_path, bad_ref_policy)
        brief_bad_ref = architecture_tool.build_architecture_brief(
            self.root, today=date(2026, 12, 16)
        )
        self.assertEqual(brief_bad_ref["project"]["product_mode"], "unknown")
        self.assertEqual(brief_bad_ref["active_exceptions"]["waivers"], [])
        self.assertEqual(brief_bad_ref["active_decisions"], [])
        self.assertEqual(
            {
                g["subject"]
                for g in brief_bad_ref["unresolved_gaps"]
                if g["kind"] == "untrusted-decision"
            },
            {"ADR-FAILCLOSED-001", "ADR-ROGUE-002"},
        )

        # Case C: escaping symlink gate-policy.yaml
        with tempfile.TemporaryDirectory() as outside_tmp:
            outside_policy = Path(outside_tmp).resolve() / "gate-policy.yaml"
            evil_policy = copy.deepcopy(valid_policy)
            evil_policy["roles"]["decision_makers"] = ["rogue-actor"]
            architecture_tool.write_yaml(outside_policy, evil_policy)
            policy_path.unlink()
            _symlink_or_skip(self, policy_path, outside_policy)
            brief_symlink = architecture_tool.build_architecture_brief(
                self.root, today=date(2026, 12, 16)
            )
            self.assertEqual(brief_symlink["active_decisions"], [])
            self.assertEqual(
                {
                    g["subject"]
                    for g in brief_symlink["unresolved_gaps"]
                    if g["kind"] == "untrusted-decision"
                },
                {"ADR-FAILCLOSED-001", "ADR-ROGUE-002"},
            )
            self.assertTrue(
                any(
                    g["kind"] == "invalid-artifact"
                    and g["subject"] == ".architecture/gate-policy.yaml"
                    and "escapes configured root" in g["detail"]
                    for g in brief_symlink["unresolved_gaps"]
                )
            )

    def test_brief_handles_non_utf8_markdown_and_yaml_gracefully(self) -> None:
        # Probe 8: non-UTF-8 constraints.md / critical-flows.md must degrade to
        # unresolved_gaps instead of crashing build_architecture_brief.
        self._init_governed_repo()
        arch = self.root / ".architecture"
        (arch / "constraints.md").write_bytes(b"\xff\xfe\x80\x81 invalid utf-8")
        (arch / "critical-flows.md").write_bytes(b"\x80\x81\xfe\xff invalid utf-8")
        (arch / "baseline.yaml").write_bytes(b"\xff\xfe invalid utf-8 yaml")

        brief = architecture_tool.build_architecture_brief(
            self.root, today=date(2026, 12, 16)
        )
        self.assertEqual(brief["schema_version"], "1.0")
        invalid_subjects = {
            g["subject"]
            for g in brief["unresolved_gaps"]
            if g["kind"] == "invalid-artifact"
        }
        self.assertIn(".architecture/constraints.md", invalid_subjects)
        self.assertIn(".architecture/critical-flows.md", invalid_subjects)
        self.assertIn(".architecture/baseline.yaml", invalid_subjects)

    def test_write_brief_enforces_case_insensitive_governance_protection(self) -> None:
        # Defect 1 regression: mixed-case governance paths must fail closed even
        # with --force on both case-insensitive (macOS/Windows) and case-sensitive
        # filesystems, returning CLI exit code 2 without modifying canonical files.
        self._init_governed_repo()
        arch = self.root / ".architecture"
        docs = self.root / "docs"
        docs.mkdir()
        custom_constraints = docs / "custom-constraints.md"
        custom_constraints.write_text(
            "# Custom Constraints\n\n- Keep custom intact\n", encoding="utf-8"
        )
        custom_reviews = docs / "custom-reviews"
        custom_reviews.mkdir()

        profile_path = arch / "profile.yaml"
        profile = architecture_tool.load_yaml(profile_path)
        profile["project"]["constraints_file"] = "docs/custom-constraints.md"
        profile["project"]["review_output"] = "docs/custom-reviews"
        architecture_tool.write_yaml(profile_path, profile)

        orig_constraints = (arch / "constraints.md").read_text(encoding="utf-8")
        orig_flows = (arch / "critical-flows.md").read_text(encoding="utf-8")
        orig_custom = custom_constraints.read_text(encoding="utf-8")

        (arch / "runs").mkdir(exist_ok=True)
        (arch / "rules").mkdir(exist_ok=True)
        _symlink_or_skip(
            self,
            self.root / "dir_link",
            Path(".architecture") / "REVIEWS",
            target_is_directory=True,
        )

        blocked_cases = [
            (".architecture/REVIEWS/injected.md", False),
            (".architecture/EVIDENCE/x.md", False),
            (".architecture/RUNS/z.md", True),
            (".architecture/RULES/r.md", True),
            (".ARCHITECTURE/reviews/y.md", False),
            (".architecture/CONSTRAINTS.MD", True),
            (".ARCHITECTURE/constraints.md", True),
            (".architecture/CRITICAL-FLOWS.MD", True),
            ("docs/CUSTOM-CONSTRAINTS.MD", True),
            ("docs/CUSTOM-REVIEWS/nested.md", True),
            ("dir_link/new.md", True),
        ]

        def run_brief_cli(rel_out: str, force: bool) -> tuple[int, str]:
            argv = [
                "architecture_tool.py",
                "brief",
                "--project",
                str(self.root),
                "--output",
                rel_out,
            ]
            if force:
                argv.append("--force")
            stdout_buf = io.StringIO()
            stderr_buf = io.StringIO()
            with (
                mock.patch.object(sys, "argv", argv),
                redirect_stdout(stdout_buf),
                redirect_stderr(stderr_buf),
            ):
                code = architecture_tool.main()
            return code, stderr_buf.getvalue()

        for rel_target, use_force in blocked_cases:
            with self.subTest(case=rel_target, force=use_force):
                with self.assertRaisesRegex(
                    architecture_tool.ArchitectureError,
                    "canonical governance artifact",
                ):
                    architecture_tool.write_architecture_brief(
                        self.root,
                        Path(rel_target),
                        "# Clobbered\n",
                        output_format="markdown",
                        force=use_force,
                    )
                code, err = run_brief_cli(rel_target, use_force)
                self.assertEqual(code, 2, msg=err)
                self.assertIn("canonical governance artifact", err)

        # Real CLI subprocess spot-check confirms exact exit code 2 without traceback
        proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "resources" / "scripts" / "architecture_tool.py"),
                "brief",
                "--project",
                str(self.root),
                "--output",
                ".architecture/CONSTRAINTS.MD",
                "--force",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertIn("canonical governance artifact", proc.stderr)

        # Hardlink alias of a profile-protected file is also blocked via samefile
        hardlink_alias = docs / "hardlink-alias.md"
        os.link(custom_constraints, hardlink_alias)
        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError,
            "canonical governance artifact",
        ):
            architecture_tool.write_architecture_brief(
                self.root,
                Path("docs/hardlink-alias.md"),
                "# Clobbered via hardlink\n",
                output_format="markdown",
                force=True,
            )
        hardlink_alias.unlink()

        # Verify zero modification to protected files and no injected outputs
        self.assertEqual(
            (arch / "constraints.md").read_text(encoding="utf-8"), orig_constraints
        )
        self.assertEqual(
            (arch / "critical-flows.md").read_text(encoding="utf-8"), orig_flows
        )
        self.assertEqual(custom_constraints.read_text(encoding="utf-8"), orig_custom)
        self.assertFalse((arch / "reviews" / "injected.md").exists())
        self.assertFalse((arch / "reviews" / "y.md").exists())
        self.assertFalse((arch / "reviews" / "new.md").exists())
        self.assertFalse((arch / "evidence" / "x.md").exists())
        self.assertFalse((arch / "runs" / "z.md").exists())
        self.assertFalse((arch / "rules" / "r.md").exists())
        self.assertFalse((custom_reviews / "nested.md").exists())

        # Protected check must run before default_outputs: if profile declares
        # .architecture/brief.md as constraints_file, writing it is permanently denied.
        profile["project"]["constraints_file"] = ".architecture/brief.md"
        architecture_tool.write_yaml(profile_path, profile)
        (arch / "brief.md").write_text("# Protected Brief\n", encoding="utf-8")
        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError,
            "canonical governance artifact",
        ):
            architecture_tool.write_architecture_brief(
                self.root,
                Path(".architecture/brief.md"),
                "# Clobber\n",
                output_format="markdown",
                force=True,
            )
        self.assertEqual(
            (arch / "brief.md").read_text(encoding="utf-8"), "# Protected Brief\n"
        )
        (arch / "brief.md").unlink()

        # .architecture -> REAL-ARCH symlink with mixed-case real-arch/constraints.md
        (self.root / "dir_link").unlink()
        real_arch_upper = self.root / "REAL-ARCH"
        arch.rename(real_arch_upper)
        (real_arch_upper / "profile.yaml").unlink()
        _symlink_or_skip(self, arch, "REAL-ARCH", target_is_directory=True)
        for rel_target in (
            "real-arch/constraints.md",
            "REAL-ARCH/CONSTRAINTS.MD",
            ".ARCHITECTURE/constraints.md",
        ):
            with self.subTest(in_repo_symlink_case=rel_target):
                with self.assertRaisesRegex(
                    architecture_tool.ArchitectureError,
                    "canonical governance artifact",
                ):
                    architecture_tool.write_architecture_brief(
                        self.root,
                        Path(rel_target),
                        "# Clobber\n",
                        output_format="markdown",
                        force=True,
                    )
                code, err = run_brief_cli(rel_target, True)
                self.assertEqual(code, 2, msg=err)
        self.assertEqual(
            (real_arch_upper / "constraints.md").read_text(encoding="utf-8"),
            orig_constraints,
        )

    def test_reviews_and_brief_handle_directories_and_oserror_with_clean_exit_codes(
        self,
    ) -> None:
        # Defect 2 regression: directories matching *.yaml / *-verified.yaml,
        # directory output targets, non-directory parents, and symlink loops must
        # never crash with uncaught OSError/IsADirectoryError (CLI exit code 1).
        self._init_governed_repo()
        arch = self.root / ".architecture"
        reviews_dir = arch / "reviews"

        # 1. Direct _load_yaml / file_sha256 on a directory raise ArchitectureError
        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError, "Cannot read file"
        ):
            architecture_tool.load_yaml(reviews_dir)
        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError, "Cannot read file"
        ):
            architecture_tool.file_sha256(reviews_dir)

        # 2. Directory entries & directory symlinks inside .architecture/reviews/
        (reviews_dir / "nested.yaml").mkdir()
        sub_dir = reviews_dir / "inputs"
        sub_dir.mkdir(exist_ok=True)
        _symlink_or_skip(
            self,
            reviews_dir / "sub-link.yaml",
            sub_dir,
            target_is_directory=True,
        )

        # Read-only brief degrades gracefully (CLI exit 0) with invalid-artifact gaps
        brief_with_dirs = architecture_tool.build_architecture_brief(
            self.root, today=date(2026, 12, 16)
        )
        invalid_subjects = {
            g["subject"]
            for g in brief_with_dirs["unresolved_gaps"]
            if g["kind"] == "invalid-artifact"
        }
        self.assertIn(".architecture/reviews/nested.yaml", invalid_subjects)
        self.assertIn(".architecture/reviews/sub-link.yaml", invalid_subjects)

        # 3. dir-verified.yaml/ directory: find_latest_review raises ArchitectureError
        # (CLI exit 2), while brief read mode still degrades gracefully (CLI exit 0).
        (reviews_dir / "dir-verified.yaml").mkdir()
        with self.assertRaisesRegex(
            architecture_tool.ArchitectureError, "not a regular file"
        ):
            architecture_tool.find_latest_review(reviews_dir)

        proc_validate = subprocess.run(
            [
                sys.executable,
                str(ROOT / "resources" / "scripts" / "architecture_tool.py"),
                "validate-review",
                str(reviews_dir / "dir-verified.yaml"),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_validate.returncode, 2)
        self.assertNotIn("Traceback", proc_validate.stderr)

        proc_brief_read = subprocess.run(
            [
                sys.executable,
                str(ROOT / "resources" / "scripts" / "architecture_tool.py"),
                "brief",
                "--project",
                str(self.root),
                "--format",
                "json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_brief_read.returncode, 0, msg=proc_brief_read.stderr)
        brief_json = json.loads(proc_brief_read.stdout)
        self.assertEqual(brief_json["freshness"]["status"], "unknown")
        brief_invalid = {
            g["subject"]
            for g in brief_json["unresolved_gaps"]
            if g["kind"] == "invalid-artifact"
        }
        self.assertIn(".architecture/reviews", brief_invalid)
        self.assertIn(".architecture/reviews/nested.yaml", brief_invalid)
        self.assertIn(".architecture/reviews/sub-link.yaml", brief_invalid)
        self.assertIn(".architecture/reviews/dir-verified.yaml", brief_invalid)

        # 4. write_architecture_brief target directory, non-dir parent, file-symlink
        # parent, and parent symlink loop must raise ArchitectureError (CLI exit 2).
        (arch / "brief.md").mkdir()
        (self.root / "plain_file").write_text("regular file\n", encoding="utf-8")
        readme = self.root / "README.md"
        readme.write_text("# README\n", encoding="utf-8")
        _symlink_or_skip(self, self.root / "link_to_readme", readme)
        _symlink_or_skip(self, self.root / "loop_a", self.root / "loop_b")
        _symlink_or_skip(self, self.root / "loop_b", self.root / "loop_a")

        bad_outputs = [
            (".architecture/brief.md", "directory"),
            ("plain_file/out.md", "Cannot write brief output"),
            ("link_to_readme/out.md", "Cannot write brief output"),
            ("loop_a/out.md", "Cannot write brief output"),
        ]
        for rel_output, expected_msg in bad_outputs:
            with self.subTest(bad_output=rel_output):
                with self.assertRaisesRegex(
                    architecture_tool.ArchitectureError, expected_msg
                ):
                    architecture_tool.write_architecture_brief(
                        self.root,
                        Path(rel_output),
                        "# Brief\n",
                        output_format="markdown",
                        force=True,
                    )
                stdout_buf = io.StringIO()
                stderr_buf = io.StringIO()
                with (
                    mock.patch.object(
                        sys,
                        "argv",
                        [
                            "architecture_tool.py",
                            "brief",
                            "--project",
                            str(self.root),
                            "--output",
                            rel_output,
                            "--force",
                        ],
                    ),
                    redirect_stdout(stdout_buf),
                    redirect_stderr(stderr_buf),
                ):
                    code = architecture_tool.main()
                self.assertEqual(code, 2, msg=stderr_buf.getvalue())
                self.assertIn(expected_msg, stderr_buf.getvalue())

        # Subprocess spot-checks confirm CLI exit code 2 without traceback
        for rel_output in (".architecture/brief.md", "loop_a/out.md"):
            proc_bad = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "resources" / "scripts" / "architecture_tool.py"),
                    "brief",
                    "--project",
                    str(self.root),
                    "--output",
                    rel_output,
                    "--force",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_bad.returncode, 2)
            self.assertNotIn("Traceback", proc_bad.stderr)

        # 5. Resolution-phase OSError/RuntimeError (e.g., symlink loop on Python
        # 3.11/3.12 or Windows) and unresolvable ~user paths wrap cleanly into
        # ArchitectureError (CLI exit code 2, no traceback).
        for exc_cls in (OSError, RuntimeError):
            with (
                self.subTest(resolve_exc=exc_cls.__name__),
                mock.patch.object(
                    Path,
                    "resolve",
                    side_effect=exc_cls("simulated symlink loop during resolve"),
                ),
            ):
                with self.assertRaisesRegex(
                    architecture_tool.ArchitectureError, "Cannot resolve"
                ):
                    runtime_foundation.require_within_root(
                        self.root, self.root / "loop", "brief output"
                    )
                with self.assertRaisesRegex(
                    architecture_tool.ArchitectureError, "Cannot resolve"
                ):
                    runtime_foundation.resolve_from_root(
                        self.root, "loop", allow_outside=True
                    )
                with self.assertRaisesRegex(
                    architecture_tool.ArchitectureError, "Cannot resolve"
                ):
                    architecture_tool.find_latest_review(reviews_dir)
                with self.assertRaisesRegex(
                    architecture_tool.ArchitectureError, "Cannot resolve"
                ):
                    architecture_tool.build_architecture_brief(self.root)
                with self.assertRaisesRegex(
                    architecture_tool.ArchitectureError, "Cannot write brief output"
                ):
                    architecture_tool.write_architecture_brief(
                        self.root,
                        Path("docs/resolve-fail.md"),
                        "# Brief\n",
                        output_format="markdown",
                    )

        with (
            mock.patch.object(
                runtime_workflows,
                "require_within_root",
                side_effect=architecture_tool.ArchitectureError(
                    "Cannot resolve brief output loop_a/out.md: Symlink loop"
                ),
            ),
            self.assertRaisesRegex(
                architecture_tool.ArchitectureError, "Cannot write brief output"
            ),
        ):
            architecture_tool.write_architecture_brief(
                self.root,
                Path("loop_a/out.md"),
                "# Brief\n",
                output_format="markdown",
            )

        # Escape error must preserve its exact message without Cannot write prefix
        with self.assertRaises(architecture_tool.ArchitectureError) as escape_ctx:
            architecture_tool.write_architecture_brief(
                self.root,
                Path("../escape.md"),
                "# Brief\n",
                output_format="markdown",
            )
        self.assertIn("brief output escapes configured root", str(escape_ctx.exception))
        self.assertNotIn("Cannot write brief output", str(escape_ctx.exception))

        # Symlink-loop project root on validate-project and gate --project exits 2
        for cli_args in (
            ["validate-project", str(self.root / "loop_a")],
            ["gate", "--project", str(self.root / "loop_a")],
            ["brief", "--project", str(self.root), "--output", "~nosuchuser_zz/o.md"],
            ["brief", "--project", "~nosuchuser_zz"],
        ):
            with self.subTest(unresolvable_cli=cli_args):
                proc_tilde = subprocess.run(
                    [
                        sys.executable,
                        str(ROOT / "resources" / "scripts" / "architecture_tool.py"),
                        *cli_args,
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc_tilde.returncode, 2)
                self.assertNotIn("Traceback", proc_tilde.stderr)

        # 6. Atomic write OSError during replace cleans up the temporary file
        (arch / "brief.md").rmdir()
        docs_dir = self.root / "docs"
        docs_dir.mkdir(exist_ok=True)
        with (
            mock.patch.object(
                Path, "replace", side_effect=OSError("simulated replace failure")
            ),
            self.assertRaisesRegex(
                architecture_tool.ArchitectureError, "Cannot write brief output"
            ),
        ):
            architecture_tool.write_architecture_brief(
                self.root,
                Path("docs/atomic-fail.md"),
                "# Brief\n",
                output_format="markdown",
            )
        self.assertEqual(list(docs_dir.glob(".brief-*")), [])

    def test_brief_read_degrades_gracefully_on_real_symlink_loops(self) -> None:
        # D2 regression: real symlink loops across every read-only brief control-plane
        # target must degrade to invalid-artifact gaps (CLI exit code 0, no traceback)
        # consistently across Python 3.11-3.14.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()

            def make_loop(
                link_a: Path, link_b: Path, *, target_is_directory: bool = False
            ) -> None:
                if link_a.exists() or link_a.is_symlink():
                    if link_a.is_dir() and not link_a.is_symlink():
                        for child in sorted(link_a.rglob("*"), reverse=True):
                            if child.is_dir() and not child.is_symlink():
                                child.rmdir()
                            else:
                                child.unlink()
                        link_a.rmdir()
                    else:
                        link_a.unlink()
                _symlink_or_skip(
                    self, link_a, link_b, target_is_directory=target_is_directory
                )
                _symlink_or_skip(
                    self, link_b, link_a, target_is_directory=target_is_directory
                )

            cases = (
                ("arch-dir", ".architecture", ".architecture", True),
                (
                    "profile",
                    ".architecture/profile.yaml",
                    ".architecture/profile.yaml",
                    False,
                ),
                (
                    "constraints",
                    ".architecture/constraints.md",
                    ".architecture/constraints.md",
                    False,
                ),
                (
                    "critical-flows",
                    ".architecture/critical-flows.md",
                    ".architecture/critical-flows.md",
                    False,
                ),
                (
                    "risk-acceptances",
                    ".architecture/risk-acceptances.yaml",
                    ".architecture/risk-acceptances.yaml",
                    False,
                ),
                ("reviews-dir", ".architecture/reviews", ".architecture/reviews", True),
                (
                    "policy",
                    ".architecture/gate-policy.yaml",
                    ".architecture/gate-policy.yaml",
                    False,
                ),
                (
                    "review-file",
                    ".architecture/reviews/2026-12-17-loop-verified.yaml",
                    ".architecture/reviews",
                    False,
                ),
            )
            for label, target_rel, expected_subject, is_dir_target in cases:
                with self.subTest(loop_case=label):
                    repo = base / f"repo-{label}"
                    repo.mkdir()
                    _init_git_repo(repo)
                    init_args = architecture_tool.build_parser().parse_args(
                        [
                            "init-project",
                            "--repo",
                            str(repo),
                            "--name",
                            f"loop-{label}",
                            "--id",
                            f"loop-{label}",
                            "--type",
                            "backend-api",
                            "--quality",
                            "reliability",
                            "--review",
                            "project-architecture",
                        ]
                    )
                    architecture_tool.init_project(init_args)
                    target_path = repo / target_rel
                    partner_path = target_path.parent / f".loop-partner-{label}"
                    make_loop(
                        target_path,
                        partner_path,
                        target_is_directory=is_dir_target,
                    )

                    brief = architecture_tool.build_architecture_brief(
                        repo, today=date(2026, 12, 17)
                    )
                    self.assertEqual(brief["schema_version"], "1.0")
                    invalid_subjects = {
                        g["subject"]
                        for g in brief["unresolved_gaps"]
                        if g["kind"] == "invalid-artifact"
                    }
                    self.assertIn(expected_subject, invalid_subjects)
                    self.assertFalse(
                        any(".loop-partner-" in subj for subj in invalid_subjects),
                        msg=f"Symlink partner leaked into subjects: {invalid_subjects}",
                    )

                    proc = subprocess.run(
                        [
                            sys.executable,
                            str(
                                ROOT / "resources" / "scripts" / "architecture_tool.py"
                            ),
                            "brief",
                            "--project",
                            str(repo),
                            "--format",
                            "json",
                        ],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(proc.returncode, 0, msg=proc.stderr)
                    self.assertNotIn("Traceback", proc.stderr)
                    parsed = json.loads(proc.stdout)
                    self.assertIn(
                        expected_subject,
                        {
                            g["subject"]
                            for g in parsed["unresolved_gaps"]
                            if g["kind"] == "invalid-artifact"
                        },
                    )

    def test_brief_preserves_configured_subject_when_resolve_returns_symlink_partner(
        self,
    ) -> None:
        # Cross-platform regression matching Windows Python 3.14 Path.resolve()
        # stopping on a loop's partner symlink inside root.
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()
            _init_git_repo(repo)
            init_args = architecture_tool.build_parser().parse_args(
                [
                    "init-project",
                    "--repo",
                    str(repo),
                    "--name",
                    "partner-subject",
                    "--id",
                    "partner-subject",
                    "--type",
                    "backend-api",
                    "--quality",
                    "reliability",
                    "--review",
                    "project-architecture",
                ]
            )
            architecture_tool.init_project(init_args)
            arch = repo / ".architecture"
            partner_constraints = arch / ".partner-constraints-dir"
            partner_constraints.mkdir()
            partner_flows = arch / ".partner-flows-dir"
            partner_flows.mkdir()
            partner_acceptances = arch / ".partner-acceptances-dir"
            partner_acceptances.mkdir()
            partner_reviews = arch / ".partner-reviews-file"
            partner_reviews.write_text("not a dir\n", encoding="utf-8")

            policy_path = arch / "gate-policy.yaml"
            policy = architecture_tool.load_yaml(policy_path)
            policy["risk_acceptances_file"] = ".architecture/risk-acceptances.yaml"
            architecture_tool.write_yaml(policy_path, policy)

            partner_map = {
                arch / "constraints.md": partner_constraints,
                arch / "critical-flows.md": partner_flows,
                arch / "risk-acceptances.yaml": partner_acceptances,
                arch / "reviews": partner_reviews,
            }
            real_resolve_path = runtime_foundation.resolve_path

            def fake_resolve_path(path: Path, field: str) -> Path:
                if path in partner_map:
                    return partner_map[path]
                return real_resolve_path(path, field)

            with (
                mock.patch.object(
                    runtime_foundation, "resolve_path", side_effect=fake_resolve_path
                ),
                mock.patch.object(
                    runtime_workflows, "resolve_path", side_effect=fake_resolve_path
                ),
            ):
                brief = architecture_tool.build_architecture_brief(
                    repo, today=date(2026, 12, 17)
                )

            expected_subjects = {
                ".architecture/constraints.md",
                ".architecture/critical-flows.md",
                ".architecture/risk-acceptances.yaml",
                ".architecture/reviews",
            }
            invalid_subjects = {
                g["subject"]
                for g in brief["unresolved_gaps"]
                if g["kind"] == "invalid-artifact"
            }
            self.assertTrue(expected_subjects.issubset(invalid_subjects))
            self.assertFalse(
                any(".partner-" in subj for subj in invalid_subjects),
                msg=f"Partner path leaked into subjects: {invalid_subjects}",
            )
            # Also cover the ValueError fallback when configured_path is outside
            # the lexical root prefix (for example, an absolute alias path).
            fallback = runtime_workflows._configured_display_rel(
                repo,
                str(repo.parent / "alias-root" / "constraints.md"),
                arch / "constraints.md",
            )
            self.assertEqual(fallback, ".architecture/constraints.md")

            # Verify symlink + `..` traversal attributes the actual target file
            # read rather than a lexically folded path.
            docs_dir = repo / "docs"
            docs_sub = docs_dir / "sub"
            docs_sub.mkdir(parents=True)
            real_constraints = docs_dir / "constraints.md"
            real_constraints.write_text(
                "# Constraints\n\n## Hard constraints\n\n- Real docs constraint.\n",
                encoding="utf-8",
            )
            # Directly verify _configured_display_rel falls back to resolved_path
            # on all platforms (including Windows, where Win32 folds `..` lexically
            # before following symlinks).
            self.assertEqual(
                runtime_workflows._configured_display_rel(
                    repo,
                    ".architecture/deep/../constraints.md",
                    real_constraints,
                ),
                "docs/constraints.md",
            )
            _symlink_or_skip(
                self, arch / "deep", Path("../docs/sub"), target_is_directory=True
            )
            profile_path = arch / "profile.yaml"
            profile = architecture_tool.load_yaml(profile_path)
            profile["project"]["constraints_file"] = (
                ".architecture/deep/../constraints.md"
            )
            architecture_tool.write_yaml(profile_path, profile)
            resolved_target = (repo / ".architecture/deep/../constraints.md").resolve()
            brief_symlink_dotdot = architecture_tool.build_architecture_brief(
                repo, today=date(2026, 12, 17)
            )
            if resolved_target == real_constraints:
                doc_constraints = [
                    item
                    for item in brief_symlink_dotdot["hard_constraints"]
                    if item["text"] == "Real docs constraint."
                ]
                self.assertEqual(len(doc_constraints), 1)
                self.assertEqual(doc_constraints[0]["source"], "docs/constraints.md")
            else:
                self.assertEqual(resolved_target, arch / "constraints.md")
                self.assertTrue(
                    all(
                        item["source"]
                        in {
                            ".architecture/constraints.md",
                            ".architecture/profile.yaml",
                        }
                        for item in brief_symlink_dotdot["hard_constraints"]
                    )
                )

    def test_brief_dogfood_repository_and_updated_roadmap_contract(self) -> None:
        brief = architecture_tool.build_architecture_brief(ROOT)
        self.assertEqual(brief["schema_version"], "1.0")
        self.assertEqual(brief["project"]["id"], "hengmu")
        self.assertEqual(len(brief["critical_flows"]), 6)
        self.assertGreaterEqual(len(brief["hard_constraints"]), 15)
        self.assertGreaterEqual(len(brief["active_decisions"]), 1)
        self.assertRegex(brief["repository_head"], r"^[0-9a-f]{40}$")
        self.assertRegex(brief["latest_review_commit"], r"^[0-9a-f]{40}$")
        markdown = architecture_tool.render_architecture_brief_markdown(brief)
        self.assertIn("# Architecture Constraint Brief: Hengmu", markdown)

        roadmap = (ROOT / "docs" / "roadmap.md").read_text(encoding="utf-8")
        for marker in (
            "v1.3.0",
            "v1.4.0",
            "v1.5.0",
            "v1.6.0",
            "v2.0.0",
            "v2.1.0",
            "archive/hengmu-slim-compressed-arm",
            "benchmarks/ablation/slim-arm-context-manifest.yaml",
            ".architecture/brief.md",
            "Rootloom",
        ):
            self.assertIn(marker, roadmap)


if __name__ == "__main__":
    unittest.main()
