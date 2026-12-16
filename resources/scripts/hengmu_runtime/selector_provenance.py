"""Selector runtime provenance, Knowledge Selection, and archive verification."""

from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import yaml
from knowledge_model import KnowledgeError, validate_knowledge_tree
from select_knowledge import (
    SELECTOR_IMPLEMENTATION_PATHS,
    SelectionError,
    knowledge_anchor_drift,
    select_knowledge,
    selection_result_sha256,
    selector_provenance,
)

from hengmu_runtime.foundation import (
    EVIDENCE_PROVIDER_ROOT,
    KNOWLEDGE_ROOT,
    RULE_ROOT,
    SCHEMA_ROOT,
    SHARED_ROOT,
    ArchitectureError,
    _validate_file,
    canonical_sha256,
    expected_rules,
    file_sha256,
    git_blob_bytes,
    git_blobs_bytes,
    git_output,
    git_process,
    git_tree_manifest,
    load_rule_packs,
    load_yaml_text,
    normalize_git_repository,
    parse_date,
    sha256_bytes,
)


def selector_source_git_root(expected_repository: str) -> Path:
    configured = os.environ.get("CAG_SELECTOR_SOURCE_ROOT")
    candidate = (
        Path(configured).expanduser().resolve()
        if configured
        else SHARED_ROOT.parent.resolve()
    )
    process = git_process(candidate, "rev-parse", "--show-toplevel")
    if process.returncode != 0:
        raise ArchitectureError(
            "Selector Runtime Manifest is not current and its historical Git "
            "source is unavailable; set CAG_SELECTOR_SOURCE_ROOT to a clone of "
            f"{expected_repository}"
        )
    root = Path(process.stdout.strip()).resolve()
    origin = git_output(root, "remote", "get-url", "origin")
    if normalize_git_repository(origin) != normalize_git_repository(
        expected_repository
    ):
        raise ArchitectureError(
            "Selector historical source repository does not match the Runtime "
            f"Manifest: {origin}"
        )
    return root


def archived_knowledge_index(
    root: Path,
    commit: str,
) -> dict[str, dict[str, str]]:
    manifest_path = "resources/knowledge/manifest.yaml"
    try:
        manifest = load_yaml_text(
            git_blob_bytes(root, commit, manifest_path).decode("utf-8")
        )
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ArchitectureError(
            f"Selector historical Knowledge manifest is invalid at {commit}: {exc}"
        ) from exc
    if not isinstance(manifest, dict) or not isinstance(manifest.get("packs"), list):
        raise ArchitectureError(
            f"Selector historical Knowledge manifest is invalid at {commit}"
        )
    index: dict[str, dict[str, str]] = {}
    seen_paths: set[str] = set()
    ordered_entries: list[tuple[str, str]] = []
    for pack in manifest["packs"]:
        if not isinstance(pack, dict) or not isinstance(pack.get("path"), str):
            raise ArchitectureError(
                "Selector historical Knowledge manifest has an invalid pack at "
                f"{commit}"
            )
        relative_pack = Path(pack["path"])
        if (
            relative_pack.is_absolute()
            or ".." in relative_pack.parts
            or "\\" in pack["path"]
        ):
            raise ArchitectureError(
                "Selector historical Knowledge pack escapes the Knowledge root: "
                + pack["path"]
            )
        prefix = f"resources/knowledge/{relative_pack.as_posix()}".rstrip("/")
        output = git_output(
            root,
            "ls-tree",
            "-r",
            "--name-only",
            commit,
            "--",
            prefix,
        )
        paths = [
            item
            for item in output.splitlines()
            if item.endswith(".md") and item.startswith(prefix + "/")
        ]
        for git_path in paths:
            knowledge_path = git_path.removeprefix("resources/knowledge/")
            if knowledge_path in seen_paths:
                raise ArchitectureError(
                    "Selector historical Knowledge manifest repeats path "
                    + knowledge_path
                )
            seen_paths.add(knowledge_path)
            ordered_entries.append((git_path, knowledge_path))
    blobs = git_blobs_bytes(
        root,
        commit,
        [git_path for git_path, _ in ordered_entries],
    )
    for git_path, knowledge_path in ordered_entries:
        content = blobs[git_path]
        try:
            lines = content.decode("utf-8").splitlines()
        except UnicodeDecodeError as exc:
            raise ArchitectureError(
                f"Selector historical Knowledge is not UTF-8: {git_path}"
            ) from exc
        if not lines or lines[0] != "---":
            raise ArchitectureError(
                f"Selector historical Knowledge has no frontmatter: {git_path}"
            )
        try:
            closing = lines.index("---", 1)
            metadata = load_yaml_text("\n".join(lines[1:closing]))
        except (ValueError, yaml.YAMLError) as exc:
            raise ArchitectureError(
                f"Selector historical Knowledge frontmatter is invalid: {git_path}"
            ) from exc
        required = ("id", "version", "kind")
        if not isinstance(metadata, dict) or any(
            not isinstance(metadata.get(field), str) for field in required
        ):
            raise ArchitectureError(
                f"Selector historical Knowledge metadata is incomplete: {git_path}"
            )
        entry_id = metadata["id"]
        if entry_id in index:
            raise ArchitectureError(
                f"Selector historical Knowledge repeats ID {entry_id}"
            )
        maturity = metadata.get("maturity", "standard")
        if not isinstance(maturity, str):
            raise ArchitectureError(
                f"Selector historical Knowledge maturity is invalid: {git_path}"
            )
        index[entry_id] = {
            "version": metadata["version"],
            "path": knowledge_path,
            "sha256": sha256_bytes(content),
            "kind": metadata["kind"],
            "maturity": maturity,
        }
    if not index:
        raise ArchitectureError(
            f"Selector historical Knowledge tree is empty at {commit}"
        )
    return index


def verify_archived_selector_runtime(
    selection: dict[str, Any],
    path: Path,
) -> None:
    selector = selection["selector"]
    if selector["contract_version"] != "1.1":
        raise ArchitectureError(
            f"{path} has an unverifiable legacy Selector Runtime lock"
        )
    source = selector["source"]
    root = selector_source_git_root(source["repository"])
    commit = source["commit"]
    process = git_process(root, "cat-file", "-e", f"{commit}^{{commit}}")
    if process.returncode != 0:
        raise ArchitectureError(
            f"{path} Selector source commit is unreachable: {commit}"
        )

    implementation_inputs = selector["implementation_inputs"]
    paths = [item["path"] for item in implementation_inputs]
    if paths != list(SELECTOR_IMPLEMENTATION_PATHS):
        raise ArchitectureError(
            f"{path} Selector implementation input set is incomplete or reordered"
        )
    if selector["implementation_bundle_sha256"] != canonical_sha256(
        implementation_inputs
    ):
        raise ArchitectureError(
            f"{path} Selector implementation bundle hash does not match its inputs"
        )
    plugin_path = ".codex-plugin/plugin.json"
    knowledge_manifest_path = "resources/knowledge/manifest.yaml"
    header_blobs = git_blobs_bytes(
        root,
        commit,
        [*paths, plugin_path, knowledge_manifest_path],
    )
    for item in implementation_inputs:
        actual = sha256_bytes(header_blobs[item["path"]])
        if actual != item["sha256"]:
            raise ArchitectureError(
                f"{path} Selector historical input hash does not match "
                f"{item['path']} at {commit}"
            )

    plugin_bytes = header_blobs[plugin_path]
    if sha256_bytes(plugin_bytes) != source["plugin_manifest_sha256"]:
        raise ArchitectureError(
            f"{path} Selector plugin manifest hash does not match {commit}"
        )
    try:
        plugin = json.loads(plugin_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ArchitectureError(
            f"{path} Selector plugin manifest is invalid at {commit}: {exc}"
        ) from exc
    if plugin.get("version") != source["plugin_version"] or normalize_git_repository(
        str(plugin.get("repository", ""))
    ) != normalize_git_repository(source["repository"]):
        raise ArchitectureError(
            f"{path} Selector plugin identity does not match {commit}"
        )

    knowledge_manifest = header_blobs[knowledge_manifest_path]
    if sha256_bytes(knowledge_manifest) != selector["knowledge_manifest_sha256"]:
        raise ArchitectureError(
            f"{path} Selector historical Knowledge manifest hash does not match"
        )
    tree_sha256, _ = git_tree_manifest(
        root,
        commit,
        "resources/knowledge",
    )
    if tree_sha256 != selector["knowledge_tree_sha256"]:
        raise ArchitectureError(
            f"{path} Selector historical Knowledge tree hash does not match"
        )

    historical = archived_knowledge_index(root, commit)
    selected_ids = {item["id"] for item in selection["selection"]}
    excluded_ids = {item["id"] for item in selection["excluded"]}
    if selected_ids | excluded_ids != set(historical):
        raise ArchitectureError(
            f"{path} does not account for the complete historical Knowledge tree"
        )
    for item in selection["selection"]:
        expected = historical.get(item["id"])
        if expected is None:
            raise ArchitectureError(
                f"{path} selects unknown historical Knowledge {item['id']}"
            )
        for field, expected_value in expected.items():
            if item[field] != expected_value:
                raise ArchitectureError(
                    f"{path} historical Knowledge {item['id']} {field} does not "
                    "match its anchored source"
                )


def validate_knowledge_selection_artifact(
    path: Path,
    *,
    facts_path: Path | None = None,
    profile_path: Path | None = None,
    require_trusted_runtime: bool = True,
    require_current_runtime: bool = False,
    allow_stale_knowledge: bool = False,
) -> dict[str, Any]:
    """Validate a selection's source bindings and derived context accounting.

    Schema 1.0/1.1 selections remain readable. Schema 1.2 selections retain
    their creation-time snapshot semantics. Schema 1.3 remains readable but
    cannot establish a trusted historical runtime. Schema 1.4 either replays
    against the exact current Runtime Manifest or verifies every anchored Git
    blob without executing historical code. Archived verification preserves
    historical readability, but callers creating a new trusted chain must set
    ``require_current_runtime`` so the selection is deterministically replayed
    by the current runtime.
    """
    selection = _validate_file(path, "knowledge-selection.schema.json")
    if selection["schema_version"] not in {"1.2", "1.3", "1.4"}:
        if require_current_runtime:
            raise ArchitectureError(
                f"{path} schema {selection['schema_version']} has no replayable "
                "Selector Runtime Manifest; regenerate the Knowledge Selection "
                "before creating a new trusted chain"
            )
        return selection
    try:
        manifest, entries = validate_knowledge_tree(
            KNOWLEDGE_ROOT,
            schema_root=SCHEMA_ROOT,
            allow_stale=True,
        )
    except KnowledgeError as exc:
        raise ArchitectureError(str(exc)) from exc
    stale_by_id: dict[str, dict[str, Any]] = {
        str(item["id"]): item for item in manifest.get("_stale_entries", [])
    }
    replay_with_current_runtime = False
    if selection["schema_version"] == "1.2" and require_current_runtime:
        raise ArchitectureError(
            f"{path} schema 1.2 has no replayable Selector Runtime Manifest; "
            "regenerate the Knowledge Selection before creating a new trusted chain"
        )
    if selection["schema_version"] in {"1.3", "1.4"}:
        if selection["result_sha256"] != selection_result_sha256(selection):
            raise ArchitectureError(f"{path} result_sha256 does not match its payload")
        try:
            replay_with_current_runtime = selection["selector"] == selector_provenance(
                entries
            )
        except SelectionError as exc:
            raise ArchitectureError(
                f"Cannot resolve current Selector Runtime Manifest: {exc}"
            ) from exc
        if not replay_with_current_runtime and require_trusted_runtime:
            if selection["schema_version"] != "1.4":
                raise ArchitectureError(
                    f"{path} has an unverifiable legacy Selector Runtime lock"
                )
            if require_current_runtime:
                raise ArchitectureError(
                    f"{path} uses an archived Selector Runtime lock; regenerate the "
                    "Knowledge Selection with the current runtime before creating a "
                    "new trusted Review, Decision, Plan, or Gate chain"
                )
            verify_archived_selector_runtime(selection, path)
        elif not replay_with_current_runtime and require_current_runtime:
            raise ArchitectureError(
                f"{path} uses an archived Selector Runtime lock; regenerate the "
                "Knowledge Selection with the current runtime before creating a "
                "new trusted Review, Decision, Plan, or Gate chain"
            )
    if replay_with_current_runtime and not allow_stale_knowledge:
        stale_selected = [
            stale_by_id[item["id"]]
            for item in selection["selection"]
            if item["id"] in stale_by_id
        ]
        if stale_selected:
            details = ", ".join(
                f"{item['id']} (stale by {item['stale_by_days']} day(s))"
                for item in stale_selected
            )
            raise ArchitectureError(
                f"{path} selects stale knowledge exceeding review_after_days: {details}"
            )

    selected_ids = [item["id"] for item in selection["selection"]]
    if len(selected_ids) != len(set(selected_ids)):
        raise ArchitectureError(f"{path} repeats a selected knowledge ID")
    excluded_ids = [item["id"] for item in selection["excluded"]]
    if len(excluded_ids) != len(set(excluded_ids)):
        raise ArchitectureError(f"{path} repeats an excluded knowledge ID")
    overlap = sorted(set(selected_ids) & set(excluded_ids))
    if overlap:
        raise ArchitectureError(
            f"{path} selects and excludes the same knowledge: " + ", ".join(overlap)
        )

    budget = selection["budget"]
    if budget["selected_entries"] != len(selection["selection"]):
        raise ArchitectureError(f"{path} selected_entries does not match selection")
    if budget["selected_entries"] > budget["maximum_entries"]:
        raise ArchitectureError(f"{path} selected entries exceed the total budget")
    selected_by_kind = dict.fromkeys(budget["per_kind"], 0)
    allowed_standard_exceptions = (
        "Non-Golden exception: skill-required contract dependency.",
        "Non-Golden exception: explicit caller include.",
        "Non-Golden exception: maintainer mode.",
        "Non-Golden exception: profile-required domain has no declared Golden "
        "replacement.",
        "Non-Golden exception: detected technology has no declared Golden replacement.",
        "Non-Golden exception: exact decision-intent match.",
    )
    for item in selection["selection"]:
        if replay_with_current_runtime:
            entry = entries.get(item["id"])
            if entry is None:
                raise ArchitectureError(
                    f"{path} selects unknown knowledge {item['id']}"
                )
            expected = {
                "version": entry.metadata["version"],
                "sha256": entry.sha256,
                "path": entry.path.relative_to(KNOWLEDGE_ROOT).as_posix(),
                "kind": entry.metadata["kind"],
                "maturity": entry.metadata.get("maturity", "standard"),
            }
            for field, expected_value in expected.items():
                if item[field] != expected_value:
                    raise ArchitectureError(
                        f"{path} knowledge {item['id']} {field} does not match "
                        "bundled source"
                    )
        selected_by_kind[item["kind"]] += 1
        if (
            replay_with_current_runtime
            and selection["inputs"]["skill"] == "architecture-solution-advisor"
            and item["maturity"] == "standard"
            and not any(
                reason in allowed_standard_exceptions for reason in item["reasons"]
            )
        ):
            raise ArchitectureError(
                f"{path} standard advisor knowledge {item['id']} has no "
                "approved Golden-only exception"
            )
    for kind, actual in selected_by_kind.items():
        configured = budget["per_kind"][kind]
        if configured["selected_entries"] != actual:
            raise ArchitectureError(
                f"{path} {kind} selected count does not match selection"
            )
        if actual > configured["maximum_entries"]:
            raise ArchitectureError(f"{path} {kind} entries exceed the kind budget")

    inputs = selection["inputs"]
    if facts_path is None:
        return selection
    facts_path = facts_path.resolve()
    if inputs["facts_sha256"] != file_sha256(facts_path):
        raise ArchitectureError(
            f"{path} knowledge selection is bound to different facts"
        )
    if selection["schema_version"] in {"1.3", "1.4"}:
        facts = _validate_file(facts_path, "repository-facts.schema.json")
        project_commit_field = (
            "project_commit"
            if selection["schema_version"] == "1.4"
            else "source_commit"
        )
        if inputs[project_commit_field] != facts["repository"]["commit"]:
            raise ArchitectureError(
                f"{path} {project_commit_field} does not match repository facts"
            )
    if profile_path is not None:
        profile_path = profile_path.resolve()
        if inputs.get("profile_sha256") != file_sha256(profile_path):
            raise ArchitectureError(
                f"{path} knowledge selection is bound to a different profile"
            )
    elif "profile_sha256" in inputs:
        return selection

    if not replay_with_current_runtime:
        return selection
    kind_budgets = {
        kind: values["maximum_entries"] for kind, values in budget["per_kind"].items()
    }
    try:
        if allow_stale_knowledge:
            expected_selection = select_knowledge(
                facts_path,
                profile_path=profile_path,
                task=inputs["task"],
                skill=inputs["skill"],
                maximum_entries=budget["maximum_entries"],
                includes=list(inputs["includes"]),
                excludes=list(inputs["excludes"]),
                kind_budgets=kind_budgets,
                maintainer_mode=inputs["maintainer_mode"],
                decision_intents=list(inputs["decision_intents"]),
                allow_stale=True,
            )
        else:
            expected_selection = select_knowledge(
                facts_path,
                profile_path=profile_path,
                task=inputs["task"],
                skill=inputs["skill"],
                maximum_entries=budget["maximum_entries"],
                includes=list(inputs["includes"]),
                excludes=list(inputs["excludes"]),
                kind_budgets=kind_budgets,
                maintainer_mode=inputs["maintainer_mode"],
                decision_intents=list(inputs["decision_intents"]),
            )
    except SelectionError as exc:
        raise ArchitectureError(
            f"{path} cannot replay deterministic knowledge selection: {exc}"
        ) from exc
    if canonical_sha256(expected_selection) != canonical_sha256(selection):
        raise ArchitectureError(f"{path} does not match its deterministic inputs")
    return selection


def validate_knowledge_context_artifact(
    path: Path,
    selection_path: Path,
    *,
    facts_path: Path | None = None,
    profile_path: Path | None = None,
    require_trusted_runtime: bool = True,
    require_current_runtime: bool = True,
    allow_stale_knowledge: bool = False,
) -> dict[str, Any]:
    """Validate a compact context as the exact projection of its Selection."""
    context = _validate_file(path, "knowledge-context.schema.json")
    if allow_stale_knowledge:
        selection = validate_knowledge_selection_artifact(
            selection_path,
            facts_path=facts_path,
            profile_path=profile_path,
            require_trusted_runtime=require_trusted_runtime,
            require_current_runtime=require_current_runtime,
            allow_stale_knowledge=True,
        )
    else:
        selection = validate_knowledge_selection_artifact(
            selection_path,
            facts_path=facts_path,
            profile_path=profile_path,
            require_trusted_runtime=require_trusted_runtime,
            require_current_runtime=require_current_runtime,
        )
    expected_lock = file_sha256(selection_path)
    if context["selection_lock_sha256"] != expected_lock:
        raise ArchitectureError(
            f"{path} selection_lock_sha256 does not match {selection_path}"
        )
    expected_result = selection.get(
        "result_sha256",
        selection_result_sha256(selection),
    )
    if context["selection_result_sha256"] != expected_result:
        raise ArchitectureError(
            f"{path} selection_result_sha256 does not match {selection_path}"
        )
    expected_selected = [
        {
            "id": item["id"],
            "path": item["path"],
            "sha256": item["sha256"],
            "priority": item["priority"],
            "reasons": list(item["reasons"]),
        }
        for item in selection["selection"]
    ]
    if context["selected"] != expected_selected:
        raise ArchitectureError(
            f"{path} selected entries are not the exact ordered projection of "
            f"{selection_path}"
        )
    return context


def verify_selector_source_inputs(
    repository_root: Path,
    selector_source: dict[str, Any],
) -> list[str]:
    """Return Selector implementation paths whose current bytes drift from anchor."""
    root = repository_root.resolve()
    commit = str(selector_source["commit"])
    try:
        drifted = knowledge_anchor_drift(root, commit)
    except SelectionError as exc:
        raise ArchitectureError(str(exc)) from exc
    for relative in (*SELECTOR_IMPLEMENTATION_PATHS, ".codex-plugin/plugin.json"):
        disk_path = root / relative
        try:
            anchored_bytes = git_blob_bytes(root, commit, relative)
        except ArchitectureError:
            if disk_path.is_file():
                drifted.append(relative)
            continue
        if not disk_path.is_file():
            drifted.append(relative)
            continue
        if sha256_bytes(anchored_bytes) != file_sha256(disk_path):
            drifted.append(relative)
    return drifted


def validate_knowledge(today: date | None = None) -> dict[str, Any]:
    evaluation_date = today or datetime.now(UTC).date()
    try:
        manifest, markdown_entries = validate_knowledge_tree(
            KNOWLEDGE_ROOT,
            schema_root=SCHEMA_ROOT,
            today=evaluation_date,
        )
    except KnowledgeError as exc:
        raise ArchitectureError(str(exc)) from exc
    catalogs: list[str] = []
    entries: dict[str, Path] = {}
    stale: list[str] = []
    for path in sorted(KNOWLEDGE_ROOT.rglob("*.yaml")):
        if path.name == "manifest.yaml":
            continue
        payload = _validate_file(path, "knowledge-catalog.schema.json")
        catalogs.append(str(path))
        for entry in payload["entries"]:
            entry_id = f"{payload['kind']}:{entry['id']}"
            if entry_id in entries:
                raise ArchitectureError(
                    f"Knowledge entry {entry_id} appears in {entries[entry_id]} "
                    f"and {path}"
                )
            entries[entry_id] = path
            reviewed_on = parse_date(
                entry["freshness"]["reviewed_on"],
                f"{path}:{entry_id}.freshness.reviewed_on",
            )
            if reviewed_on > evaluation_date:
                raise ArchitectureError(
                    f"Knowledge entry {entry_id} has future review date "
                    f"{reviewed_on.isoformat()}"
                )
            age = (evaluation_date - reviewed_on).days
            if age > entry["freshness"]["review_after_days"]:
                stale.append(entry_id)
            source_urls: set[str] = set()
            for source in entry["sources"]:
                url = source["url"]
                if not url.startswith("https://"):
                    raise ArchitectureError(
                        f"Knowledge entry {entry_id} must use HTTPS sources: {url}"
                    )
                if url in source_urls:
                    raise ArchitectureError(
                        f"Knowledge entry {entry_id} repeats source {url}"
                    )
                source_urls.add(url)
    rule_pack_ids = [
        _validate_file(path, "rule-pack.schema.json")["id"]
        for path in sorted(RULE_ROOT.glob("*.yaml"))
    ]
    rule_packs = load_rule_packs(rule_pack_ids)
    expected_rules(rule_packs)
    provider_path = EVIDENCE_PROVIDER_ROOT / "catalog.yaml"
    providers = _validate_file(provider_path, "evidence-provider.schema.json")
    provider_ids = [provider["id"] for provider in providers["providers"]]
    if len(provider_ids) != len(set(provider_ids)):
        raise ArchitectureError(f"{provider_path} has duplicate provider IDs")
    if stale:
        raise ArchitectureError(
            "Stale architecture knowledge entries: " + ", ".join(sorted(stale))
        )
    return {
        "catalogs": len(catalogs),
        "entries": len(entries),
        "knowledge_packs": len(manifest["packs"]),
        "markdown_entries": len(markdown_entries),
        "rule_packs": len(rule_packs),
        "providers": len(provider_ids),
        "stale": stale,
    }
