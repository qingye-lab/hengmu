# Decision artifact workflow

## 1. Source and design mode

| Mode | Required source | Finding rule | Output |
| --- | --- | --- | --- |
| Remediation | Verified Review | Only confirmed unresolved Finding IDs | Decision readable through 1.2 |
| Legacy open Greenfield | Approved Design Brief 1.0 | Empty Finding list | Decision 1.3 |
| Current open target | Approved Design Brief 1.1, `design_mode: open` | Empty Finding and constraint lists | Decision 1.4 |
| Current constrained target | Approved Design Brief 1.1, `design_mode: constrained` | Empty Finding list; bind every Brief constraint | Decision 1.4 |

No synthetic Review for Greenfield. Validate the Brief first:

```bash
python3 ../../resources/scripts/architecture_tool.py validate-design-brief \
  <repo>/.architecture/architecture-design-brief.yaml --project <repo>
```

An approved Brief binds authorized `approved_by` identities,
repository-relative SHA-256 approval evidence and one detached SSH signature per
approver, verified against the project's `artifact_signatures` policy. Each
constraint has ID, kind, disposition, target, scope, authority, rationale and
review trigger; style, pattern and technology constraints also bind a Knowledge
ID. Constraints are decision inputs, not proof.

## 2. Select and bind Knowledge

Set one stable `<run-id>`. Never reuse or overwrite selection bytes bound to an
earlier Decision. Validate the compact context before reading entries:

```bash
python3 ../../resources/scripts/architecture_tool.py select-knowledge \
  --facts <repository-facts.yaml> --profile <profile.yaml> \
  --task "<decision problem>" --skill architecture-solution-advisor \
  --output <repo>/.architecture/reviews/inputs/<run-id>-decision-knowledge-selection.yaml \
  --context-output <repo>/.architecture/reviews/inputs/<run-id>-decision-knowledge-context.yaml

python3 ../../resources/scripts/architecture_tool.py validate-knowledge-context \
  <repo>/.architecture/reviews/inputs/<run-id>-decision-knowledge-context.yaml \
  --selection <repo>/.architecture/reviews/inputs/<run-id>-decision-knowledge-selection.yaml \
  --facts <repository-facts.yaml> --profile <profile.yaml>
```

`--kind-budget KIND=LIMIT` tightens a cap; `--maintainer` is for auditable
curation only. Bind each cited entry by ID, version and SHA-256. Knowledge
describes mechanisms; it does not prove project fit or constraint feasibility.
Default discretionary context is Golden Knowledge; use Standard entries only for
contract dependencies, explicit includes, maintainer mode, or an exact detected
domain with no Golden replacement.

Bindings:

```bash
python3 ../../resources/scripts/architecture_tool.py decision-bindings --project <repo> \
  --review <verified-review.yaml> --knowledge-selection <decision-knowledge-selection.yaml>
# Greenfield: replace --review with --design-brief <architecture-design-brief.yaml>
```

## 3. Challenge constraints, then compare

Challenge required constraints, let preferred ones lose to evidence, and
hard-eliminate prohibited options with a reason kept outside the scorecard.
Mark unresolved conflicts as unknowns and stop if no compliant variant remains.
Then compare keep-current, the smallest compatible improvement and a viable
alternative on measurable quality scenarios. A satisfied constraint assessment
binds the Brief's Knowledge ID and concrete `target_refs`; technology
constraints point to runtime units that actually use the technology.

## 4. Evolution assessment gate

Only for an explicit emerging-technology, upgrade or replacement question; it is
a lens inside Remediation or Greenfield, never a third mode. Bind a companion
Markdown assessment before selection:

| Check | Minimum record | Stop condition |
| --- | --- | --- |
| Baseline | owner, current measure, local correction, do-nothing consequence | no observed baseline |
| Gap | scenario, current value, target, method, threshold, evidence | novelty or hypothetical scale only |
| Volatile claims | official publisher/URL, scope, access date, freshness, capture | current official evidence unavailable |
| Compatibility | consumers, contracts, data, mixed versions, duration, cost | affected contract unknown |
| Operations | owner, team skills, support, observability, security, operational fit, cost | material fit untested |
| Exit | portability, lock-in, rollback point, data recovery, irreversible gate | rollback/exit cannot be tested |
| Shadow/pilot | bounded cohort, success/stop criteria, measures, owner | applicable shadow or pilot not run |
| Revisit | metric/event, threshold, owner, date/cadence | trigger vague or unowned |

An incomplete packet (including unproven compatibility, migration or rollback) means
keep-current or evidence-only. Measurable revisit
triggers are part of the decision. A current official capability claim still
does not prove project fit; mark anything not evidenced as unknown.

## 5. Validate

Write YAML and Markdown under `.architecture/reviews/` (or the portfolio review
directory) with `decision.status: proposed`:

```bash
python3 ../../resources/scripts/architecture_tool.py validate-decision \
  <decision.yaml> --project <repo> --design-brief <architecture-design-brief.yaml>
# remediation: use --review <verified-review.yaml> instead
```

Validation checks exact Brief or Review bytes, selection, target architecture,
constraint assessments, source findings and evidence hashes. Acceptance is
separate; the router and advisor never perform it.
