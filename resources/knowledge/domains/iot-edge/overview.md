---
id: domain.iot-edge
kind: domain
version: 1.0.0
status: active
domains:
- domain
triggers:
- iot
- edge
quality_attributes: []
related: []
legacy_ids:
- domain-guidance:iot-edge
last_reviewed: '2026-11-29'
review_after_days: 90
source_policy: stable-principles-plus-official-docs
sources:
- title: AWS Well-Architected IoT Lens
  url: https://docs.aws.amazon.com/wellarchitected/latest/iot-lens/iot-lens.html
  authority: official
- title: Introduction to Azure IoT
  url: https://learn.microsoft.com/en-us/azure/iot/iot-introduction
  authority: official
---

# IoT and Edge Systems

## Problem and intent

- Govern device identity
- intermittent connectivity
- command safety
- firmware lifecycle
- time
- and physical failure.

## Mechanism

- Keep safety-critical controls local and deterministic.

## Fit when

- Remote devices sense
- store
- communicate
- update
- or actuate.

## Avoid when

- The system has no device or edge boundary.

## Required capabilities

- iot-edge
- device-inventory
- signed-updates

## Benefits

- Connects cloud behavior with device lifecycle and physical safety.

## Costs and liabilities

- Hardware diversity and field recovery require real-device evidence.

## Failure modes

- cloud-only-safety
- shared-device-credentials

## Alternatives

- Keep the current design and apply a smaller local correction.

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
