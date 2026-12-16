# Repository guidance

Codex & Agent Plugins packages for evidence-bound architecture review, design, and deterministic gates.

## Layout

- `.codex-plugin/plugin.json`, `plugin.json`: synced manifests.
- `.architecture/`: dogfood profile, policy, SHA-bound reviews.
- `skills/`: `hengmu` + 8 Skills; `maintainer/skills/`: source-only.
- `resources/`: schemas, rules, knowledge, templates, CLI (`resources/scripts/architecture_tool.py` + `resources/scripts/hengmu_runtime/`).
- `evals/`, `benchmarks/`, `scripts/`, `tests/`: contracts, fixtures, tooling, tests.

## Verification

```bash
python3 scripts/validate_repository.py
python3 resources/scripts/architecture_tool.py validate-project .
python3 resources/scripts/architecture_tool.py validate-history-anchors .
python3 resources/scripts/validate_knowledge.py
python3 -m pytest
python3 -m mypy resources/scripts scripts
python3 -m ruff check . && python3 -m ruff format --check .
python3 resources/scripts/architecture_tool.py gate --project . --stage change
python3 -m pip_audit -r requirements-runtime.lock
python3 scripts/audit_licenses.py
python3 scripts/package_plugin.py --format codex --output-dir dist
python3 scripts/package_plugin.py --format agent-plugins --output-dir dist
python3 scripts/smoke_test_package.py --format codex --archive "dist/hengmu-*.zip"
python3 scripts/smoke_test_package.py --format agent-plugins --archive "dist/hengmu-*-agent-plugins.zip"
```

## Redlines

- Keep public Skill names, CLI exit codes (`0`/`1`/`2`), and schemas stable unless explicitly breaking.
- Never weaken schemas, verification states, baselines, waivers, or gate policy.
- Never overwrite `.architecture/` or mutate historical reviews; providers must not invoke a shell or escape repo root.
- Preserve PAAD attribution (`NOTICE`, `third_party/PAAD-MIT.txt`).
- Merge source-anchored governance changes with merge commits (no squash/rebase).
