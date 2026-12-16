# Keep the reviewed Hengmu 1.3.0 runtime

**Accepted by `architecture-owner` for the 1.3.0 compatibility change.** The
owner required passing tests and an independent check before recording this
[decision](2026-12-16-v1-3-0-r2-architecture-decision.yaml). The
[second review](2026-12-16-v1-3-0-r2-project-report.md) met those conditions.
There are no outstanding findings to remediate. This record neither grants a
waiver nor authorizes public release.

Keep `architecture_tool.py` as the public entry and ship its internal modules
together. A change confined to `hengmu_runtime/` must trigger the same critical,
security and public-contract checks as an edit to the entry itself. The regression
test exercises all three path classes, including a nested future module.

The first check exposed a concrete failure: a parent JUnit total could turn a
fully skipped child suite into passing evidence. At `bbe6e7b`, collecting and
replaying that input both reject it as proof of execution. Only an eligible
unskipped case or a positive net count in a summary-only leaf suite suffices.
The project still owns the test command and the accuracy of its reported counts.

Splitting the parser into another internal module would require another verified
snapshot without changing that rule. A mandatory hosted verifier would prevent
offline checks. Neither change is needed to ship the compatible entry, schemas
and nine Skills in the [two tested archives](../../docs/compatibility-evidence/2026-12-16-hengmu-1.3.0.md).

Reopen this decision on any false pass, missed protected path, or divergence
between packaged and source behavior. Roll back by installing the complete prior
package, never by mixing module versions or rewriting a review or tag.
