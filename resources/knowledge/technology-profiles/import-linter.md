---
id: technology.import-linter
kind: technology-profile
version: 1.0.0
status: active
domains:
- architecture-testing
triggers:
- import
- linter
quality_attributes: []
related: []
legacy_ids:
- technology-profile:import-linter
last_reviewed: '2026-11-29'
review_after_days: 90
source_policy: official-docs-required
sources:
- title: Import Linter Documentation
  url: https://import-linter.readthedocs.io/
  authority: maintainer
dynamic_facts: true
version_range: Current supported stable releases; verify official documentation before a project
  decision.
---

# Import Linter

## Problem and intent

- Enforce Python import contracts between packages and layers.

## Mechanism

- Enforce Python import contracts between packages and layers.

## Fit when

- Python package boundaries represent owned architecture modules.

## Avoid when

- Dynamic runtime ownership is not visible through imports.

## Required capabilities

- python-packages

## Benefits

- Deterministic Python dependency evidence.

## Costs and liabilities

- Does not prove data or runtime contracts.

## Failure modes

- The mechanism is adopted by convention without a traced failure path.

## Alternatives

- custom-import-tests

## Migration and exit

- Introduce the mechanism behind a compatible boundary, verify it, then remove the old path.

## Evidence to inspect

- Trace the owning boundary, direct configuration or code, affected consumers, failure path, tests, and current operational evidence.
- For technology capabilities, confirm volatile behavior from the cited official source at decision time.

## Evidence that changes the recommendation

- A simpler option meeting the same measurable quality scenario should replace this recommendation.
- Missing ownership, compatibility, recovery, cost, or operational capability invalidates adoption until resolved.

## Quality trade-offs

- Balance business fit, reliability, maintainability, cost, and cognitive load.

## Volatile facts

- Product versions, support status, compatibility, security advisories, licensing, pricing, and service limits are time-sensitive and must be rechecked.
- Stable mechanism guidance remains separate from current vendor or release information.
