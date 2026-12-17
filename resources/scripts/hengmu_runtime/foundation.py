"""Core paths, constants, hashing, schema validation, Git, and rule-pack primitives."""

from __future__ import annotations

import copy
import fnmatch
import hashlib
import json
import re
import subprocess
import sys
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Any, TypeVar, cast

import yaml
from jsonschema import Draft202012Validator, FormatChecker

SHARED_ROOT = Path(__file__).resolve().parent.parent.parent
SCHEMA_ROOT = SHARED_ROOT / "schemas"
TEMPLATE_ROOT = SHARED_ROOT / "templates"
RULE_ROOT = SHARED_ROOT / "rules"
KNOWLEDGE_ROOT = SHARED_ROOT / "knowledge"
EVIDENCE_PROVIDER_ROOT = SHARED_ROOT / "evidence-providers"

_FnT = TypeVar("_FnT", bound=Callable[..., Any])
_FACADE_NAMESPACES: list[dict[str, Any]] = []


def _register_facade_namespace(namespace: dict[str, Any]) -> None:
    """Register facade globals so unittest.mock.patch works across submodules."""
    if namespace not in _FACADE_NAMESPACES:
        _FACADE_NAMESPACES.append(namespace)


def _facade_fn(name: str, default: _FnT) -> _FnT:
    """Resolve facade-patched callables when tests patch ``architecture_tool``."""
    for namespace in reversed(_FACADE_NAMESPACES):
        resolved = namespace.get(name)
        if callable(resolved) and resolved is not default:
            return cast(_FnT, resolved)
    facade = sys.modules.get("architecture_tool")
    if facade is not None:
        resolved = getattr(facade, name, None)
        if callable(resolved) and resolved is not default:
            return cast(_FnT, resolved)
    return default


SEVERITY_ORDER = {
    "info": 0,
    "low": 1,
    "medium": 2,
    "high": 3,
    "critical": 4,
}


VERIFICATION_LEVEL_ORDER = {
    "V0": 0,
    "V1": 1,
    "V2": 2,
    "V3": 3,
    "V4": 4,
    "V5": 5,
}


TOOL_VERSION = "1.4.0"


TRUSTED_POLICY_VERSIONS = {"1.1", "1.2"}


BENCHMARK_TREATMENT_CONDITIONS = ("base", "full", "compressed")


REVIEW_KIND_CORE_PACK = {
    "project": "project-core",
    "ai-agent": "ai-agent-core",
    "mobile": "mobile-core",
    "portfolio": "portfolio-core",
}


REVIEW_WORKFLOW_KIND = {
    "project-architecture": "project",
    "ai-agent-architecture": "ai-agent",
    "mobile-architecture": "mobile",
    "portfolio-architecture": "portfolio",
}


EVOLUTION_ASSESSMENT_HEADINGS = (
    "Current baseline",
    "Measurable gap",
    "Volatile claims",
    "Compatibility and migration",
    "Operational and team fit",
    "Lock-in and exit",
    "Rollback",
    "Shadow or pilot evidence",
    "Revisit triggers",
)


SHELL_INTERPRETERS = frozenset(
    {
        "ash",
        "bash",
        "csh",
        "cmd",
        "cmd.exe",
        "dash",
        "elvish",
        "fish",
        "ksh",
        "ksh93",
        "mksh",
        "nu",
        "oil",
        "osh",
        "pdksh",
        "powershell",
        "powershell.exe",
        "pwsh",
        "pwsh.exe",
        "sh",
        "tcsh",
        "xonsh",
        "ysh",
        "zsh",
    }
)


REPOSITORY_RENAMES = {
    "https://github.com/liyanqing90/codex-architecture-governance": (
        "https://github.com/qingye-lab/hengmu"
    ),
    "https://github.com/liyanqing90/hengmu": "https://github.com/qingye-lab/hengmu",
}


REPOSITORY_IDENTITY_RENAMES = {
    "codex-architecture-governance": "hengmu",
}


REVIEW_EXECUTION_IMPACTS = (
    "critical",
    "security",
    "public_contract",
    "migration",
)


SAFE_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class ArchitectureError(RuntimeError):
    """User-facing input or contract error."""


_SCHEMA_CACHE: dict[tuple[Path, str], dict[str, Any]] = {}


_SCHEMA_VALIDATOR_CACHE: dict[tuple[Path, str], Draft202012Validator] = {}


_YAML_CACHE_MAX = 512


_YAML_PARSE_CACHE: dict[tuple[str, Any], dict[str, Any]] = {}


_VALIDATED_FILE_CACHE: set[tuple[str, Path, str]] = set()


def load_yaml_text(text: str) -> Any:
    return yaml.load(text, Loader=SAFE_YAML_LOADER)


def highest_verification_level(*levels: str) -> str:
    return max(levels, key=lambda value: VERIFICATION_LEVEL_ORDER[value])


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    if len(slug) < 3:
        slug = f"{slug or 'project'}-app"
    return slug[:64].rstrip("-")


def normalize_yaml_scalars(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: normalize_yaml_scalars(item) for key, item in value.items()}
    if isinstance(value, list):
        return [normalize_yaml_scalars(item) for item in value]
    return value


def _load_yaml_with_digest(path: Path) -> tuple[dict[str, Any], str]:
    try:
        raw_bytes = path.read_bytes()
    except FileNotFoundError as exc:
        raise ArchitectureError(f"Missing file: {path}") from exc
    except OSError as exc:
        raise ArchitectureError(f"Cannot read file {path}: {exc}") from exc
    digest = sha256_bytes(raw_bytes)
    cache_key = (digest, SAFE_YAML_LOADER)
    cached = _YAML_PARSE_CACHE.get(cache_key)
    if cached is not None:
        return copy.deepcopy(cached), digest
    try:
        value = load_yaml_text(raw_bytes.decode("utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError) as exc:
        raise ArchitectureError(f"Invalid YAML in {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ArchitectureError(f"Expected a YAML mapping in {path}")
    normalized = normalize_yaml_scalars(value)
    if not isinstance(normalized, dict) or not all(
        isinstance(key, str) for key in normalized
    ):
        raise ArchitectureError(f"Expected string mapping keys in {path}")
    result = cast(dict[str, Any], normalized)
    if len(_YAML_PARSE_CACHE) >= _YAML_CACHE_MAX:
        _YAML_PARSE_CACHE.clear()
    _YAML_PARSE_CACHE[cache_key] = result
    return copy.deepcopy(result), digest


def load_yaml(path: Path) -> dict[str, Any]:
    return _load_yaml_with_digest(path)[0]


def write_yaml(path: Path, value: dict[str, Any]) -> None:
    path.write_text(
        yaml.safe_dump(value, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def file_sha256(path: Path) -> str:
    try:
        return sha256_bytes(path.read_bytes())
    except FileNotFoundError as exc:
        raise ArchitectureError(f"Missing file: {path}") from exc
    except OSError as exc:
        raise ArchitectureError(f"Cannot read file {path}: {exc}") from exc


def canonical_sha256(value: Any) -> str:
    normalized = normalize_yaml_scalars(value)
    encoded = json.dumps(
        normalized,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return sha256_bytes(encoded)


def finding_semantic_fingerprint(subject_id: str, finding: dict[str, Any]) -> str:
    """Stable semantic identity preserved across independent verification.

    Verifiers may recalibrate severity/confidence and relocate or refine
    evidence bindings, while the owning subject, finding kind, rule ID, and
    invariant must remain identical to the source candidate. Full finding
    fingerprints still bind severity and evidence for acceptances and waivers.
    """
    return canonical_sha256(
        {
            "subject_id": subject_id,
            "kind": finding["kind"],
            "rule_id": finding["rule_id"],
            "invariant": finding["invariant"],
        }
    )


def finding_fingerprint(subject_id: str, finding: dict[str, Any]) -> str:
    evidence_identity = [
        {
            "type": item["type"],
            "repository": item.get("repository", ""),
            "commit": item.get("commit", item.get("source_commit", "")),
            "path": item.get("path", item.get("location", "")),
            "symbol": item.get("symbol", ""),
            "blob_sha": item.get("blob_sha", ""),
        }
        for item in finding["evidence"]
    ]
    return canonical_sha256(
        {
            "subject_id": subject_id,
            "rule_id": finding["rule_id"],
            "invariant": finding["invariant"],
            "severity": finding["severity"],
            "evidence": evidence_identity,
        }
    )


def effective_finding_severity(finding: dict[str, Any]) -> str:
    """Return ``calibrated_severity`` when set, otherwise ``severity``.

    Always validates the raw ``severity`` field first so an invalid base
    severity cannot be masked by a valid ``calibrated_severity``. Preserves
    ``finding['severity']`` unchanged so existing v1.x ``finding_fingerprint``
    digests and historical waivers remain stable.
    """
    severity = finding.get("severity")
    if not isinstance(severity, str) or severity not in SEVERITY_ORDER:
        raise ArchitectureError(f"Invalid severity value: {severity!r}")
    calibrated = finding.get("calibrated_severity")
    if calibrated is not None:
        if not isinstance(calibrated, str) or calibrated not in SEVERITY_ORDER:
            raise ArchitectureError(
                f"Invalid calibrated_severity value: {calibrated!r}"
            )
        return calibrated
    return severity


def _normalize_tracking_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.strip().split()).lower()


def _normalize_tracking_path(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned or "://" in cleaned:
        return None
    cleaned = cleaned.replace("\\", "/")
    if ":" in cleaned.rsplit("/", 1)[-1]:
        cleaned = cleaned.rsplit(":", 1)[0]
    parts = [part for part in cleaned.split("/") if part and part != "."]
    if not parts:
        return None
    return "/".join(parts)


def stable_finding_key(finding: dict[str, Any]) -> str:
    """Return a deterministic cross-commit tracking key for a Finding.

    Uses only normalized ``rule_id``, ``category`` (falling back to ``kind``),
    ``title``, normalized ``affected_paths`` (from explicit ``affected_paths``
    and evidence paths/locations), and normalized ``components`` (from
    ``component``, ``components``, and ``impact.affected_components``).

    Explicitly excludes ``severity``, ``calibrated_severity``, ``commit``,
    ``source_commit``, ``blob_sha``, line ranges, and verification metadata so
    findings remain correlatable across commits, line shifts, and severity
    recalibrations without altering v1.x ``finding_fingerprint`` values.
    """
    raw_rule = finding.get("rule_id", "")
    rule_id = (
        " ".join(raw_rule.strip().split()).upper() if isinstance(raw_rule, str) else ""
    )
    category = _normalize_tracking_text(
        finding.get("category") or finding.get("kind") or ""
    )
    title = _normalize_tracking_text(finding.get("title", ""))

    affected_paths: set[str] = set()
    raw_affected = finding.get("affected_paths")
    if isinstance(raw_affected, list):
        for entry in raw_affected:
            normalized_path = _normalize_tracking_path(entry)
            if normalized_path is not None:
                affected_paths.add(normalized_path)
    raw_evidence = finding.get("evidence")
    if isinstance(raw_evidence, list):
        for item in raw_evidence:
            if not isinstance(item, dict):
                continue
            path_candidate = item.get("path")
            if not isinstance(path_candidate, str) or not path_candidate.strip():
                path_candidate = item.get("location")
            normalized_path = _normalize_tracking_path(path_candidate)
            if normalized_path is not None:
                affected_paths.add(normalized_path)

    components: set[str] = set()
    single_component = _normalize_tracking_text(finding.get("component"))
    if single_component:
        components.add(single_component)
    raw_components = finding.get("components")
    if isinstance(raw_components, list):
        for entry in raw_components:
            normalized_component = _normalize_tracking_text(entry)
            if normalized_component:
                components.add(normalized_component)
    impact = finding.get("impact")
    if isinstance(impact, dict):
        impact_components = impact.get("affected_components")
        if isinstance(impact_components, list):
            for entry in impact_components:
                normalized_component = _normalize_tracking_text(entry)
                if normalized_component:
                    components.add(normalized_component)

    return canonical_sha256(
        {
            "rule_id": rule_id,
            "category": category,
            "title": title,
            "affected_paths": sorted(affected_paths),
            "components": sorted(components),
        }
    )


def load_schema(name: str) -> dict[str, Any]:
    path = SCHEMA_ROOT / name
    try:
        content = path.read_bytes()
    except FileNotFoundError as exc:
        raise ArchitectureError(f"Missing bundled schema: {path}") from exc
    digest = sha256_bytes(content)
    cache_key = (path, digest)
    cached = _SCHEMA_CACHE.get(cache_key)
    if cached is not None:
        return cached
    try:
        schema = json.loads(content.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise ArchitectureError(f"Invalid bundled schema {path}: {exc}") from exc
    if not isinstance(schema, dict):
        raise ArchitectureError(f"Invalid bundled schema {path}: expected object")
    _SCHEMA_CACHE[cache_key] = schema
    return schema


def format_validation_path(parts: Any) -> str:
    rendered = "$"
    for part in parts:
        if isinstance(part, int):
            rendered += f"[{part}]"
        else:
            rendered += f".{part}"
    return rendered


def _schema_digest(schema_name: str) -> tuple[Path, str]:
    schema_path = SCHEMA_ROOT / schema_name
    try:
        return schema_path, sha256_bytes(schema_path.read_bytes())
    except FileNotFoundError as exc:
        raise ArchitectureError(f"Missing bundled schema: {schema_path}") from exc


def validate_data(
    data: dict[str, Any],
    schema_name: str,
    source: Path,
) -> None:
    cache_key = _schema_digest(schema_name)
    validator = _SCHEMA_VALIDATOR_CACHE.get(cache_key)
    if validator is None:
        validator = Draft202012Validator(
            load_schema(schema_name),
            format_checker=FormatChecker(),
        )
        _SCHEMA_VALIDATOR_CACHE[cache_key] = validator
    errors = sorted(validator.iter_errors(data), key=lambda item: list(item.path))
    if errors:
        messages = [
            f"{format_validation_path(error.absolute_path)}: {error.message}"
            for error in errors
        ]
        raise ArchitectureError(
            f"{source} does not match {schema_name}:\n  - " + "\n  - ".join(messages)
        )


def validate_file(path: Path, schema_name: str) -> dict[str, Any]:
    load_fn = _facade_fn("load_yaml", load_yaml)
    validate_fn = _facade_fn("validate_data", validate_data)
    if load_fn is not load_yaml or validate_fn is not validate_data:
        data = load_fn(path)
        validate_fn(data, schema_name, path)
        return data
    data, content_digest = _load_yaml_with_digest(path)
    schema_path, schema_digest = _schema_digest(schema_name)
    cache_key = (content_digest, schema_path, schema_digest)
    if cache_key not in _VALIDATED_FILE_CACHE:
        validate_data(data, schema_name, path)
        if len(_VALIDATED_FILE_CACHE) >= _YAML_CACHE_MAX:
            _VALIDATED_FILE_CACHE.clear()
        _VALIDATED_FILE_CACHE.add(cache_key)
    return data


def parse_timestamp(value: str, field: str) -> datetime:
    """Parse one schema-validated RFC 3339 timestamp with an explicit offset."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ArchitectureError(f"Invalid timestamp for {field}: {value}") from exc
    if parsed.tzinfo is None:
        raise ArchitectureError(f"Timestamp for {field} must include a timezone")
    return parsed


def parse_date(value: str, field: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ArchitectureError(f"Invalid date for {field}: {value}") from exc


def active_until(expires_on: str | None, today: date) -> bool:
    return expires_on is None or parse_date(expires_on, "expires_on") >= today


def normalize_repository_identity(value: str) -> str:
    normalized = value.strip().lower()
    return REPOSITORY_IDENTITY_RENAMES.get(normalized, normalized)


def repository_identities_match(left: str, right: str) -> bool:
    return normalize_repository_identity(left) == normalize_repository_identity(right)


def normalize_git_repository(value: str) -> str:
    normalized = value.strip().rstrip("/")
    if normalized.startswith("git@") and ":" in normalized:
        host, path = normalized[4:].split(":", 1)
        normalized = f"https://{host}/{path}"
    elif normalized.startswith("ssh://git@"):
        normalized = "https://" + normalized.removeprefix("ssh://git@")
    if normalized.endswith(".git"):
        normalized = normalized[:-4]
    normalized = normalized.lower()
    return REPOSITORY_RENAMES.get(normalized, normalized)


def git_process(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    process = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        check=False,
    )
    try:
        stdout = process.stdout.decode("utf-8")
        stderr = process.stderr.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ArchitectureError(
            f"git {' '.join(args)} produced non-UTF-8 output for {root}: {exc}"
        ) from exc
    return subprocess.CompletedProcess(
        process.args,
        process.returncode,
        stdout,
        stderr,
    )


def git_output(root: Path, *args: str) -> str:
    process = git_process(root, *args)
    if process.returncode != 0:
        detail = (
            process.stderr.strip() or process.stdout.strip() or "git command failed"
        )
        raise ArchitectureError(f"git {' '.join(args)} failed for {root}: {detail}")
    return process.stdout.strip()


def git_raw_output(root: Path, *args: str) -> str:
    process = git_process(root, *args)
    if process.returncode != 0:
        detail = (
            process.stderr.strip() or process.stdout.strip() or "git command failed"
        )
        raise ArchitectureError(f"git {' '.join(args)} failed for {root}: {detail}")
    return process.stdout


def require_within_root(root: Path, candidate: Path, field: str) -> Path:
    try:
        resolved_root = root.resolve()
        resolved = candidate.resolve()
    except (OSError, RuntimeError) as exc:
        raise ArchitectureError(f"Cannot resolve {field} {candidate}: {exc}") from exc
    try:
        resolved.relative_to(resolved_root)
    except ValueError as exc:
        raise ArchitectureError(
            f"{field} escapes configured root {resolved_root}: {resolved}"
        ) from exc
    return resolved


def resolve_from_root(
    root: Path,
    configured_path: str,
    *,
    allow_outside: bool = False,
) -> Path:
    path = Path(configured_path)
    candidate = path if path.is_absolute() else root / path
    if allow_outside:
        try:
            return candidate.resolve()
        except (OSError, RuntimeError) as exc:
            raise ArchitectureError(
                f"Cannot resolve configured path {candidate}: {exc}"
            ) from exc
    return require_within_root(root, candidate, "configured path")


def current_git_commit(root: Path) -> str:
    return git_output(root, "rev-parse", "HEAD")


def git_is_clean(root: Path) -> bool:
    return not git_output(root, "status", "--porcelain")


def git_worktree_paths(root: Path) -> set[str]:
    paths: set[str] = set()
    for arguments in (
        ("diff", "--name-only"),
        ("diff", "--cached", "--name-only"),
        ("ls-files", "--others", "--exclude-standard"),
    ):
        output = git_output(root, *arguments)
        paths.update(line for line in output.splitlines() if line)
    return paths


def git_is_ancestor(root: Path, ancestor: str, descendant: str) -> bool:
    process = git_process(root, "merge-base", "--is-ancestor", ancestor, descendant)
    if process.returncode not in {0, 1}:
        raise ArchitectureError(
            f"Cannot compare commits {ancestor} and {descendant}: "
            f"{process.stderr.strip()}"
        )
    return process.returncode == 0


def git_changed_paths(root: Path, old_commit: str, new_commit: str) -> set[str]:
    output = git_output(
        root,
        "diff",
        "--name-only",
        "--diff-filter=ACDMRTUXB",
        f"{old_commit}..{new_commit}",
    )
    return {line for line in output.splitlines() if line}


def git_blob_bytes(root: Path, commit: str, path: str) -> bytes:
    process = subprocess.run(
        ["git", "-C", str(root), "show", f"{commit}:{path}"],
        capture_output=True,
        check=False,
    )
    if process.returncode != 0:
        detail = process.stderr.decode("utf-8", errors="replace").strip()
        raise ArchitectureError(
            f"Git provenance cannot resolve {path} at {commit}: {detail}"
        )
    return process.stdout


def git_blobs_bytes(
    root: Path,
    commit: str,
    paths: list[str],
) -> dict[str, bytes]:
    if not paths:
        return {}
    if any(char in commit for char in ("\n", "\r", "\x00")):
        raise ArchitectureError(
            f"Git provenance commit contains invalid characters: {commit!r}"
        )
    unique_paths = list(dict.fromkeys(paths))
    for path in unique_paths:
        if any(char in path for char in ("\n", "\r", "\x00")):
            raise ArchitectureError(
                f"Git provenance path contains invalid characters: {path!r}"
            )
    queries = "".join(f"{commit}:{path}\n" for path in unique_paths).encode("utf-8")
    process = subprocess.run(
        ["git", "-C", str(root), "cat-file", "--batch"],
        input=queries,
        capture_output=True,
        check=False,
    )
    if process.returncode != 0:
        detail = process.stderr.decode("utf-8", errors="replace").strip()
        raise ArchitectureError(
            f"Git provenance batch read failed at {commit}: {detail}"
        )
    stdout = process.stdout
    offset = 0
    blobs: dict[str, bytes] = {}
    for path in unique_paths:
        newline = stdout.find(b"\n", offset)
        if newline == -1:
            raise ArchitectureError(
                f"Git provenance cannot resolve {path} at {commit}: truncated output"
            )
        header = stdout[offset:newline].decode("utf-8", errors="replace")
        offset = newline + 1
        parts = header.split()
        if (
            len(parts) != 3
            or parts[1] != "blob"
            or re.fullmatch(r"[0-9a-f]{40,64}", parts[0]) is None
            or not parts[2].isdigit()
        ):
            raise ArchitectureError(
                f"Git provenance cannot resolve {path} at {commit}: {header}"
            )
        size = int(parts[2])
        end = offset + size
        if end >= len(stdout) or stdout[end : end + 1] != b"\n":
            raise ArchitectureError(
                f"Git provenance cannot resolve {path} at {commit}: truncated blob"
            )
        blobs[path] = stdout[offset:end]
        offset = end + 1
    return blobs


def git_tree_manifest(
    root: Path,
    commit: str,
    directory: str,
) -> tuple[str, int]:
    output = git_output(root, "ls-tree", "-r", "--name-only", commit, "--", directory)
    paths = [path for path in output.splitlines() if path]
    if not paths:
        raise ArchitectureError(
            f"Git provenance tree is empty at {commit}: {directory}"
        )
    prefix = directory.rstrip("/") + "/"
    for path in paths:
        if not path.startswith(prefix):
            raise ArchitectureError(
                f"Git provenance tree path escaped {directory}: {path}"
            )
    blobs = git_blobs_bytes(root, commit, paths)
    records = [
        {
            "path": path[len(prefix) :],
            "sha256": sha256_bytes(blobs[path]),
        }
        for path in paths
    ]
    return canonical_sha256(records), len(records)


def git_tree_bytes(root: Path, commit: str, directory: str) -> int:
    output = git_output(root, "ls-tree", "-r", "--name-only", commit, "--", directory)
    paths = [path for path in output.splitlines() if path]
    if not paths:
        raise ArchitectureError(
            f"Git provenance tree is empty at {commit}: {directory}"
        )
    blobs = git_blobs_bytes(root, commit, paths)
    return sum(len(blobs[path]) for path in paths)


def local_rule_pack_roots(repository_root: Path) -> list[Path]:
    root = repository_root.resolve()
    return [
        root / ".architecture" / "rules",
        root / ".architecture-portfolio" / "rules",
    ]


def load_rule_packs(
    rule_pack_ids: list[str],
    additional_roots: list[Path] | None = None,
) -> dict[str, dict[str, Any]]:
    available: dict[str, dict[str, Any]] = {}
    roots = [RULE_ROOT, *(additional_roots or [])]
    for rule_root in roots:
        if not rule_root.exists():
            continue
        if not rule_root.is_dir():
            raise ArchitectureError(f"Rule Pack root is not a directory: {rule_root}")
        for path in sorted(rule_root.glob("*.yaml")):
            payload = validate_file(path, "rule-pack.schema.json")
            pack_id = payload["id"]
            if pack_id in available:
                raise ArchitectureError(
                    f"Duplicate Rule Pack ID {pack_id} in "
                    f"{available[pack_id]['path']} and {path}"
                )
            available[pack_id] = {"path": path, "payload": payload}
    missing = sorted(set(rule_pack_ids) - set(available))
    if missing:
        raise ArchitectureError("Unknown rule packs: " + ", ".join(missing))
    return {pack_id: available[pack_id] for pack_id in rule_pack_ids}


def validate_review_rule_pack_kinds(
    requirements: list[dict[str, Any]],
    rule_packs: dict[str, dict[str, Any]],
    source: Path,
) -> None:
    for requirement in requirements:
        review_kind = requirement["kind"]
        for pack_id in requirement["rule_packs"]:
            pack_kind = rule_packs[pack_id]["payload"]["review_kind"]
            if pack_kind != review_kind:
                raise ArchitectureError(
                    f"{source} review {requirement['id']} has kind {review_kind}, "
                    f"but Rule Pack {pack_id} has kind {pack_kind}"
                )


def expected_rules(rule_packs: dict[str, dict[str, Any]]) -> dict[str, str]:
    rules: dict[str, str] = {}
    for pack_id, record in rule_packs.items():
        for rule in record["payload"]["rules"]:
            rule_id = rule["id"]
            if rule_id in rules:
                raise ArchitectureError(
                    f"Rule {rule_id} appears in both {rules[rule_id]} and {pack_id}"
                )
            rules[rule_id] = pack_id
    return rules


def _load_yaml(path: Path) -> dict[str, Any]:
    return _facade_fn("load_yaml", load_yaml)(path)


def _validate_data(data: Any, schema_name: str, source: Path) -> None:
    _facade_fn("validate_data", validate_data)(data, schema_name, source)


def _validate_file(path: Path, schema_name: str) -> dict[str, Any]:
    return _facade_fn("validate_file", validate_file)(path, schema_name)


def ensure_unique_entries(
    entries: list[dict[str, Any]],
    key: str,
    source: Path,
) -> None:
    values = [entry[key] for entry in entries]
    duplicates = sorted({value for value in values if values.count(value) > 1})
    if duplicates:
        raise ArchitectureError(
            f"{source} has duplicate {key} values: " + ", ".join(duplicates)
        )


def matching_paths(paths: set[str], patterns: list[str]) -> list[str]:
    return sorted(
        path
        for path in paths
        if any(fnmatch.fnmatchcase(path, pattern) for pattern in patterns)
    )


def validate_profile_review_requirements(
    profile: dict[str, Any],
    source: Path,
) -> list[dict[str, Any]]:
    project = profile["project"]
    requirements = project.get("review_requirements", [])
    ids = [requirement["id"] for requirement in requirements]
    if len(ids) != len(set(ids)):
        raise ArchitectureError(f"{source} has duplicate review requirement IDs")
    if set(ids) != set(project["required_reviews"]):
        raise ArchitectureError(
            f"{source} review_requirements must exactly map required_reviews"
        )
    allowed_packs = set(project["rule_packs"])
    selected_packs: set[str] = set()
    for requirement in requirements:
        selected_packs.update(requirement["rule_packs"])
        unknown = sorted(set(requirement["rule_packs"]) - allowed_packs)
        if unknown:
            raise ArchitectureError(
                f"{source} review {requirement['id']} uses unloaded packs: "
                + ", ".join(unknown)
            )
        core_pack = REVIEW_KIND_CORE_PACK[requirement["kind"]]
        if core_pack not in requirement["rule_packs"]:
            raise ArchitectureError(
                f"{source} review {requirement['id']} requires {core_pack}"
            )
        known_kind = REVIEW_WORKFLOW_KIND.get(requirement["id"])
        if known_kind is not None and known_kind != requirement["kind"]:
            raise ArchitectureError(
                f"{source} review {requirement['id']} must use kind {known_kind}"
            )
    if selected_packs != allowed_packs:
        unused = sorted(allowed_packs - selected_packs)
        raise ArchitectureError(
            f"{source} rule_packs must exactly equal the review requirement "
            "union; unassigned packs: " + ", ".join(unused)
        )
    return cast(list[dict[str, Any]], requirements)


def _declared_review_snapshot(value: dict[str, Any]) -> dict[str, Any]:
    """Return only the reviewed repository identity declared by an artifact."""
    snapshot: dict[str, Any] = {}
    if "commits" in value:
        commits = value["commits"]
        if isinstance(commits, dict):
            snapshot["commits"] = tuple(sorted(commits.items()))
        elif isinstance(commits, list):
            snapshot["commits"] = tuple(sorted(commits))
        else:
            snapshot["commits"] = commits
    elif "commit" in value:
        snapshot["commits"] = (value["commit"],)
    for key in ("repository_snapshot", "snapshot"):
        if key in value:
            snapshot["repository_snapshot"] = value[key]
    return snapshot
