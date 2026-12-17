# Per-run audit inputs

Shared by `project-architecture-audit`, `ai-agent-architecture-audit` and
`mobile-architecture-audit`. Set one stable `<run-id>`. Keep every generated
input under `.architecture/reviews/inputs/`; never reuse or overwrite a prior
Review's evidence chain.

```bash
T=../../resources/scripts/architecture_tool.py
I=<repo>/.architecture/reviews/inputs
python3 $T inspect-repository --repo <repo> --output $I/<run-id>-repository-facts.yaml
python3 $T build-profile --facts $I/<run-id>-repository-facts.yaml \
  --declared <repo>/.architecture/profile.yaml --output $I/<run-id>-profile.yaml
python3 $T select-knowledge --facts $I/<run-id>-repository-facts.yaml \
  --profile $I/<run-id>-profile.yaml --task "<audit request>" --skill <skill-name> \
  --output $I/<run-id>-knowledge-selection.yaml \
  --context-output $I/<run-id>-knowledge-context.yaml
python3 $T validate-knowledge-context $I/<run-id>-knowledge-context.yaml \
  --selection $I/<run-id>-knowledge-selection.yaml \
  --facts $I/<run-id>-repository-facts.yaml --profile $I/<run-id>-profile.yaml
```

The paths are `.architecture/reviews/inputs/<run-id>-profile.yaml` and
`.architecture/reviews/inputs/<run-id>-knowledge-selection.yaml` (plus the
facts and context files above).

- Read the compact `knowledge-context.yaml` only after validation passes. It is
  orientation, not evidence. The full selection lock is for scripts, Reviews
  and Gates; do not load it or the exclusion ledger into context.
- Open a selected Markdown entry (after checking its recorded SHA-256) only when
  a candidate-driving claim, ambiguity, volatile fact or explicit trade-off
  depends on it. Never bulk-read the Knowledge tree.

## Persist and validate

Start from `../templates/review.yaml`, replace every example value, and write
`.architecture/reviews/<timestamp>-<kind>-candidates.yaml` with Review schema
1.2. Bind the exact facts, Profile and selection files and hashes; enumerate
every critical flow and Rule Pack rule (`not_assessed` needs a reason; never
omit coverage).

```bash
python3 $T validate-review <review.yaml> --project <repo>
python3 $T validate-coverage --project <repo> --review <review.yaml> --allow-candidates
```
