"""Evidence Provider catalog, safety validation, execution, and semantic checks."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ElementTree
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from hengmu_runtime.foundation import (
    EVIDENCE_PROVIDER_ROOT,
    SHELL_INTERPRETERS,
    ArchitectureError,
    _validate_data,
    _validate_file,
    canonical_sha256,
    current_git_commit,
    file_sha256,
    git_is_clean,
    git_output,
    git_worktree_paths,
    repository_identities_match,
    require_within_root,
    sha256_bytes,
    write_yaml,
)


def load_evidence_provider_catalog() -> tuple[Path, dict[str, dict[str, Any]]]:
    path = EVIDENCE_PROVIDER_ROOT / "catalog.yaml"
    payload = _validate_file(path, "evidence-provider.schema.json")
    providers: dict[str, dict[str, Any]] = {}
    for provider in payload["providers"]:
        provider_id = provider["id"]
        if provider_id in providers:
            raise ArchitectureError(f"{path} has duplicate provider ID {provider_id}")
        providers[provider_id] = provider
    return path, providers


def validate_provider_command_safety(command: list[str], source: Path) -> None:
    executable = re.split(r"[\\/]", command[0])[-1].lower()
    normalized_executable = (
        executable[:-4] if executable.endswith(".exe") else executable
    )
    arguments = [item.lower() for item in command[1:]]
    forbidden_wrappers = SHELL_INTERPRETERS | {
        "bunx",
        "corepack",
        "env",
        "npx",
        "uvx",
        "gradlew",
        "mvnw",
        "xargs",
    }
    script_suffix = Path(executable).suffix.lower()
    if (
        executable in forbidden_wrappers
        or normalized_executable in forbidden_wrappers
        or script_suffix.endswith("sh")
        or script_suffix in {".bat", ".cmd", ".nu", ".oil", ".ps1"}
    ):
        raise ArchitectureError(
            f"{source} evidence provider command uses forbidden package or shell "
            f"runner {command[0]}"
        )

    package_actions = {
        "apt": {"install"},
        "apt-get": {"install"},
        "brew": {"install"},
        "bun": {"add", "install", "x"},
        "cargo": {"install"},
        "dnf": {"install"},
        "gem": {"install"},
        "go": {"install"},
        "npm": {
            "add",
            "ci",
            "clean-install",
            "exec",
            "i",
            "ic",
            "install",
            "install-ci-test",
            "install-test",
        },
        "pip": {"install"},
        "pip3": {"install"},
        "pnpm": {"add", "dlx", "exec", "i", "install"},
        "yarn": {"add", "dlx", "install"},
        "yum": {"install"},
    }
    if (
        normalized_executable in package_actions
        and set(arguments) & package_actions[normalized_executable]
    ):
        raise ArchitectureError(
            f"{source} evidence provider command may install or download tools: "
            + " ".join(command)
        )
    offline_tools = {
        "cargo": {"--offline"},
        "gradle": {"--offline"},
        "gradle.exe": {"--offline"},
        "mvn": {"--offline", "-o"},
        "mvn.cmd": {"--offline", "-o"},
    }
    if (
        normalized_executable in offline_tools
        and not set(arguments) & offline_tools[normalized_executable]
    ):
        raise ArchitectureError(
            f"{source} evidence provider command must use offline mode: "
            + " ".join(command)
        )
    if (
        normalized_executable in {"python", "python3", "py"}
        and len(arguments) >= 3
        and arguments[0:2] == ["-m", "pip"]
        and "install" in arguments[2:]
    ):
        raise ArchitectureError(
            f"{source} evidence provider command may install tools: "
            + " ".join(command)
        )


def validate_evidence_provider_config(
    path: Path,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    data = _validate_file(path, "evidence-provider-config.schema.json")
    _, bundled = load_evidence_provider_catalog()
    configured: dict[str, dict[str, Any]] = {}
    for provider in data["providers"]:
        provider_id = provider["id"]
        if provider_id in configured:
            raise ArchitectureError(f"{path} has duplicate provider ID {provider_id}")
        validate_provider_command_safety(provider["command"], path)
        configured[provider_id] = provider
    unknown = sorted(set(configured) - set(bundled))
    if unknown:
        raise ArchitectureError(
            f"{path} configures unknown providers: " + ", ".join(unknown)
        )
    for provider_id, config in configured.items():
        if (
            config["enabled"]
            and bundled[provider_id]["trust"] == "deterministic"
            and (
                not config.get("dependency_inputs")
                or config.get("cache_mode") != "isolated"
            )
        ):
            raise ArchitectureError(
                f"{path} enabled deterministic evidence provider {provider_id} "
                "requires a non-empty dependency_inputs closure and cache_mode "
                "isolated"
            )
    return data, configured


def provider_detect_matches(root: Path, provider: dict[str, Any]) -> list[str]:
    matches: set[str] = set()
    for marker in provider["detect"]:
        if any(character in marker for character in "*?["):
            for path in root.glob(marker):
                matches.add(path.relative_to(root).as_posix())
        else:
            path = root / marker
            if path.exists():
                matches.add(path.relative_to(root).as_posix())
    return sorted(matches)


def evidence_provider_status(project_root: Path) -> list[dict[str, Any]]:
    root = project_root.resolve()
    _, providers = load_evidence_provider_catalog()
    _, configured = validate_evidence_provider_config(
        root / ".architecture" / "evidence-providers.yaml"
    )
    result: list[dict[str, Any]] = []
    for provider_id, provider in providers.items():
        config = configured.get(provider_id)
        detected = provider_detect_matches(root, provider)
        executable: str | None = None
        executable_available = False
        if config is not None:
            try:
                executable = str(
                    resolve_provider_executable(root, config["command"][0])
                )
                executable_available = True
            except ArchitectureError:
                pass
        if config is None:
            readiness_reason = "not configured"
        elif not config["enabled"]:
            readiness_reason = "configured but disabled"
        elif not executable_available:
            readiness_reason = "configured and enabled, but executable is unavailable"
        elif not detected and not config["allow_without_detection"]:
            readiness_reason = (
                "configured and enabled, but no project marker was detected"
            )
        else:
            readiness_reason = "ready"
        command = " ".join(provider["command"])
        missing_tool_guidance = (
            provider.get("missing_tool_guidance")
            or (
                f"Catalog command '{command}' is unavailable; install or configure it "
                "outside this runtime, then explicitly configure and enable "
                "the provider."
            )
            if not executable_available
            else "Catalog tool is available; this runtime never installs providers."
        )
        result.append(
            {
                "id": provider_id,
                "configured": config is not None,
                "configuration_status": "configured" if config else "unconfigured",
                "enabled": config["enabled"] if config else False,
                "detected": detected,
                "executable": executable,
                "executable_available": executable_available,
                "ready": readiness_reason == "ready",
                "readiness_reason": readiness_reason,
                "missing_tool_guidance": missing_tool_guidance,
            }
        )
    return result


def output_record(root: Path, path: Path, content: bytes) -> dict[str, Any]:
    path.write_bytes(content)
    return {
        "path": path.relative_to(root).as_posix(),
        "sha256": sha256_bytes(content),
        "bytes": len(content),
    }


def existing_output_record(root: Path, path: Path) -> dict[str, Any]:
    content = path.read_bytes()
    return {
        "path": path.relative_to(root).as_posix(),
        "sha256": sha256_bytes(content),
        "bytes": len(content),
    }


def _junit_suites(root: ElementTree.Element) -> list[ElementTree.Element]:
    return [
        node
        for node in root.iter()
        if node.tag.rsplit("}", 1)[-1] in {"testsuites", "testsuite"}
    ]


def validate_provider_content(
    output_format: str,
    content: bytes,
) -> tuple[str, str | None]:
    if output_format in {"exit-code", "text"}:
        return "not-applicable", None
    if not content.strip():
        return "invalid", f"{output_format} output is empty"
    try:
        if output_format in {"json", "sarif"}:
            parsed = json.loads(content)
            if output_format == "json" and not isinstance(parsed, (dict, list)):
                return "invalid", "json output must be an object or array"
            if output_format == "sarif":
                runs = parsed.get("runs") if isinstance(parsed, dict) else None
                if (
                    not isinstance(parsed, dict)
                    or parsed.get("version") != "2.1.0"
                    or not isinstance(runs, list)
                    or not runs
                ):
                    return (
                        "invalid",
                        "SARIF requires version 2.1.0 and a non-empty runs array",
                    )
                for run in runs:
                    tool = run.get("tool") if isinstance(run, dict) else None
                    driver = tool.get("driver") if isinstance(tool, dict) else None
                    driver_name = (
                        driver.get("name") if isinstance(driver, dict) else None
                    )
                    if not isinstance(driver_name, str) or not driver_name.strip():
                        return (
                            "invalid",
                            "SARIF runs require tool.driver.name",
                        )
                    invocations = run.get("invocations", [])
                    if not isinstance(invocations, list) or any(
                        not isinstance(invocation, dict)
                        or not isinstance(invocation.get("executionSuccessful"), bool)
                        for invocation in invocations
                    ):
                        return (
                            "invalid",
                            "SARIF invocations require a boolean executionSuccessful",
                        )
                    results = run.get("results", [])
                    if not isinstance(results, list) or any(
                        not isinstance(result, dict)
                        or not isinstance(result.get("message"), dict)
                        for result in results
                    ):
                        return "invalid", "SARIF results require a message object"
        elif output_format == "junit":
            # A UTF-16 document interleaves the declaration with NUL bytes.
            upper_content = content.replace(b"\x00", b"").upper()
            if b"<!DOCTYPE" in upper_content or b"<!ENTITY" in upper_content:
                return (
                    "invalid",
                    "JUnit XML must not contain DTD or entity declarations",
                )
            parsed_xml = ElementTree.fromstring(content)
            root_tag = parsed_xml.tag.rsplit("}", 1)[-1]
            if root_tag not in {"testsuite", "testsuites"}:
                return "invalid", "JUnit XML root must be testsuite or testsuites"
            for parent in parsed_xml.iter():
                if parent.tag.rsplit("}", 1)[-1] in {"testsuites", "testsuite"}:
                    continue
                if any(
                    child.tag.rsplit("}", 1)[-1]
                    in {"testsuites", "testsuite", "testcase"}
                    for child in parent
                ):
                    return "invalid", "JUnit suites and cases must have a suite parent"
            suites = _junit_suites(parsed_xml)
            if not any(node.tag.rsplit("}", 1)[-1] == "testsuite" for node in suites):
                return "invalid", "JUnit XML must contain at least one testsuite"
            for suite in suites:
                for attr in ("tests", "failures", "errors", "skipped"):
                    raw = suite.attrib.get(attr)
                    if raw is not None:
                        try:
                            value = int(raw)
                        except ValueError:
                            return (
                                "invalid",
                                f"JUnit testsuite attribute {attr!r} "
                                "must be an integer",
                            )
                        if value < 0:
                            return (
                                "invalid",
                                f"JUnit testsuite attribute {attr!r} "
                                "cannot be negative",
                            )
    except (ValueError, ElementTree.ParseError, LookupError) as exc:
        return "invalid", f"{output_format} parsing failed: {exc}"
    return "valid", None


def evaluate_provider_semantics(
    output_format: str,
    content: bytes,
) -> tuple[bool, str | None]:
    """Check whether structurally valid provider output semantically passes."""
    if output_format == "junit":
        parsed_xml = ElementTree.fromstring(content)
        if any(
            node.tag.rsplit("}", 1)[-1] in {"failure", "error"}
            for node in parsed_xml.iter()
        ):
            return False, "JUnit report contains failure or error elements"
        has_tests = False
        pending = [(parsed_xml, True)]
        while pending:
            suite, eligible = pending.pop()
            failures = int(suite.attrib.get("failures", "0"))
            errors = int(suite.attrib.get("errors", "0"))
            if failures > 0 or errors > 0:
                return (
                    False,
                    f"JUnit report records failures={failures}, errors={errors}",
                )
            count = int(suite.attrib["tests"]) if "tests" in suite.attrib else None
            skipped = int(suite.attrib.get("skipped", "0"))
            if count is not None:
                if skipped > count:
                    return False, "JUnit skipped count exceeds test count"
                eligible = eligible and count > skipped
            # Aggregates can rule out execution, but never prove it. Prefer case
            # details, falling back to counters only for a summary-only leaf.
            leaf = True
            for child in suite:
                tag = child.tag.rsplit("}", 1)[-1]
                if tag in {"testsuite", "testsuites"}:
                    leaf = False
                    pending.append((child, eligible))
                elif tag == "testcase":
                    leaf = False
                    if eligible and not any(
                        item.tag.rsplit("}", 1)[-1] == "skipped" for item in child
                    ):
                        has_tests = True
            if (
                leaf
                and eligible
                and count is not None
                and suite.tag.rsplit("}", 1)[-1] == "testsuite"
            ):
                has_tests = True
        if not has_tests:
            return False, "JUnit report executed zero tests"
    elif output_format == "sarif":
        parsed = json.loads(content)
        for run in parsed.get("runs", []):
            invocations = run.get("invocations")
            if isinstance(invocations, list):
                for invocation in invocations:
                    if (
                        isinstance(invocation, dict)
                        and invocation.get("executionSuccessful") is False
                    ):
                        return (
                            False,
                            "SARIF invocation reported executionSuccessful=false",
                        )
    return True, None


def resolve_provider_executable(root: Path, command: str) -> Path:
    configured = Path(command)
    if configured.is_absolute():
        executable = configured
    elif configured.parent != Path():
        executable = require_within_root(
            root,
            root / configured,
            "evidence provider executable",
        )
    else:
        located = shutil.which(command)
        if located is None:
            raise ArchitectureError(
                f"Evidence provider executable is unavailable: {command}"
            )
        executable = Path(located)
    resolved = executable.resolve()
    if not resolved.is_file() or not os.access(resolved, os.X_OK):
        raise ArchitectureError(
            f"Evidence provider executable is unavailable: {command}"
        )
    try:
        first_line = resolved.read_bytes()[:256].splitlines()[0].lower()
    except (OSError, IndexError):
        first_line = b""
    shebang_programs = {
        Path(token.decode("utf-8", errors="ignore")).name.lower()
        for token in first_line[2:].split()
        if token and not token.startswith(b"-")
    }
    if first_line.startswith(b"#!") and any(
        program.endswith("sh") or program in SHELL_INTERPRETERS
        for program in shebang_programs
    ):
        raise ArchitectureError(
            f"Evidence provider executable is a forbidden shell wrapper: {command}"
        )
    return resolved


def provider_executable_reference(root: Path, executable_path: Path) -> str:
    """Return a portable reference for a project-local provider executable."""
    try:
        return executable_path.relative_to(root).as_posix()
    except ValueError:
        return str(executable_path)


def provider_path_reference(root: Path, path: Path) -> str:
    """Return a portable repository-relative reference for a provider path."""
    return path.relative_to(root).as_posix()


def resolve_recorded_provider_executable(root: Path, recorded: str) -> Path:
    """Resolve a recorded provider executable in the current checkout."""
    path = Path(recorded)
    if not path.is_absolute():
        return (root / path).resolve()
    return path.resolve()


def provider_dependency_inputs(
    root: Path,
    configured_inputs: list[str],
) -> list[dict[str, Any]]:
    """Resolve and hash a declared, project-contained provider dependency closure."""
    resolved: dict[str, Path] = {}
    for configured in configured_inputs:
        pattern = Path(configured)
        if (
            pattern.is_absolute()
            or ".." in pattern.parts
            or "\\" in configured
            or pattern.as_posix() != configured
        ):
            raise ArchitectureError(
                f"Evidence provider dependency input escapes the project: {configured}"
            )
        matches = sorted(root.glob(configured))
        if not matches:
            raise ArchitectureError(
                f"Evidence provider dependency input matches nothing: {configured}"
            )
        for match in matches:
            contained = require_within_root(
                root,
                match,
                "evidence provider dependency input",
            )
            candidates = (
                sorted(path for path in contained.rglob("*") if path.is_file())
                if contained.is_dir()
                else [contained]
            )
            for candidate in candidates:
                if candidate.is_symlink():
                    raise ArchitectureError(
                        "Evidence provider dependency closures cannot contain "
                        f"symbolic links: {candidate}"
                    )
                relative = candidate.relative_to(root).as_posix()
                resolved[relative] = candidate
    return [
        {
            "path": relative,
            "sha256": file_sha256(candidate),
            "bytes": candidate.stat().st_size,
        }
        for relative, candidate in sorted(resolved.items())
    ]


def run_evidence_provider(
    project_root: Path,
    provider_id: str,
    *,
    output_path: Path | None = None,
) -> tuple[Path, dict[str, Any]]:
    root = project_root.resolve()
    profile = _validate_file(
        root / ".architecture" / "profile.yaml",
        "project-profile.schema.json",
    )
    catalog_path, providers = load_evidence_provider_catalog()
    if provider_id not in providers:
        raise ArchitectureError(f"Unknown evidence provider {provider_id}")
    _, configured = validate_evidence_provider_config(
        root / ".architecture" / "evidence-providers.yaml"
    )
    config = configured.get(provider_id)
    if config is None:
        raise ArchitectureError(
            f"Evidence provider {provider_id} is not configured; refusing to run "
            "an unconfigured catalog entry"
        )
    if not config["enabled"]:
        raise ArchitectureError(
            f"Evidence provider {provider_id} is disabled in project configuration"
        )
    provider = providers[provider_id]
    configured_inputs = config.get("dependency_inputs", [])
    cache_mode = config.get("cache_mode", "unbound")
    if provider["trust"] == "deterministic" and (
        not configured_inputs or cache_mode != "isolated"
    ):
        raise ArchitectureError(
            f"Deterministic evidence provider {provider_id} requires a non-empty "
            "dependency_inputs closure and cache_mode isolated"
        )
    dependency_inputs_before = provider_dependency_inputs(root, configured_inputs)
    matches = provider_detect_matches(root, provider)
    if not matches and not config["allow_without_detection"]:
        raise ArchitectureError(
            f"Evidence provider {provider_id} has no matching project markers"
        )
    executable_path = resolve_provider_executable(root, config["command"][0])
    commit = current_git_commit(root)
    dirty_tree_at_start = not git_is_clean(root)
    timestamp = datetime.now(UTC)
    run_id = f"{provider_id}-{timestamp.strftime('%Y%m%dt%H%M%S%fz')}-{commit[:12]}"
    if output_path is None:
        evidence_root = root / ".architecture" / "evidence"
        evidence_root.mkdir(parents=True, exist_ok=True)
        artifact_path = evidence_root / f"{run_id}.yaml"
    else:
        candidate = output_path if output_path.is_absolute() else root / output_path
        artifact_path = require_within_root(root, candidate, "evidence output")
        artifact_path.parent.mkdir(parents=True, exist_ok=True)
    if artifact_path.exists():
        raise ArchitectureError(
            f"Refusing to overwrite evidence artifact: {artifact_path}"
        )
    stdout_path = artifact_path.with_suffix(".stdout")
    stderr_path = artifact_path.with_suffix(".stderr")
    structured_path = artifact_path.with_suffix(".result")
    if stdout_path.exists() or stderr_path.exists() or structured_path.exists():
        raise ArchitectureError(
            f"Refusing to overwrite evidence output beside {artifact_path}"
        )
    actual_command = [
        argument.replace("{evidence_output}", str(structured_path))
        for argument in config["command"]
    ]
    actual_command[0] = str(executable_path)
    if config["output_source"] == "file":
        if not any("{evidence_output}" in argument for argument in config["command"]):
            raise ArchitectureError(
                f"Evidence provider {provider_id} file output command must use "
                "{evidence_output}"
            )
    elif any("{evidence_output}" in argument for argument in config["command"]):
        raise ArchitectureError(
            f"Evidence provider {provider_id} uses {{evidence_output}} without "
            "file output"
        )

    safe_environment_names = {
        "PATH",
        "LANG",
        "LC_ALL",
        "SYSTEMROOT",
        "WINDIR",
        "PATHEXT",
        "TEMP",
        "TMP",
        "TMPDIR",
        *config["environment_allowlist"],
    }
    if config.get("cache_mode") == "isolated":
        safe_environment_names.update(
            {
                "HOME",
                "XDG_CACHE_HOME",
                "PIP_CACHE_DIR",
                "npm_config_cache",
                "YARN_CACHE_FOLDER",
                "CARGO_HOME",
                "GOMODCACHE",
                "GRADLE_USER_HOME",
            }
        )
    allowed_environment = {
        name: os.environ[name] for name in safe_environment_names if name in os.environ
    }
    started_at = datetime.now(UTC)
    exit_code: int | None
    with tempfile.TemporaryDirectory(prefix="hengmu-provider-cache-") as cache_dir:
        if cache_mode == "isolated":
            cache_root = Path(cache_dir)
            isolated_cache_environment = {
                "HOME": cache_root / "home",
                "XDG_CACHE_HOME": cache_root / "xdg",
                "PIP_CACHE_DIR": cache_root / "pip",
                "npm_config_cache": cache_root / "npm",
                "YARN_CACHE_FOLDER": cache_root / "yarn",
                "CARGO_HOME": cache_root / "cargo",
                "GOMODCACHE": cache_root / "go-mod",
                "GRADLE_USER_HOME": cache_root / "gradle",
            }
            for name, cache_path in isolated_cache_environment.items():
                cache_path.mkdir(parents=True, exist_ok=True)
                allowed_environment[name] = str(cache_path)
        try:
            process = subprocess.run(
                actual_command,
                cwd=root,
                env=allowed_environment,
                capture_output=True,
                check=False,
                timeout=config["timeout_seconds"],
            )
            stdout = process.stdout
            stderr = process.stderr
            exit_code = process.returncode
            status = "passed" if exit_code in config["success_exit_codes"] else "failed"
        except subprocess.TimeoutExpired as exc:
            stdout = (
                exc.stdout
                if isinstance(exc.stdout, bytes)
                else (exc.stdout or "").encode("utf-8")
            )
            stderr = (
                exc.stderr
                if isinstance(exc.stderr, bytes)
                else (exc.stderr or "").encode("utf-8")
            )
            exit_code = None
            status = "timed-out"
    completed_at = datetime.now(UTC)
    stdout_record = output_record(root, stdout_path, stdout)
    stderr_record = output_record(root, stderr_path, stderr)
    structured_record: dict[str, Any] | None = None
    if config["output_source"] == "stdout":
        structured_content = stdout
        structured_record = stdout_record
    elif config["output_source"] == "stderr":
        structured_content = stderr
        structured_record = stderr_record
    elif structured_path.is_file():
        structured_content = structured_path.read_bytes()
        structured_record = existing_output_record(root, structured_path)
    else:
        structured_content = b""
        status = "failed"
    content_validation, content_error = validate_provider_content(
        provider["output"],
        structured_content,
    )
    if content_validation == "invalid" and status != "timed-out":
        status = "failed"
    elif content_validation == "valid" and status == "passed":
        semantic_ok, _ = evaluate_provider_semantics(
            provider["output"],
            structured_content,
        )
        if not semantic_ok:
            status = "failed"
    generated_paths = {
        path.relative_to(root).as_posix()
        for path in (artifact_path, stdout_path, stderr_path, structured_path)
    }
    completed_commit = current_git_commit(root)
    dirty_tree_after = bool(git_worktree_paths(root) - generated_paths)
    dependency_inputs_after = provider_dependency_inputs(
        root,
        configured_inputs,
    )
    artifact: dict[str, Any] = {
        "schema_version": "1.2",
        "run": {
            "id": run_id,
            "provider_id": provider_id,
            "provider_catalog_sha256": file_sha256(catalog_path),
            "provider_definition_sha256": canonical_sha256(provider),
            "provider_config_sha256": canonical_sha256(config),
            "evidence_type": provider["evidence_type"],
            "trust": provider["trust"],
            "project_id": profile["project"]["id"],
            "repository_identity": profile["project"]["id"],
            "commit": commit,
            "dirty_tree": dirty_tree_at_start,
            "completed_commit": completed_commit,
            "dirty_tree_after": dirty_tree_after,
            "started_at": started_at.isoformat(),
            "completed_at": completed_at.isoformat(),
            "command": [
                provider_executable_reference(root, executable_path)
                if index == 0
                else argument.replace(
                    str(structured_path),
                    provider_path_reference(root, structured_path),
                )
                for index, argument in enumerate(actual_command)
            ],
            "executable": provider_executable_reference(root, executable_path),
            "executable_sha256": file_sha256(executable_path),
            "detect_matches": matches,
            "output_source": config["output_source"],
            "timeout_seconds": config["timeout_seconds"],
            "success_exit_codes": config["success_exit_codes"],
            "environment_names": sorted(allowed_environment),
            "dependency_inputs_before": dependency_inputs_before,
            "dependency_inputs_after": dependency_inputs_after,
            "cache_mode": cache_mode,
        },
        "result": {
            "status": status,
            "exit_code": exit_code,
            "output_format": provider["output"],
            "content_validation": content_validation,
            "stdout": stdout_record,
            "stderr": stderr_record,
        },
    }
    if structured_record is not None:
        artifact["result"]["structured_output"] = structured_record
    if content_error is not None:
        artifact["result"]["content_error"] = content_error
    _validate_data(artifact, "evidence-run.schema.json", artifact_path)
    write_yaml(artifact_path, artifact)
    return artifact_path, artifact


def validate_evidence_run(
    path: Path,
    project_root: Path,
    *,
    require_passed: bool = False,
) -> dict[str, Any]:
    root = project_root.resolve()
    candidate = path if path.is_absolute() else root / path
    artifact_path = require_within_root(root, candidate, "evidence run")
    data = _validate_file(artifact_path, "evidence-run.schema.json")
    profile = _validate_file(
        root / ".architecture" / "profile.yaml",
        "project-profile.schema.json",
    )
    if not repository_identities_match(
        data["run"]["project_id"],
        profile["project"]["id"],
    ):
        raise ArchitectureError(
            f"{artifact_path} project_id does not match project profile"
        )
    if not repository_identities_match(
        data["run"]["repository_identity"],
        profile["project"]["id"],
    ):
        raise ArchitectureError(
            f"{artifact_path} repository_identity does not match project profile"
        )
    catalog_path, providers = load_evidence_provider_catalog()
    provider = providers.get(data["run"]["provider_id"])
    if provider is None:
        raise ArchitectureError(
            f"{artifact_path} references an unknown evidence provider"
        )
    if data["run"]["provider_catalog_sha256"] != file_sha256(catalog_path):
        raise ArchitectureError(f"{artifact_path} provider catalog hash is stale")
    if data["run"]["provider_definition_sha256"] != canonical_sha256(provider):
        raise ArchitectureError(f"{artifact_path} provider definition hash is stale")
    _, configured = validate_evidence_provider_config(
        root / ".architecture" / "evidence-providers.yaml"
    )
    config = configured.get(data["run"]["provider_id"])
    if config is None:
        raise ArchitectureError(
            f"{artifact_path} provider is no longer explicitly configured"
        )
    if data["run"]["provider_config_sha256"] != canonical_sha256(config):
        raise ArchitectureError(f"{artifact_path} provider configuration hash is stale")
    if data["run"]["evidence_type"] != provider["evidence_type"]:
        raise ArchitectureError(
            f"{artifact_path} evidence type does not match provider"
        )
    if data["run"]["trust"] != provider["trust"]:
        raise ArchitectureError(f"{artifact_path} trust does not match provider")
    if data["schema_version"] == "1.2":
        expected_dependencies = provider_dependency_inputs(
            root,
            config.get("dependency_inputs", []),
        )
        if data["run"]["dependency_inputs_after"] != expected_dependencies:
            raise ArchitectureError(
                f"{artifact_path} dependency input closure is stale"
            )
        if data["run"]["cache_mode"] != config.get("cache_mode", "unbound"):
            raise ArchitectureError(f"{artifact_path} cache mode does not match config")
    if data["run"]["output_source"] != config["output_source"]:
        raise ArchitectureError(f"{artifact_path} output source does not match config")
    if data["run"]["timeout_seconds"] != config["timeout_seconds"]:
        raise ArchitectureError(f"{artifact_path} timeout does not match config")
    if data["run"]["success_exit_codes"] != config["success_exit_codes"]:
        raise ArchitectureError(
            f"{artifact_path} success exit codes do not match config"
        )
    configured_executable = resolve_provider_executable(root, config["command"][0])
    executable_path = resolve_recorded_provider_executable(
        root,
        data["run"]["executable"],
    )
    if executable_path != configured_executable:
        raise ArchitectureError(
            f"{artifact_path} executable does not match current command resolution"
        )
    if file_sha256(executable_path) != data["run"]["executable_sha256"]:
        raise ArchitectureError(f"{artifact_path} executable hash is stale")
    safe_environment_names = {
        "PATH",
        "LANG",
        "LC_ALL",
        "SYSTEMROOT",
        "WINDIR",
        "PATHEXT",
        "TEMP",
        "TMP",
        "TMPDIR",
        *config["environment_allowlist"],
    }
    if data["run"].get("cache_mode") == "isolated":
        safe_environment_names.update(
            {
                "HOME",
                "XDG_CACHE_HOME",
                "PIP_CACHE_DIR",
                "npm_config_cache",
                "YARN_CACHE_FOLDER",
                "CARGO_HOME",
                "GOMODCACHE",
                "GRADLE_USER_HOME",
            }
        )
    unexpected_environment = sorted(
        set(data["run"]["environment_names"]) - safe_environment_names
    )
    if unexpected_environment:
        raise ArchitectureError(
            f"{artifact_path} records non-allowlisted environment names: "
            + ", ".join(unexpected_environment)
        )
    expected_command = [
        argument.replace(
            "{evidence_output}",
            str(artifact_path.with_suffix(".result")),
        )
        for argument in config["command"]
    ]
    expected_command[0] = str(executable_path)
    output_path_reference = provider_path_reference(
        root,
        artifact_path.with_suffix(".result"),
    )
    recorded_command = [
        argument.replace(
            output_path_reference,
            str(artifact_path.with_suffix(".result")),
        )
        for argument in data["run"]["command"]
    ]
    recorded_command[0] = str(executable_path)
    if recorded_command != expected_command:
        raise ArchitectureError(f"{artifact_path} command does not match config")
    started_at = datetime.fromisoformat(
        data["run"]["started_at"].replace("Z", "+00:00")
    )
    completed_at = datetime.fromisoformat(
        data["run"]["completed_at"].replace("Z", "+00:00")
    )
    if completed_at < started_at:
        raise ArchitectureError(f"{artifact_path} completes before it starts")
    git_output(root, "cat-file", "-e", f"{data['run']['commit']}^{{commit}}")
    if data["schema_version"] == "1.1":
        git_output(
            root,
            "cat-file",
            "-e",
            f"{data['run']['completed_commit']}^{{commit}}",
        )
    output_contents: dict[str, bytes] = {}
    for stream in ("stdout", "stderr"):
        record = data["result"][stream]
        output_path = require_within_root(
            root,
            root / record["path"],
            f"{artifact_path}:{stream}",
        )
        if not output_path.is_file():
            raise ArchitectureError(
                f"{artifact_path} {stream} output is missing: {output_path}"
            )
        content = output_path.read_bytes()
        output_contents[stream] = content
        if len(content) != record["bytes"]:
            raise ArchitectureError(
                f"{artifact_path} {stream} byte count does not match"
            )
        if sha256_bytes(content) != record["sha256"]:
            raise ArchitectureError(
                f"{artifact_path} {stream} output hash does not match"
            )
    output_source = data["run"]["output_source"]
    if output_source in {"stdout", "stderr"}:
        structured_content = output_contents[output_source]
    else:
        structured_record = data["result"].get("structured_output")
        if structured_record is None:
            raise ArchitectureError(
                f"{artifact_path} file output has no structured_output record"
            )
        structured_path = require_within_root(
            root,
            root / structured_record["path"],
            f"{artifact_path}:structured_output",
        )
        if structured_path != artifact_path.with_suffix(".result"):
            raise ArchitectureError(
                f"{artifact_path} structured output path is not run-scoped"
            )
        if not structured_path.is_file():
            raise ArchitectureError(
                f"{artifact_path} structured output is missing: {structured_path}"
            )
        structured_content = structured_path.read_bytes()
        if len(structured_content) != structured_record["bytes"]:
            raise ArchitectureError(
                f"{artifact_path} structured output byte count does not match"
            )
        if sha256_bytes(structured_content) != structured_record["sha256"]:
            raise ArchitectureError(
                f"{artifact_path} structured output hash does not match"
            )
    content_validation, content_error = validate_provider_content(
        provider["output"],
        structured_content,
    )
    if data["result"]["content_validation"] != content_validation:
        raise ArchitectureError(
            f"{artifact_path} content validation result does not match output"
        )
    if data["result"].get("content_error") != content_error:
        raise ArchitectureError(
            f"{artifact_path} content validation error does not match output"
        )
    if data["result"]["output_format"] != provider["output"]:
        raise ArchitectureError(
            f"{artifact_path} output format does not match provider"
        )
    exit_code = data["result"]["exit_code"]
    expected_status = (
        "timed-out"
        if exit_code is None
        else ("passed" if exit_code in data["run"]["success_exit_codes"] else "failed")
    )
    if content_validation == "invalid" and expected_status != "timed-out":
        expected_status = "failed"
    elif content_validation == "valid" and expected_status == "passed":
        semantic_ok, _ = evaluate_provider_semantics(
            provider["output"],
            structured_content,
        )
        if not semantic_ok:
            expected_status = "failed"
    if data["result"]["status"] != expected_status:
        raise ArchitectureError(
            f"{artifact_path} status does not match exit and content results"
        )
    if data["result"]["status"] == "passed" and content_validation == "invalid":
        raise ArchitectureError(
            f"{artifact_path} passed despite invalid structured output"
        )
    if require_passed and data["run"]["dirty_tree"]:
        raise ArchitectureError(
            f"{artifact_path} was produced from a dirty working tree and cannot "
            "enter trusted Review or Gate evidence"
        )
    if require_passed and data["schema_version"] != "1.2":
        raise ArchitectureError(
            f"{artifact_path} legacy provider run lacks post-run repository state "
            "and dependency closure"
        )
    if require_passed and data["run"]["completed_commit"] != data["run"]["commit"]:
        raise ArchitectureError(
            f"{artifact_path} provider changed HEAD during execution"
        )
    if require_passed and data["run"]["dirty_tree_after"]:
        raise ArchitectureError(
            f"{artifact_path} provider changed the working tree during execution"
        )
    if require_passed and (
        data["run"]["trust"] == "deterministic"
        and (
            not data["run"]["dependency_inputs_before"]
            or data["run"]["cache_mode"] != "isolated"
            or data["run"]["dependency_inputs_before"]
            != data["run"]["dependency_inputs_after"]
        )
    ):
        raise ArchitectureError(
            f"{artifact_path} deterministic provider lacks a stable dependency "
            "closure and isolated cache"
        )
    if require_passed and data["result"]["status"] != "passed":
        raise ArchitectureError(
            f"{artifact_path} provider result is {data['result']['status']}"
        )
    return data
